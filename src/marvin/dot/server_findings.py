"""Receive investigated server findings through the paired link and Dot's normal discovery queue."""

from hashlib import sha256
import json
import time

from .proactive import permitted, policy


def identity(watch, event):
    return sha256(("server:" + watch.generation + ":" + event.id).encode()).hexdigest()


def active(engine, watch, cfg):
    if (not watch or watch.paused or "server" not in cfg.sources or "system" not in cfg.categories
            or cfg.level == "off" or engine.isolated):
        return False
    try:
        engine.check("dot_proactive")
        engine.check("dot_notify")
    except ValueError:
        return False
    return True


def receive(engine):
    """Persist first, then offer a notification under the same local budget as PC findings."""
    watch = engine.server_source()
    if not watch or watch.paused:
        return
    store = engine.service.store
    now = time.time()

    def save(db):
        cfg = policy(db)
        if not active(engine, watch, cfg):
            return []
        for report in reversed(watch.findings):
            event = report.incident
            if (event.phase != "reported" or not event.investigated_at
                    or not event.observed <= event.investigated_at <= report.received <= now + 30):
                continue
            fingerprint = identity(watch, event)
            did = fingerprint[:32]
            mid = "notify:" + fingerprint
            inserted = db.execute(
                """INSERT INTO discovery_queue(id,fingerprint,category,body,state,created,updated,
                   notify,grant_id,source,kind,subject_ref,report_message_id,observed_at)
                   VALUES (?,?,'system',?,'new',?,?,?,?, 'server',?,?,?,?)
                   ON CONFLICT(fingerprint) DO NOTHING""",
                (did, fingerprint, report.model_dump_json(), report.received, report.received,
                 int(report.received + 86400 > now), watch.generation, event.group, event.target, mid, event.observed))
            if inserted.rowcount:
                engine.discoveries.decision(db, did, "new", now)
        db.execute("UPDATE discovery_queue SET notify=0 WHERE source='server' AND created<=?", (now - 86400,))
        return db.execute("""SELECT * FROM discovery_queue WHERE source='server' AND notify=1 AND state='new'
                            AND grant_id=? ORDER BY created DESC LIMIT 8""", (watch.generation,)).fetchall()

    for row in store.run(save):
        did = row["id"]

        def allowed():
            current = engine.server_source()
            cfg = store.run(policy)
            if (not active(engine, current, cfg) or current.generation != row["grant_id"]
                    or not permitted(cfg, "system", 1, time.time())
                    or not store.run(lambda db: db.execute(
                        "SELECT 1 FROM discovery_queue WHERE id=? AND notify=1 AND state='new'", (did,)).fetchone())):
                raise ValueError("permission_denied")

        def budget(db):
            allowed()
            engine.notification_budget(db)

        data = json.loads(row["body"])
        title = "Сервер · " + data["title"]
        payload = dict(origin="remote_notification", category="discovery." + did, source="Dot",
                       title=title, discovery_id=did, persistent=False, priority="warning",
                       expires_at=row["created"] + 86400, content_markdown=title,
                       rich_response=data["response"])
        try:
            engine.discoveries.outbox.accept(row["report_message_id"], json.dumps(payload, sort_keys=True),
                                             allowed, before_insert=budget)
        except ValueError:
            # Quiet hours, budget and permission are rechecked with the next authenticated sample.
            break
        store.run(lambda db: db.execute("UPDATE discovery_queue SET notify=0 WHERE id=?", (did,)))


def visible(engine):
    watch = engine.server_source()
    if not watch:
        return []

    def read(db):
        cfg = policy(db)
        if not active(engine, watch, cfg) or not permitted(cfg, "system", 1, time.time()):
            return []
        return ["discovery." + row[0] for row in db.execute(
            """SELECT id FROM discovery_queue WHERE source='server' AND state='new' AND grant_id=?
               AND created>?""", (watch.generation, time.time() - 86400))]

    return engine.service.store.run(read)


def project(engine, result, now):
    watch = engine.server_source()
    if not watch:
        return
    result["server"] = dict(subscribed=watch.subscribed, paused=watch.paused, remaining=watch.remaining)
    if not active(engine, watch, engine.service.store.run(policy)):
        return
    phases = dict(queued="waiting", retry="sending", investigating="delivered", reported="answered",
                  resolved="superseded", cancelled="revoked")
    for event in watch.history:
        fingerprint = identity(watch, event)
        if event.investigated_at and event.investigated_at > now - 86400:
            result["stats"]["research"] += 1
        result["history"].append(dict(id=fingerprint[:32], provider="server", category="system",
                                      kind="server." + event.group, state=phases.get(event.phase, event.phase),
                                      observed=event.observed, reply_by=event.observed + 5400,
                                      first_attempt_at=event.first_attempt_at, delivered_at=event.delivered_at,
                                      investigated_at=event.investigated_at, target=event.target,
                                      message_id="notify:" + fingerprint if event.phase == "reported" else None))
    result["history"].sort(key=lambda event: event["observed"], reverse=True)
