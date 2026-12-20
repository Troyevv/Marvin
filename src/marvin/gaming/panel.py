"""Authenticated local panel. Writes are never registered with the Gateway."""

from marvin.system.file_scope import FileScope
from . import models as m
from .imports import Budget, effective
from .read import filtered, games, status


def configure(service, cmd):
    if cmd.action in ("allow", "install"):
        profile = service.profiles.get(cmd.game_id)
        if not profile or not cmd.folder:
            raise ValueError("invalid_argument")
        if cmd.action == "install":
            scope = FileScope(service.repo.directory)
            token = scope.select(cmd.folder)
            path = scope.current(token)[0]
            if not any((path / name).is_file() for name in profile.binaries):
                raise ValueError("invalid_argument")
            service.repo.execute(
                "INSERT OR REPLACE INTO installations VALUES(?,?)", profile.game_id, str(path)
            )
            service.manual[profile.game_id] = path
            service.discover()
            return {}
        if len(service.sources) >= 32:
            raise ValueError("resource_limit")
        source, old = service.repo.allow(profile, cmd.folder)
        previous = service.sources.pop(old, None)
        if previous:
            previous.close()
        service.sources[source.id] = source
        service.revision += 1
        return {"source_id": source.id}
    source = service.get(cmd.source_id)
    if cmd.action == "revoke":
        service.sources.pop(source.id)
        service.revision += 1
        source.close()
        service.repo.store.run(service.repo.delete, source.id)
    elif cmd.action == "budget":
        budget = Budget.model_validate(cmd.budget)
        service.repo.execute(
            "UPDATE sources SET budget=?,backup=? WHERE id=?",
            budget.model_dump_json(),
            budget.model_dump_json(),
            source.id,
        )
        source.budget = budget
        if source.failure == "budget_invalid":
            source.failure = None
    elif cmd.action == "cancel":
        if source.task:
            service.jobs.cancel(source.task)
    elif cmd.action == "refresh":
        return service.refresh(source)
    elif cmd.action in ("automatic", "remote") and cmd.enabled is not None:
        if cmd.action == "remote" and cmd.enabled != source.remote:
            service.repo.execute(
                "UPDATE sources SET remote=?,remote_epoch=remote_epoch+1 WHERE id=?",
                int(cmd.enabled),
                source.id,
            )
            source.remote_epoch += 1
        elif cmd.action == "automatic":
            service.repo.execute("UPDATE sources SET automatic=? WHERE id=?", int(cmd.enabled), source.id)
        setattr(source, cmd.action, cmd.enabled)
        if cmd.action == "automatic" and cmd.enabled:
            source.dirty = True
    else:
        raise ValueError("invalid_argument")
    return {}


def command(service, cmd):
    generation = service.authorize()
    if cmd.action != "read":
        return configure(service, cmd)
    catalogue = games(service)
    offset = cmd.group * 3
    items = catalogue[offset : offset + 3]
    for item in items:
        key = item["game_id"]
        app = service.profiles[key].app_id if key in service.profiles else key.removeprefix("steam:")
        if item["installed"] and str(app).isdigit():
            item["cover"] = (
                f"https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{app}/header.jpg"
            )
    game = next((g for g in catalogue if g["game_id"] == cmd.game_id), None)
    if not game and items:
        game = items[0]
    reply = dict(
        items=items,
        total=len(catalogue),
        game=game,
        running=[g["title"] for g in catalogue if g["running"]][:5],
        invalid_profiles=len(service.errors),
    )
    if not game:
        return reply
    key = game["game_id"]
    reply["folders"] = service.proposals.get(key, [])[:16]
    sources = [s for s in service.sources.values() if s.profile.game_id == key]
    reply["sources"] = [dict(id=s.id, folder=str(s.root)) for s in sources]
    if not sources:
        return reply
    source = next((s for s in sources if s.id == cmd.source_id), sources[0])
    try:
        limits = source.active or effective(source.budget or Budget(), service.repo.directory)
    except ValueError:
        limits = None
    reply.update(
        status(source),
        folder=str(source.root),
        automatic=source.automatic,
        limit_reason=source.detail,
        import_stage=source.stage,
        detected_version=source.detected if source.task or source.failure in (
            "unsupported_format", "unsupported_version", "resource_limit", "incomplete"
        ) else None,
        remote=source.remote,
        budget=(source.budget or Budget()).model_dump(),
        effective=limits.model_dump() if limits else None,
    )
    if not source.latest:
        return reply
    try:
        with source.scope.pinned(".", source.token, directory=True):
            pass
    except (ValueError, OSError):
        reply["source"]["state"] = "unavailable"
        return reply
    snapshot = cmd.snapshot_id or source.latest["snapshot_id"]
    ref, projection = service.repo.projection(source.id, snapshot)
    reply["ref"] = ref
    reply["sections"] = projection["sections"][:2]
    if cmd.tab == 1:
        views = projection["views"]
        view = next((v for v in views if v["view_id"] == cmd.view_id), views[0])
        values = projection["rows"][view["view_id"]]
        filters = [m.Filter.model_validate(cmd.condition)] if cmd.condition else []
        query = m.Query(source_id=source.id, view_id=view["view_id"], filters=filters)
        _, selected, _ = filtered(m.View.model_validate(view), values, query, cmd.search)
        choices = []
        for i, f in enumerate(view["fields"]):
            if "eq" not in f["filter_ops"]:
                continue
            distinct = dict.fromkeys(r[i] for r in values if r[i] is not None)
            if 1 <= len(distinct) <= 32:
                choices += [dict(field=f["field_id"], label=f["label"], value=v) for v in distinct]
        reply.update(
            views=[dict(id=v["view_id"], title=v["title"]) for v in views],
            view=view,
            rows=[r for _, r in selected[cmd.page * 4 : cmd.page * 4 + 4]],
            matches=len(selected),
            choices=choices[:64],
        )
    service.authorize(source, generation)
    return reply
