"""One Store transaction per verified snapshot, including its outbox entries."""

import hashlib
import json
import random
from uuid import uuid4

from marvin.core.observations import Observation, enqueue

from . import sources
from .descriptor import KINDS
from .models import CURRENCIES, Evidence, Price, utc

INTERVAL = 1.0
HOUR = 3600
DAY = 24 * HOUR
PERIOD = {
    "library": 6 * HOUR,
    "wishlist": 2 * HOUR,
    "store": 2 * HOUR,
    "progress": DAY,
    "schema": 7 * DAY,
    "news": 12 * HOUR,
    "fx": DAY,
    "activity": 5,
}
HOST = {"store": "store", "fx": "nbk"}
PRIVATE = {"library", "schema", "progress"}


def key(c, source, app=0):
    return (c.scope, source, app, c.profile.region if source in {"store", "schema", "progress"} else "")


def status(db, c, source, app=0):
    return db.execute(
        "SELECT * FROM sync WHERE scope=? AND source=? AND app=? AND region=?", key(c, source, app)
    ).fetchone()


class Pace:
    """Per-origin local safety policy. A fast response is not a quota guarantee."""

    def __init__(self, host):
        self.floor = {"web": 0.25, "store": 0.5, "nbk": 1.0}[host]
        self.factor = 1.0
        self.fast = 0

    @property
    def interval(self):
        return INTERVAL * self.factor

    def observe(self, seconds, error=None):
        if error or seconds > 2 * self.interval:
            self.fast = 0
            if not error or error.scope == "host":
                self.factor = min(1.75, self.factor * 2)
        elif seconds <= self.interval:
            self.fast += 1
            if self.fast >= 3:
                self.factor = max(self.floor, self.factor * 0.75)
                self.fast = 0
        else:
            self.fast = 0


