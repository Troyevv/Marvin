"""Read-only briefing evidence and local fallback. Never contacts Steam."""

import json
import re
from decimal import Decimal

from . import activity, fx, read, sync
from .descriptor import ACTIVITY, LIBRARY, NEWS, WISHLIST
from .models import Price, utc


def evidence(db, c, device, rights, secret, now):
    """Bound the first context page. Reuse the public MCP projections and their filters."""
    from . import tools

    def query(name, args):
        return read.project(db, c, device, name, args, rights, now, secret, False).data

    def amount(value):
        return format(Decimal(value.minor).scaleb(-value.scale), "f") if value else None

    facts = {}
    if WISHLIST in rights:
        games = query("steam_list_wishlist", tools.Wishlist(limit=5, sort="discount"))
        if games is not None:
            rows = []
            for game in games:
                app = game.metadata.app_id
                price = game.price.value
                status = read.source_status(db, c, "store", now, app)
                rows.append(dict(
                    app_id=app, title=game.metadata.title.value, release=game.release_state.value,
                    current=amount(price.current) if price else None,
                    previous=amount(price.previous_observed) if price else None,
                    currency=price.currency if price else None,
                    discount_pct=price.discount_pct if price else None,
                    observed_at=price.observed_at if price else None, state=status.state,
                ))
            facts["wishlist"] = rows
    if NEWS in rights:
        items = query("steam_list_news", tools.News(limit=5))
        if items is not None:
            facts["news"] = [
                dict(title=item.title, app_ids=item.app_ids, published_at=item.published_at.value,
                     observed_at=item.evidence.observed_at, url=item.url, kind=item.type)
                for item in items
            ]
    if ACTIVITY in rights:
        stats = query("steam_get_activity_stats", tools.Stats(**{"from": utc(now - sync.DAY), "to": utc(now)}))
        if stats is not None:
            facts["observed_seconds_24h"] = stats.observed_seconds
            facts["activity_observed_at"] = read.source_status(db, c, "activity", now).observed_at
    return facts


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


