"""Authenticated local panel. Writes are never registered with the Gateway."""

from marvin.system.file_scope import FileScope
from . import models as m
from .imports import Budget, effective
from .read import capabilities, filtered, status


def configure(service, cmd):
    if cmd.action.startswith("x4_"):
        messages = {"x4_session":"Сеанс изменился. Откройте список заново.",
                    "x4_pending":"Сначала примите решение по открытому приказу в Marvin и дождитесь ответа.",
                    "x4_duplicate":"Для этой станции и товара уже есть задание. Измените его приоритет или завершите сопровождение.",
                    "x4_floor":"Для одного товара на складе отправителя укажите такой же резерв, как в других заданиях.",
                    "x4_selection":"Список объектов обновился. Выберите объекты из текущей кампании.",
                    "x4_station_access":"Для адресного чтения потребности модуля требуется разрешение внешнего доступа к станциям.",
                    "permission_denied":"Проверьте доступ к управлению X4, перевозкам и Operations.",
                    "x4_build":"Нужна отдельная установка Steam X4 9.00 Hotfix 1 (27093066). Проверьте папку и манифест Steam.",
                    "x4_conflict":"Папка мода или DLL изменена. Чужие файлы не заменены.",
                    "x4_abi":"Не найдена игровая lua51_64.dll. Проверьте установку X4.",
                    "x4_running":"Закройте X4 перед изменением файлов.",
                    "x4_bundle":"Контрольная сумма комплекта неверна. Обновите Marvin.",
                    "stale_target":"Папка игры изменилась. Выберите её заново."}
        try:
            return service.x4.command(cmd)
        except OSError:
            return {"error":"Нет доступа к файлам. Закройте игру и проверьте права на папку."}
        except ValueError as exc:
            return {"error":messages.get(str(exc), "Проверьте установку игры, выбранные объекты и доступ Gaming.")}
    if cmd.action == "connect" and cmd.adapter == "x4_live":
        raise ValueError("permission_denied")
    if cmd.action in ("connect", "permit", "disconnect"):
        result = service.connections.configure(cmd)
        if cmd.action == "permit" and cmd.right in ("local","collect") and any(
                i.source == cmd.source_id for i in service.x4.bindings()):
            service.x4.close()
            service.x4.checked = service.x4.retry = 0
            service.x4.sync()
        return result
    if cmd.action in ("allow", "install"):
        profile = service.profiles.get(cmd.game_id)
        if not profile or not cmd.folder:
            raise ValueError("invalid_argument")
        if cmd.action == "install":
            scope = FileScope(service.repo.directory)
            token = scope.select(cmd.folder)
            path = scope.current(token)[0]
            if not profile.has_binary(path):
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


def game_card(service, game):
    key = game["game_id"]
    profile = service.profiles.get(key)
    installed = game["installed"]
    # A shipped adapter is not evidence that the game is on this PC.
    folder = bool(service.proposals.get(key))
    card = dict(
        game,
        detected=installed or game["running"] or folder,
        profile_state="available" if profile else "missing",
    )
    app = profile.app_id if profile else key.removeprefix("steam:")
    if installed and str(app).isdigit():
        card["cover"] = f"https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{app}/header.jpg"
    return card


def command(service, cmd):
    generation = service.authorize()
    if cmd.action != "read":
        return configure(service, cmd)
    reply = dict(catalog_revision=service.catalog_revision)
    if cmd.game_id != "x4" and cmd.tab == 2:
        from .protocol.adapters import choices
        reply["adapters"] = choices()
        reply["connections"] = service.connections.panel()
    game = service.games.get(cmd.game_id)
    if cmd.catalog_offset or not game or cmd.catalog_revision != service.catalog_revision:
        if service.catalog_cards is None:
            service.catalog_cards = sorted(
                (game_card(service, row) for row in service.games.values()),
                key=lambda c: (
                    not c["running"],
                    c["profile_state"] != "available",
                    not c["detected"],
                    c["title"].casefold(),
                    c["game_id"],
                ),
            )
        cards = service.catalog_cards
        # The panel assembles one catalogue. Keep each authenticated IPC frame
        # under its existing limit, even with multi-byte Steam titles.
        start = cmd.catalog_offset
        reply.update(items=cards[start : start + 80], total=len(cards))
        if start:
            return reply
        if not game and cards:
            game = service.games[cards[0]["game_id"]]
    reply.update(game=game_card(service, game) if game else None, invalid_profiles=len(service.errors))
    if not game:
        return reply
    key = game["game_id"]
    if key == "x4" and cmd.tab != 1:
        reply["x4"] = service.x4.panel(cmd)
    reply["folders"] = service.proposals.get(key, [])[:16]
    sources = [s for s in service.sources.values() if s.profile.game_id == key]
    reply["game"]["capabilities"] = capabilities(bool(sources), key in service.profiles)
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
    if not reply["latest_snapshot"]:
        return reply
    try:
        with source.scope.pinned(".", source.token, directory=True):
            pass
    except (ValueError, OSError):
        reply["source"]["state"] = "unavailable"
        return reply
    if key == "x4" and cmd.tab != 1 and not cmd.snapshot_id:
        # Keep the save reference on live pages without decoding the entire
        # save projection on each telemetry refresh.
        service.authorize(source, generation)
        reply["ref"] = reply["latest_snapshot"]
        return reply
    snapshot = cmd.snapshot_id or reply["latest_snapshot"]["snapshot_id"]
    ref, projection = service.repo.projection(source.id, snapshot)
    reply["ref"] = ref
    reply["sections"] = projection["sections"][:2]
    missing = {item for item in ref["limitations"] if item.startswith("missing.")}
    labels = []
    for view in (projection["sections"][0]["view"], *projection["views"]):
        prefix = "missing." + view["view_id"] + "."
        for field in view["fields"]:
            if prefix + field["field_id"] in missing and field["label"] not in labels:
                labels.append(field["label"])
    reply["missing_fields"] = labels
    reply["empty_sections"] = [v["title"] for v in projection["views"] if "no_records" in v["limitations"]]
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
