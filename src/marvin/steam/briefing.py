"""Private, read-only projection of an existing Dot edition. Never contacts Steam."""

import json
import re
from decimal import Decimal

from . import activity, fx, read, sync
from .descriptor import ACTIVITY, LIBRARY, NEWS, WISHLIST
from .models import Price, utc


def money(amount):
    return f"{Decimal(amount.minor).scaleb(-amount.scale):f} {amount.currency}".replace(".", ",")


def short(text, limit=55):
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def important(news, note):
    if news["type"] == "dlc":
        return True
    if news["type"] not in ("update", "announcement"):
        return False
    if note and note["kind"] == "interesting_update":
        return True
    return bool(
        re.search(
            r"\b(major (?:content )?update|expansion|dlc|(?:крупн|масштабн)\w* обновлени\w*|дополнени\w*)\b",
            news["title"],
            re.IGNORECASE,
        )
    )


def achievements(db, c, start, end, owned, fresh, title):
    unlocked = []
    for app, body in db.execute(
        "SELECT app,body FROM achievement WHERE scope=? AND source='progress' AND observed>?",
        (c.scope, start),
    ):
        if app not in owned or not fresh("progress", app):
            continue
        for key, fact in json.loads(body).items():
            if fact["unlocked"] and fact["at"] and start < fact["at"] <= end:
                unlocked.append((fact["at"], app, key))
    if unlocked:
        _, app, key = max(unlocked)
        schema = db.execute(
            "SELECT body FROM achievement WHERE scope=? AND app=? AND source='schema'",
            (c.scope, app),
        ).fetchone()
        name = json.loads(schema[0]).get(key, {}).get("name") if schema and fresh("schema", app) else None
        return f"Получено достижений · {len(unlocked)}. {title(app)}" + (
            f" — {short(name)}" if name else ""
        )


def play_summary(stats, top, title):
    hours, seconds = divmod(stats.observed_seconds, 3600)
    duration = (
        f"{hours} ч {seconds // 60} мин"
        if hours
        else (f"{seconds // 60} мин" if seconds >= 60 else f"{seconds} с")
    )
    text = f"Наблюдалось {duration} · начато сессий {stats.session_count}"
    if top:
        text += " · лидеры по времени — " + ", ".join(title(a) for a in top[:2])
    if stats.coverage_gaps:
        text += " · есть пропуски"
    return text


def recommendation(leader, cards, candidates, title):
    def genres(a):
        return {g["id"]: g["label"] for g in cards[a][0]["genres"] or [] if g["label"] and g["id"] != 70}

    favorite = genres(leader)
    for app in sorted(candidates.intersection(cards)):
        match = favorite.keys() & genres(app).keys()
        if match:
            return f"Из желаемого — {title(app)}. Общий жанр с {title(leader)} — {short(favorite[min(match)])}."