def overview(db, c, rights, now):
    """Health of permitted local sources, independent of the existence of a daily edition."""
    rows = []
    deadlines = []
    memberships = {}
    for source, right in (("library", LIBRARY), ("wishlist", WISHLIST), ("activity", ACTIVITY)):
        if not getattr(c.profile, source):
            continue
        if not rights[right]:
            rows.append(dict(name=source, state="permission_denied"))
            continue
        status = read.source_status(db, c, source, now)
        entry = dict(name=source, **status.model_dump(mode="json"))
        if read.visible(status) and source != "activity":
            apps = sync.members(db, c, source)
            memberships[source] = apps.keys()
            entry["count"] = len(apps)
        if status.state == "fresh":
            deadlines.append(sync.status(db, c, source)["due"])
        rows.append(entry)

    owned = set(memberships.get("library", ()))
    apps = owned.union(memberships.get("wishlist", ()))
    signals = {
        (row["source"], row["app"]): row
        for row in db.execute("SELECT * FROM sync WHERE scope=? AND app>0", (c.scope,))
        if row["region"] == sync.key(c, row["source"], row["app"])[-1]
    }

    def group(name, keys):
        if not keys:
            return
        reported = [signals[key] for key in keys if key in signals]
        valid = [r for r in reported if r["state"] == "fresh" and r["due"] > now]
        deadlines.extend(r["due"] for r in valid)
        observed = max((r["observed"] for r in reported if r["observed"]), default=None)
        state = (
            "fresh"
            if len(valid) == len(keys)
            else "partial"
            if valid
            else "stale"
            if observed
            else "not_observed"
        )
        issue = next((r for r in reported if r["reason"]), None)
        rows.append(
            dict(
                name=name,
                state=state,
                count=len(valid),
                total=len(keys),
                observed_at=utc(observed).isoformat() if observed else None,
                reason=issue["reason"] if issue else None,
                retry_at=utc(issue["due"]).isoformat()
                if issue and issue["failures"] and issue["state"] != "invalid_credentials"
                else None,
            )
        )

    if c.profile.store:
        group("store", [("store", a) for a in apps])
        wishes = memberships.get("wishlist", ())
        if wishes:
            prices = [
                json.loads(body)
                for app, body in db.execute(
                    "SELECT app,price FROM metadata WHERE scope=? AND region=? AND price IS NOT NULL",
                    (c.scope, c.profile.region),
                )
                if app in wishes
                and ("store", app) in signals
                and signals["store", app]["state"] == "fresh"
                and signals["store", app]["due"] > now
            ]
            rows[-1]["prices"] = len(prices)
            discounts = [offer.get("discount_pct") for offer in prices]
            if discounts and None not in discounts:
                rows[-1]["sales"] = sum(d > 0 for d in discounts)
    if owned:
        empty = {
            r[0]
            for r in db.execute(
                "SELECT app FROM achievement WHERE scope=? AND source='schema' AND body='{}'", (c.scope,)
            )
        }
        group("achievements", [("schema" if a in empty else "progress", a) for a in owned])
    if c.profile.news:
        if rights[NEWS]:
            targets = apps.union(c.profile.interests)
            if targets:
                group("news", [("news", a) for a in targets])
            else:
                rows.append(dict(name="news", state="not_observed"))
        else:
            rows.append(dict(name="news", state="permission_denied"))
    states = {row["state"] for row in rows}
    if states == {"fresh"}:
        state = "fresh"
    elif states.intersection({"fresh", "partial"}):
        state = "partial"
    elif "stale" in states:
        state = "stale"
    elif states == {"permission_denied"}:
        state = "permission_denied"
    elif states - {"not_observed", "permission_denied"}:
        state = "unavailable"
    else:
        state = "not_observed"
    return dict(state=state, rows=rows, deadline=min(deadlines, default=None))