def reserve(db, source, now, interval=None):
    interval = INTERVAL if interval is None else interval
    host = HOST.get(source, "web")
    row = db.execute("SELECT * FROM budget WHERE host=?", (host,)).fetchone()
    day = int(now // DAY)
    count = row["count"] if row and row["day"] == day else 0
    if row and row["due"] > now:
        return row["due"]
    if count >= 3000:
        return (day + 1) * DAY
    db.execute("INSERT OR REPLACE INTO budget VALUES (?,?,?,?)", (host, day, count + 1, now + interval))
    return None


def defer(db, c, source, app, due):
    # Local admission failed. This is not an HTTP attempt or evidence of privacy.
    # Never make an earlier permission failure readable by replacing it with a throttle.
    db.execute(
        """INSERT INTO sync VALUES (?,?,?,?,'rate_limited','host_backoff',NULL,NULL,?,0,1)
           ON CONFLICT(scope,source,app,region) DO UPDATE SET state=excluded.state,
               reason=excluded.reason,due=excluded.due,revision=sync.revision+1
           WHERE sync.state IN ('fresh','stale') OR sync.reason='host_backoff'""",
        (*key(c, source, app), due),
    )


def record(db, c, source, app, now, error=None, period=None):
    prev = status(db, c, source, app)
    observed = prev["observed"] if prev else None
    failures = 0
    due = now + (period or PERIOD[source])
    state, reason = "fresh", None
    if error and source == "activity":
        state, reason = error.state, error.reason
        failures = 1
    elif error:
        state, reason = error.state, error.reason
        failures = (prev["failures"] if prev else 0) + 1
        delay = min(3600, 30 * 2 ** min(7, failures - 1)) + random.uniform(0, 10)
        if state == "invalid_credentials":
            delay = 10**9
        elif failures > 3:
            delay = max(delay, period or PERIOD[source])
        due = max(now + delay, error.retry)
        if error.scope == "host":
            db.execute("UPDATE budget SET due=max(due,?) WHERE host=?", (due, HOST.get(source, "web")))
    else:
        observed = now
    db.execute(
        """INSERT OR REPLACE INTO sync VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (
            *key(c, source, app),
            state,
            reason,
            observed,
            now,
            due,
            failures,
            1 + (prev["revision"] if prev else 0),
        ),
    )


def event_id(c, kind, identity):
    return hashlib.sha256(f"{c.scope}:{kind}:{identity}".encode()).hexdigest()


def emit(db, c, kind, subject, identity, now, grant, **facts):
    spec = next(k for k in KINDS if k.name == kind)
    subject = c.generation + "." + subject
    source_id = event_id(c, kind, identity)
    position = db.execute(
        "INSERT OR IGNORE INTO event_scope(scope,source_id,grant_id) VALUES (?,?,?) RETURNING position",
        (c.scope, source_id, grant(spec.read_permission)),
    ).fetchone()
    if not position:
        return
    hours = {"steam.wishlist_released": 48, "steam.official_news_published": 36}.get(kind, 24)
    enqueue(
        db,
        Observation(
            schema_version=1,
            kind=kind,
            source_event_id=source_id,
            position=position[0],
            transition=spec.transitions[0],
            subject_id=subject,
            observed_at=utc(now),
            expires_at=utc(now + hours * HOUR),
            historical=False,
            facts=spec.facts(**facts).model_dump(mode="json"),
        ),
    )


def members(db, c, source):
    return {
        row["app"]: row
        for row in db.execute("SELECT * FROM membership WHERE scope=? AND source=?", (c.scope, source))
    }


def replace_members(db, c, source, items, now):
    old = members(db, c, source)
    for app in old.keys() - items.keys():
        db.execute("DELETE FROM membership WHERE scope=? AND source=? AND app=?", (c.scope, source, app))
        if source == "library":
            db.execute("DELETE FROM achievement WHERE scope=? AND app=?", (c.scope, app))
            db.execute(
                "DELETE FROM sync WHERE scope=? AND app=? AND source IN ('schema','progress')", (c.scope, app)
            )
        elif source == "wishlist":
            db.execute("UPDATE metadata SET baseline=NULL WHERE scope=? AND app=?", (c.scope, app))
    for app, body in items.items():
        data = json.dumps(body, sort_keys=True)
        if app not in old or old[app]["body"] != data:
            db.execute(
                """INSERT INTO membership VALUES (?,?,?,?,?) ON CONFLICT(scope,source,app)
                          DO UPDATE SET body=excluded.body""",
                (c.scope, source, app, data, now),
            )


def save_store(db, c, app, now, raw, grant):
    p = c.profile
    meta, offer = sources.store_item(raw, app, p.country)
    k = (c.scope, app, p.region)
    old = db.execute("SELECT * FROM metadata WHERE scope=? AND app=? AND region=?", k).fetchone()
    tracked = (
        p.wishlist
        and db.execute(
            "SELECT 1 FROM membership WHERE scope=? AND app=? AND source='wishlist'",
            (c.scope, app),
        ).fetchone()
    )
    if tracked:
        membership = status(db, c, "wishlist")
        if (
            not membership
            or membership["state"] in ("privacy_limited", "invalid_credentials")
            or membership["reason"] == "ambiguous_empty_response"
        ):
            raise sources.Unavailable("unverified", "wishlist_not_visible")
    baseline = tracked and old and old["baseline"] == c.generation
    ev = Evidence(
        source="steam_store",
        observed_at=utc(now),
        url=f"https://store.steampowered.com/app/{app}/",
    )
    previous = json.loads(old["body"]) if old else {}
    # Preserve the last confirmed transition across identical refreshes. The
    # local briefing reads this snapshot, never a second notification queue.
    released = meta["release"] == "released" and previous.get("release") in (
        "coming_soon",
        "early_access",
    )
    if previous.get("release") == meta["release"] and "released_at" in previous:
        meta.update(released_at=previous["released_at"], prior_state=previous["prior_state"])
    elif released:
        meta.update(released_at=now, prior_state=previous["release"])
    if baseline and released:
        emit(
            db,
            c,
            "steam.wishlist_released",
            str(app),
            app,
            now,
            grant,
            app_id=app,
            prior_state=previous["release"],
            new_state="released",
            evidence=ev,
        )
    price = None
    if offer:
        currency = CURRENCIES[p.country]
        series = (c.scope, app, p.country, currency)
        row = db.execute(
            """SELECT * FROM prices WHERE scope=? AND app=? AND country=? AND currency=?
                        ORDER BY at DESC LIMIT 1""",
            series,
        ).fetchone()
        prior = Price.model_validate_json(row["body"]) if row else None
        same = prior and prior.current == offer["current"]
        price = Price(
            country=p.country,
            currency=currency,
            observed_at=utc(now),
            **offer,
            previous_observed=prior.previous_observed if same else prior.current if prior else None,
            previous_observed_at=prior.previous_observed_at
            if same
            else utc(row["last_seen"])
            if prior
            else None,
        )
        if baseline and same and prior.discount_pct == price.discount_pct and "change" in previous:
            meta["change"] = previous["change"]
        if (
            same
            and prior.reference == price.reference
            and prior.discount_pct == price.discount_pct
            and now - row["at"] <= DAY
            and now - row["last_seen"] <= 4 * HOUR
        ):
            db.execute(
                """UPDATE prices SET last_seen=?,checks=json_insert(checks,'$[#]',?)
                   WHERE scope=? AND app=? AND country=? AND currency=? AND at=?""",
                (now, now, *series, row["at"]),
            )
        else:
            start = (
                prior
                and prior.discount_pct == 0
                and price.discount_pct is not None
                and price.discount_pct > 0
            )
            episode = uuid4().hex if start or not prior else row["episode"]
            db.execute(
                "INSERT INTO prices VALUES (?,?,?,?,?,?,?,?,json_array(?))",
                (*series, now, now, price.model_dump_json(), episode, now),
            )
            if prior and baseline:
                subject = f"{app}.{p.country}.{currency}"
                common = dict(
                    app_id=app,
                    country=p.country,
                    currency=currency,
                    evidence=ev,
                    episode_id=episode,
                )
                if start or not same:
                    source_id = None
                    if start:
                        source_id = event_id(c, "steam.discount_started", episode)
                    elif price.current.minor < prior.current.minor:
                        source_id = event_id(c, "steam.price_dropped", f"{subject}.{now}")
                    meta["change"] = dict(
                        at=now,
                        source_id=source_id,
                        discount=start,
                        previous=prior.current.minor,
                    )
                if start:
                    emit(
                        db,
                        c,
                        "steam.discount_started",
                        subject,
                        episode,
                        now,
                        grant,
                        price=price,
                        **common,
                    )
                elif prior.current.minor > price.current.minor:
                    emit(
                        db,
                        c,
                        "steam.price_dropped",
                        subject,
                        f"{subject}.{now}",
                        now,
                        grant,
                        previous=prior.current,
                        current=price.current,
                        previous_observed_at=utc(row["last_seen"]).isoformat(),
                        **common,
                    )
    db.execute(
        "INSERT OR REPLACE INTO metadata VALUES (?,?,?,?,?,?,?)",
        (
            *k,
            json.dumps(meta),
            price.model_dump_json() if price else None,
            c.generation if tracked else None,
            now,
        ),
    )


def maintain(db, now):
    """Global retention at most daily, outside per-app snapshot transactions."""
    row = db.execute("SELECT due FROM maintenance WHERE name='prices'").fetchone()
    if row and row[0] > now:
        return
    db.execute("DELETE FROM prices WHERE last_seen<?", (now - 365 * DAY,))
    db.execute("INSERT OR REPLACE INTO maintenance VALUES ('prices',?)", (now + DAY,))


def apply(db, c, source, app, now, raw, grant):
    db.execute("BEGIN IMMEDIATE")
    partial = None
    if source in ("library", "wishlist"):
        replace_members(db, c, source, sources.membership(source, raw), now)
    elif source == "store":
        save_store(db, c, app, now, raw, grant)
    elif source == "news":
        prev = status(db, c, source, app)
        for news in sources.announcements(raw, app, now):
            stamp = news.published_at.value.timestamp()
            if stamp < now - 180 * DAY:
                continue
            exists = db.execute(
                "SELECT 1 FROM news WHERE scope=? AND gid=?", (c.scope, news.original_id)
            ).fetchone()
            db.execute(
                """INSERT INTO news(scope,app,gid,published,body) VALUES (?,?,?,?,?)
                       ON CONFLICT(scope,app,gid) DO UPDATE SET body=excluded.body""",
                (c.scope, app, news.original_id, stamp, news.model_dump_json()),
            )
            if prev and prev["observed"] and not exists and now - 36 * HOUR <= stamp <= now:
                emit(
                    db,
                    c,
                    "steam.official_news_published",
                    news.original_id,
                    news.original_id,
                    now,
                    grant,
                    news_id=news.news_id,
                    app_ids=[app],
                    news_type=news.type,
                    title=news.title,
                    url=news.url,
                    evidence=news.evidence,
                )
        db.execute("DELETE FROM news WHERE published<?", (now - 180 * DAY,))
    elif source in ("schema", "progress"):
        items = sources.achievements(raw, app, source, now)
        if source == "progress" and str(raw["playerstats"]["steamID"]) != c.profile.steam_id:
            raise sources.Unavailable("unverified", "account_mismatch")
        if source == "progress":
            schema = db.execute(
                "SELECT body FROM achievement WHERE scope=? AND app=? AND source='schema'", (c.scope, app)
            ).fetchone()
            expected = set(json.loads(schema[0])) if schema else None
            if expected is not None and expected != items.keys():
                # A valid account response can lag a changing catalogue. Keep
                # confirmed per-ID facts; never infer missing entries as locked.
                partial = sources.Unavailable("unverified", "partial_progress")
                if not items:
                    raise partial
                # Preserve earlier evidence for omitted IDs still in this catalogue.
                previous = db.execute(
                    "SELECT body,observed FROM achievement WHERE scope=? AND app=? AND source='progress'",
                    (c.scope, app),
                ).fetchone()
                prior = status(db, c, source, app)
                if previous and prior and prior["state"] not in ("privacy_limited", "invalid_credentials"):
                    for name, fact in json.loads(previous[0]).items():
                        if name in expected and name not in items:
                            fact.setdefault("observed", previous[1])
                            items[name] = fact
        db.execute(
            "INSERT OR REPLACE INTO achievement VALUES (?,?,?,?,?)",
            (c.scope, app, source, json.dumps(items), now),
        )
    elif source == "fx":
        db.execute("INSERT OR REPLACE INTO fx VALUES (?,?,?,?)", (*raw, now))
    else:
        raise ValueError("invalid_source")
    # The next official date starts at midnight in Kazakhstan, independent of host timezone.
    period = max(1, raw[0] + DAY - now) if source == "fx" else None
    if source == "news" and (
        app in c.profile.interests
        or c.profile.wishlist
        and db.execute(
            "SELECT 1 FROM membership WHERE scope=? AND app=? AND source='wishlist'", (c.scope, app)
        ).fetchone()
    ):
        period = 2 * HOUR
    record(db, c, source, app, now, partial, period=period)
    if partial:
        # This is evidence of the received subset, not of complete progress.
        db.execute(
            "UPDATE sync SET observed=? WHERE scope=? AND source=? AND app=? AND region=?",
            (now, *key(c, source, app)),
        )
    return partial
