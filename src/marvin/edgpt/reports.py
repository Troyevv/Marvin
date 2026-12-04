"""Persist immutable projection comparisons and period evidence in the owning store."""

import asyncio
import json
from threading import Event

from .game import SECTIONS
from .queries import item_row, row
from .values import dump

KIND = "edgpt_report"


def get_report(db, scope, identifier, kind=None):
    item = db.execute(
        "SELECT * FROM game_reports WHERE id=? AND scope=? AND ready=1",
        (identifier, scope),
    ).fetchone()
    if not item or (kind and item["kind"] != kind):
        raise ValueError("not_found")
    return item


def report_rows(db, scope, identifier, offset, limit):
    report = get_report(db, scope, identifier)
    meta = json.loads(report["metadata"])
    if offset == 0:
        yield row(
            "report",
            identifier,
            meta,
            meta["last"],
            quality="partial" if report["kind"] == "period" else "known",
        )
        limit -= 1
    for r in db.execute(
        """SELECT * FROM game_report_items WHERE report=? ORDER BY section,kind,owner,object
                            LIMIT ? OFFSET ?""",
        (identifier, limit, max(0, offset - 1)),
    ):
        evidence = json.loads(r["evidence"])
        yield row(
            r["kind"],
            r["object"],
            {
                "section": r["section"],
                "data": json.loads(r["value"]),
                "field_observations": evidence.get("field_observations", {}),
            },
            evidence["provenance"],
            owner=r["owner"],
            quality=evidence["quality"],
            freshness=evidence.get("freshness"),
        )


def compare_rows(db, scope, before, after, offset, limit):
    for identifier in (before, after):
        get_report(db, scope, identifier, "snapshot")
    changes = db.execute(
        """WITH a AS (SELECT * FROM game_report_items WHERE report=?),
       b AS (SELECT * FROM game_report_items WHERE report=?)
       SELECT section,kind,owner,object,a.value,b.value,a.evidence,b.evidence
       FROM a FULL OUTER JOIN b USING(section,kind,owner,object)
       WHERE a.value IS NOT b.value
          OR json_extract(a.evidence,'$.quality') IS NOT json_extract(b.evidence,'$.quality')
          OR json_extract(a.evidence,'$.freshness') IS NOT json_extract(b.evidence,'$.freshness')
       ORDER BY section,kind,owner,object LIMIT ? OFFSET ?""",
        (before, after, limit, offset),
    )
    for section, kind, owner, obj, old, new, old_src, new_src in changes:
        evidence = [json.loads(v) if v else None for v in (old_src, new_src)]
        present = [side for side in evidence if side is not None]
        qualities = {side.get("quality") for side in present}
        times = {side.get("freshness") for side in present}
        freshness = (
            "last_known"
            if "last_known" in times
            else "observed"
            if times == {"observed"}
            else None
        )
        if not qualities <= {"known", "partial", "last_known"}:
            quality = "unknown"
        elif "partial" in qualities:
            quality = "partial"
        elif "last_known" in qualities or freshness == "last_known":
            quality = "last_known"
        else:
            quality = "known"
        yield row(
            kind,
            obj,
            {
                "section": section,
                "change": "added"
                if old is None
                else "removed"
                if new is None
                else "changed",
                "before": json.loads(old) if old else None,
                "after": json.loads(new) if new else None,
                "before_source": evidence[0],
                "after_source": evidence[1],
            },
            (evidence[1] or evidence[0])["provenance"],
            owner=owner,
            quality=quality,
            freshness=freshness,
        )