def project(db, c, device, start, end, now, grants, findings, excluded):
    deadlines = [end + sync.DAY]

    # One read for the whole collection. Apply the same source, region and TTL keys as sync.status.
    current = {
        (scope, source, app, region): due
        for scope, source, app, region, due in db.execute(
            "SELECT scope,source,app,region,due FROM sync WHERE scope=? AND state='fresh' AND due>?",
            (c.scope, now),
        )
    }

    def fresh(source, app=0):
        due = current.get(sync.key(c, source, app))
        if not due or not getattr(c.profile, source, True):
            return False
        deadlines.append(due)
        return True

    def finding(key, right):
        item = findings.get(key)
        if (
            item
            and item["grant_id"]
            and item["grant_id"] == grants.get("dot_proactive")
            and item["source_grant"]
            and item["source_grant"] == grants.get(right)
        ):
            return item

    p = c.profile
    owned = sync.members(db, c, "library") if grants.get(LIBRARY) and fresh("library") else {}
    wishes = sync.members(db, c, "wishlist") if grants.get(WISHLIST) and fresh("wishlist") else {}
    titles = {a: json.loads(r["body"]).get("title") for a, r in owned.items()}
    cards = {}
    if p.store:
        for row in db.execute("SELECT * FROM metadata WHERE scope=? AND region=?", (c.scope, p.region)):
            app = row["app"]
            if (app in owned or app in wishes) and fresh("store", app):
                meta = json.loads(row["body"])
                titles[app] = meta["title"]
                cards[app] = (meta, row)

    def title(app):
        return short(titles.get(app) or f"AppID {app}", 40)

    lines = []
    releases, offers = [], []
    covered = set()
    rate = fx.display(db, p.country, p.fx, c.configured, now, True) if wishes and p.store else None
    for app, (meta, row) in cards.items():
        released = meta.get("released_at", 0)
        key = sync.event_id(c, "steam.wishlist_released", app)
        if (
            start < released <= end
            and key not in excluded
            and (
                app in wishes
                and wishes[app]["since"] <= released
                or app in owned
                and owned[app]["since"] <= released
                and meta.get("prior_state") == "early_access"
            )
        ):
            label = (
                "вышла из раннего доступа" if meta["prior_state"] == "early_access" else "состоялся релиз"
            )
            note = finding(key, WISHLIST) if app in wishes else None
            extra = " · Dot — " + short(note["title"]) if note else ""
            releases.append((released, f"{title(app)} — {label}{extra}"))
            covered.add(app)
        change = meta.get("change")
        if (
            app not in wishes
            or not change
            or row["baseline"] != c.generation
            or not row["price"]
            or not start < change["at"] <= end
            or wishes[app]["since"] > change["at"]
            or change["source_id"] in excluded
        ):
            continue
        price = Price.model_validate_json(row["price"])
        old = change["previous"]
        delta = price.current.minor - old
        if not change["discount"] and (not old or abs(delta) * 10 < old):
            continue
        label = (
            f"−{price.discount_pct} %"
            if change["discount"]
            else ("Цена снизилась" if delta < 0 else "Цена выросла")
        )
        text = f"{title(app)} · {label} · {money(price.current)}"
        estimate = fx.estimate(price, rate)
        if estimate:
            deadlines.append(rate.quote.valid_until.timestamp())
            text += f" (≈ {money(estimate.amount)})"
        note = finding(change["source_id"], WISHLIST)
        if note:
            text += " · Dot — " + short(note["title"])
        offers.append((bool(note), price.discount_pct or 0, change["at"], text))
        covered.add(app)
    lines.extend(text for _, text in sorted(releases, reverse=True)[:2])
    lines.extend(item[-1] for item in sorted(offers, reverse=True)[:2])

    if owned and p.news and grants.get(NEWS):
        seen = set()
        for row in db.execute(
            "SELECT app,gid,body FROM news WHERE scope=? AND published>? AND published<=? ORDER BY published DESC",
            (c.scope, start, end),
        ):
            app, gid = row["app"], row["gid"]
            key = sync.event_id(c, "steam.official_news_published", gid)
            if app not in owned or gid in seen or key in excluded or not fresh("news", app):
                continue
            news = json.loads(row["body"])
            note = finding(key, NEWS)
            if not important(news, note):
                continue
            extra = " · Dot — " + short(note["title"]) if note else ""
            lines.append(f"{title(app)} · {short(news['title'], 70)}{extra}")
            seen.add(gid)
            if len(seen) == 2:
                break

    if owned and (earned := achievements(db, c, start, end, owned, fresh, title)):
        lines.append(earned)

    if p.activity and grants.get(ACTIVITY) and read.visible(read.source_status(db, c, "activity", now)):
        stats = activity.stats(db, c, device, start, end, None, "day")
        if stats and stats.observed_seconds:
            top = [int(g.game_key[6:]) for g in stats.top_games if g.observed_seconds > 0]
            lines.append(play_summary(stats, top, title))
            if top and top[0] in owned and top[0] in cards and stats.top_games[0].observed_seconds >= 1800:
                suggestion = recommendation(top[0], cards, wishes.keys() - owned.keys() - covered, title)
                if suggestion:
                    lines.append(suggestion)

    if not lines:
        return None
    return {
        "category": "steam",
        "title": "Игры и события Steam",
        "severity": "info",
        "availability": "available",
        "text": "\n".join(lines),
        "observed_at": utc(end).isoformat(),
        "fresh_for_seconds": sync.DAY,
        "source_deadline": min(deadlines),
        "provenance": "Steam · локальные данные за период с " + utc(start).strftime("%d.%m %H:%M UTC"),
        "links": [],
    }