def project(db, c, device, start, end, now, grants, findings, excluded):
    deadlines = [end + sync.DAY]
    observations = []

    # Use the same profile, region and TTL keys as sync.status. Never date a fact by the UI read.
    current = {
        (scope, source, app, region): (due, observed)
        for scope, source, app, region, due, observed in db.execute(
            """SELECT scope,source,app,region,due,observed FROM sync
               WHERE scope=? AND state='fresh' AND due>? AND observed IS NOT NULL""",
            (c.scope, now),
        )
    }

    def fresh(source, app=0):
        record = current.get(sync.key(c, source, app))
        if not record or not getattr(c.profile, source, True):
            return False
        deadlines.append(record[0])
        observations.append(record[1])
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
    library = grants.get(LIBRARY) and fresh("library")
    wishlist = grants.get(WISHLIST) and fresh("wishlist")
    owned = sync.members(db, c, "library") if library else {}
    wishes = sync.members(db, c, "wishlist") if wishlist else {}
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
        if app not in wishes or not row["price"]:
            continue
        price = Price.model_validate_json(row["price"])
        change = meta.get("change")
        if change and (
            row["baseline"] != c.generation
            or not start < change["at"] <= end
            or wishes[app]["since"] > change["at"]
            or change["source_id"] in excluded
        ):
            change = None
        offers.append((price, app, change))

    counts = []
    if wishlist:
        counts.append(f"В желаемом · {len(wishes)}")
        if wishes and p.store:
            counts.append(f"цены · {len(offers)} из {len(wishes)}")
            sales = sum(bool(price.discount_pct) for price, _, _ in offers)
            if sales:
                counts.append(f"со скидкой · {sales}")
    if library:
        counts.append(f"В библиотеке · {len(owned)}")
    if counts:
        lines.append("   ".join(counts))
    lines.extend(text for _, text in sorted(releases, reverse=True)[:2])

    def rank(offer):
        price, app, change = offer
        return price.discount_pct or 0, change["at"] if change else 0, -app

    best = []
    for price, app, change in sorted(offers, key=rank, reverse=True)[:2]:
        parts = [title(app)]
        if price.discount_pct:
            parts.append(f"−{price.discount_pct} %")
        if change and price.current.minor != change["previous"]:
            old = price.current.model_copy(update={"minor": change["previous"]})
            direction = "Цена снизилась" if price.current.minor < old.minor else "Цена выросла"
            parts.append(f"{direction} с {money(old)} до {money(price.current)}")
        else:
            parts.append(money(price.current))
        text = " · ".join(parts)
        estimate = fx.estimate(price, rate)
        if estimate:
            deadlines.append(rate.quote.valid_until.timestamp())
            text += f" (≈ {money(estimate.amount)})"
        if change and (note := finding(change["source_id"], WISHLIST)):
            text += " · Dot — " + short(note["title"])
        lines.append(text)
        best.append({
            "title": title(app),
            "discount": price.discount_pct,
            "original": money(price.reference) if price.reference and price.discount_pct else None,
            "current": money(price.current),
            "estimate": money(estimate.amount) if estimate else None,
            "expires": rate.quote.valid_until.timestamp() if estimate else None,
        })
        if change or price.discount_pct:
            covered.add(app)

    feeds = set()
    if p.news and grants.get(NEWS):
        targets = owned.keys() | wishes.keys() | set(p.interests)
        feeds = {app for app in targets if fresh("news", app)}
    if feeds:
        seen = set()
        major, other = [], []
        for row in db.execute(
            """SELECT app,gid,body FROM news WHERE scope=? AND published>? AND published<=?
               ORDER BY published DESC,gid,app""",
            (c.scope, start, end),
        ):
            app, gid = row["app"], row["gid"]
            if app not in feeds or gid in seen:
                continue
            key = sync.event_id(c, "steam.official_news_published", gid)
            if key in excluded:
                continue
            seen.add(gid)
            news = json.loads(row["body"])
            note = finding(key, NEWS)
            group = major if important(news, note) else other
            if len(group) < 2:
                extra = " · Dot — " + short(note["title"]) if note else ""
                group.append(f"{title(app)} · {short(news['title'], 70)}{extra}")
            if len(major) == 2:
                break
        if major or other:
            lines.extend((major + other)[:2])
        else:
            lines.append(f"Проверено новостных лент · {len(feeds)} из {len(targets)}")

    if owned and (earned := achievements(db, c, start, end, owned, fresh, title)):
        lines.append(earned)

    # The five-second process heartbeat is not the lifetime of a completed play interval.
    if p.activity and grants.get(ACTIVITY) and sync.key(c, "activity") in current:
        stats = activity.stats(db, c, device, start, end, None, "day")
        if stats and stats.observed_seconds:
            top = [int(g.game_key[6:]) for g in stats.top_games if g.observed_seconds > 0]
            observations.append(current[sync.key(c, "activity")][1])
            lines.append(play_summary(stats, top, title))
            if top and top[0] in owned and top[0] in cards and stats.top_games[0].observed_seconds >= 1800:
                suggestion = recommendation(top[0], cards, wishes.keys() - owned.keys() - covered, title)
                if suggestion:
                    lines.append(suggestion)

        elif not lines and fresh("activity"):
            lines.append("Наблюдение за игровой активностью включено.")

    if not lines:
        return None
    return {
        "category": "steam",
        "title": "Игры и события Steam",
        "severity": "info",
        "availability": "available",
        "text": "\n".join(lines),
        "observed_at": utc(max(observations)).isoformat(),
        "fresh_for_seconds": sync.DAY,
        "source_deadline": min(deadlines),
        "provenance": "Steam · текущее состояние и события с " + utc(start).strftime("%d.%m %H:%M UTC"),
        "links": [],
        "offers": best,
    }