class Reports:
    def __init__(self, module, probe):
        self.module, self.probe = module, probe
        if module.store:
            module.store.run(
                lambda db: db.execute("DELETE FROM game_reports WHERE ready=0")
            )
        module.jobs.register_handler(KIND, self.execute)

    def check(self, epoch=None):
        value = self.probe.check("edgpt_game", epoch)
        self.probe.check("jobs", value)
        return value

    async def submit(self, key, scope, kind, start=None, end=None):
        epoch = self.probe.access.generation("edgpt_game", "jobs")
        self.check(epoch)
        plan = {
            "scope": scope,
            "kind": kind,
            "start": start,
            "end": end,
            "epoch": epoch,
            "session": self.probe.access.session_id,
        }
        jobs = self.module.jobs
        identifier = await asyncio.to_thread(
            jobs.submit_provider,
            KIND,
            "mcp-edgpt-" + key,
            [plan],
            lambda: self.check(epoch),
        )
        jobs.wake.set()
        return identifier

    async def execute(self, identifier, plan, progress):
        request, stop = plan[0], Event()

        def authorize():
            if stop.is_set() or self.probe.access.session_id != request["session"]:
                raise ValueError("permission_denied")
            self.check(request["epoch"])

        def save():
            game, store, scope = self.module.game, self.module.store, request["scope"]
            authorize()
            with game.read() as (db, c):
                db.set_progress_handler(stop.is_set, 10000)
                env = game.envelope(db, c)
                ctx = game.scope_context(db, c, scope)
                last = game.provenance(db, ctx["last_seq"])
                meta = {
                    "kind": request["kind"],
                    "scope": scope,
                    "revision": c["revision"],
                    "last": last,
                    "session_status": ctx["session_status"],
                    "up_to_date": env["up_to_date"],
                    "archive_revision": env["archive_revision"],
                    "collector": {
                        k: v
                        for k, v in env["collector"].items()
                        if k in {"state", "source_available", "game_running"}
                    },
                }
                if request["kind"] == "period":
                    summary = game.read_period_summary(
                        db, c, scope, request["start"], request["end"]
                    )
                    for key in (
                        "start",
                        "end",
                        "changes",
                        "sessions_with_changes",
                        "known_transactions",
                        "known_net_credits",
                        "reason",
                    ):
                        meta[key] = summary[key]

                def begin(writer):
                    authorize()
                    if writer.execute(
                        "SELECT 1 FROM game_reports WHERE id=? AND ready=1",
                        (identifier,),
                    ).fetchone():
                        return False
                    writer.execute("DELETE FROM game_reports WHERE id=?", (identifier,))
                    writer.execute(
                        "INSERT INTO game_reports VALUES(?,?,?,?,?,0)",
                        (identifier, scope, request["kind"], c["revision"], dump(meta)),
                    )
                    return True

                if not store.run(begin):
                    return

                pending = []

                def flush(writer):
                    authorize()
                    writer.executemany(
                        "INSERT INTO game_report_items VALUES(?,?,?,?,?,?,?)", pending
                    )
                    pending.clear()

                def insert(section, item):
                    value = item["value"].copy()
                    proof = {k: item[k] for k in ("quality", "freshness", "provenance")}
                    if "field_observations" in value:
                        proof["field_observations"] = value.pop("field_observations")
                    pending.append(
                        (
                            identifier,
                            section,
                            item["kind"],
                            item["owner"] or "",
                            item["key"],
                            dump(value),
                            dump(proof),
                        )
                    )
                    if len(pending) >= 64:
                        store.run(flush)

                if request["kind"] == "snapshot":
                    for section in SECTIONS:
                        offset = 0
                        while True:
                            authorize()
                            batch = game.read_state(
                                db,
                                c,
                                scope,
                                section,
                                recent=False,
                                limit=100,
                                offset=offset,
                                envelope=env,
                            )["items"]
                            for item in batch:
                                insert(section, item_row(item))
                            if len(batch) < 100:
                                break
                            offset += len(batch)
                else:
                    for table in ("game_history", "ledger"):
                        batch = db.execute(
                            f"""SELECT h.* FROM {table} h JOIN observations o ON o.seq=h.seq
                            WHERE h.edition=? AND h.scope=? AND julianday(o.source_time)>=julianday(?)
                            AND julianday(o.source_time)<julianday(?)""",
                            (c["active"], scope, request["start"], request["end"]),
                        )
                        for r in batch:
                            if table == "ledger":
                                insert(
                                    "ledger",
                                    row(
                                        "transaction",
                                        r["seq"],
                                        {
                                            "event": r["kind"],
                                            "amount_cr": r["amount"],
                                            "session": r["session"],
                                        },
                                        game.provenance(db, r["seq"]),
                                    ),
                                )
                            else:
                                insert(
                                    "history",
                                    row(
                                        r["section"],
                                        dump([r["seq"], r["object"]]),
                                        {
                                            "action": r["action"],
                                            "object": r["object"],
                                            "session": r["session"],
                                            "marker": r["seq"],
                                        },
                                        game.provenance(db, r["data_seq"]),
                                    ),
                                )

            def publish(writer):
                flush(writer)
                writer.execute(
                    "UPDATE game_reports SET ready=1 WHERE id=?", (identifier,)
                )
                authorize()

            store.run(publish)

        def run():
            try:
                save()
            finally:
                self.module.store.run(
                    lambda db: db.execute(
                        "DELETE FROM game_reports WHERE id=? AND ready=0", (identifier,)
                    )
                )

        task = asyncio.create_task(asyncio.to_thread(run))
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            stop.set()
            await asyncio.gather(task, return_exceptions=True)
            raise
        await progress(1)
        return {"report_id": identifier}
