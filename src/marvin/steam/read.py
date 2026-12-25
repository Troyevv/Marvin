"""Permission-filtered projections. No network or mutations during reads."""

import hashlib
import hmac
import json
from datetime import timedelta

from . import activity, fx, sync, tools
from . import models as m
from .descriptor import ACTIVITY, LIBRARY, NEWS, WISHLIST
from .models import Evidence, fact, utc

SOURCES = {
    "library": "steam_web",
    "activity": "windows_process",
    "wishlist": "steam_wishlist",
    "store": "steam_store",
    "news": "steam_news",
    "progress": "steam_web",
    "schema": "steam_web",
    "fx": "nbk",
}


def page(items, q, c, revision, now, secret):
    args = q.model_dump(mode="json", exclude={"cursor", "achievement_after"})
    token = getattr(q, "cursor", getattr(q, "achievement_after", None))
    limit = q.achievement_limit if isinstance(q, tools.Game) else q.limit

    def sign(offset, expires):
        data = json.dumps(
            [type(q).__name__, c.generation, revision, args, offset, expires], sort_keys=True, default=str
        )
        return f"{offset}.{expires}." + hmac.digest(secret, data.encode(), "sha256").hex()

    offset, expires = 0, int(now) + 600
    if token is not None:
        try:
            a, b, _ = token.split(".")
            offset, expires = int(a), int(b)
            if now >= expires or not hmac.compare_digest(token, sign(offset, expires)):
                raise ValueError
        except (ValueError, TypeError):
            raise ValueError("cursor_expired") from None
    end = offset + limit
    return items[offset:end], sign(end, expires) if end < len(items) else None


def source_status(db, c, source, now, app=0):
    return describe(c, source, now, sync.status(db, c, source, app))


def describe(c, source, now, row):
    if source == "library" and c.profile.library and not c.sealed and not row:
        return m.Status(source="steam_web", state="invalid_credentials", reason="missing_key")
    enabled = getattr(c.profile, source, True)
    name = SOURCES[source]
    if not enabled or not row:
        return m.Status(source=name, state="not_observed" if enabled else "disabled")
    state = row["state"]
    if state == "fresh" and row["due"] < now:
        state = "stale"
    return m.Status(
        source=name,
        state=state,
        reason=row["reason"],
        observed_at=row["observed"],
        last_attempt_at=row["attempt"],
        retry_at=row["due"]
        if (row["failures"] or row["reason"] == "host_backoff") and state != "invalid_credentials"
        else None,
    )


def visible(s):
    return (
        s.observed_at
        and s.state not in ("disabled", "privacy_limited", "invalid_credentials")
        and s.reason != "ambiguous_empty_response"
    )


def achievements(db, c, app, q, paginate, states, now):
    schema, progress = [source_status(db, c, k, now, app) for k in ("schema", "progress")]
    states.extend((schema, progress))
    data = {
        s: json.loads(body)
        for s, body in db.execute(
            "SELECT source,body FROM achievement WHERE scope=? AND app=?", (c.scope, app)
        )
    }
    definitions = data.get("schema", {}) if visible(schema) else {}
    personal = data.get("progress", {}) if visible(progress) else {}
    schema_ev = Evidence(source="steam_web", observed_at=schema.observed_at) if visible(schema) else None
    ev = Evidence(source="steam_web", observed_at=progress.observed_at) if visible(progress) else None
    reason = {"privacy_limited": "privacy_limited", "not_observed": "not_observed"}.get(
        progress.state, "not_reported" if ev else "unavailable"
    )
    keys, cursor = paginate(sorted(definitions.keys() | personal.keys()))
    items = []
    for key in keys:
        d = definitions.get(key, {})
        u = personal.get(key, {})
        item_ev = Evidence(source="steam_web", observed_at=utc(u["observed"])) if "observed" in u else ev
        hide = d.get("hidden") and not u.get("unlocked")
        items.append(
            m.Achievement(
                id=key,
                name=fact(d.get("name"), schema_ev),
                description=fact(
                    None if hide else d.get("description"),
                    schema_ev,
                    "privacy_limited" if hide else "not_reported",
                ),
                hidden=fact(d.get("hidden"), schema_ev),
                unlocked=fact(u.get("unlocked"), item_ev, reason),
                unlocked_at=fact(
                    utc(u["at"]) if u.get("unlocked") and u.get("at") else None,
                    item_ev,
                    reason if not u else "not_reported",
                ),
            )
        )
    total = len(definitions) if schema_ev and not (personal.keys() - definitions.keys()) else None
    complete = definitions.keys() == personal.keys() and not any("observed" in u for u in personal.values())
    count = sum(x["unlocked"] for x in personal.values()) if ev and complete else 0 if total == 0 else None
    return m.AchievementPage(
        unlocked=fact(count, ev or schema_ev, reason),
        total=fact(total, schema_ev),
        items=items,
        next_cursor=cursor,
    )


def history(db, c, q, start, end, paginate, *, expand=False):
    country = q.country or c.profile.country
    currency = m.CURRENCIES[country]
    if q.currency and q.currency != currency:
        raise ValueError("invalid_argument")
    key = (c.scope, q.app_id, country, currency)
    rows = db.execute(
        """SELECT * FROM prices WHERE scope=? AND app=? AND country=? AND currency=?
                        ORDER BY at""",
        key,
    ).fetchall()
    points = []
    spans = []
    for row in rows:
        first, last = row["at"], row["last_seen"]
        if first >= end or last < start:
            continue
        price = m.Price.model_validate_json(row["body"])
        # A compressed run can straddle both ends. Only count actual checks inside the window.
        checks = [t for t in json.loads(row["checks"]) if start <= t < end]
        if checks:
            spans.extend((stamp, stamp + 2 * sync.HOUR) for stamp in checks)
            # Panel charts plot the real checks, including identical prices. Keep MCP runs compressed.
            for stamp in checks if expand else checks[:1]:
                points.append(price.model_copy(update={"observed_at": utc(stamp)}))
    low = min(points, key=lambda x: x.current.minor, default=None)
    minimum = (
        m.Minimum(amount=low.current, observed_at=low.observed_at, **{"from": q.start}, to=q.to)
        if low
        else None
    )
    # The panel starts at the current price. Older pages are prepended in time
    # order. Bound gap payloads too (a year of checks can exceed the IPC limit).
    if expand:
        items, cursor = paginate(points[::-1])
        items.reverse()
        if items:
            # The signed cursor has already been checked by paginate.
            offset = int(q.cursor.split(".")[0]) if q.cursor else 0
            stop = len(spans) - offset
            if cursor:
                start = spans[stop - len(items)][0]
            if offset:
                end = spans[stop][0]
            # A request starts after TTL and completes slightly later. Treat
            # scheduler/HTTP jitter as contiguous only for drawing the chart.
            spans = [(a, b + 300) for a, b in spans[stop - len(items):stop]]
    else:
        items, cursor = paginate(points)
    return m.History(
        country=country,
        currency=currency,
        points=items,
        gaps=activity.gaps(spans, start, end),
        retained_from=utc(rows[0]["at"]) if rows else None,
        minimum_observed=minimum,
    ), cursor


def panel_options(options):
    if not isinstance(options, dict) or options.keys() - {"search", "recent", "category_label", "shown", "focus"}:
        raise ValueError("invalid_argument")
    search, recent = options.get("search", ""), options.get("recent", "")
    if not isinstance(search, str) or len(search) > 120 or recent not in ("", "recent", "old"):
        raise ValueError("invalid_argument")
    label = options.get("category_label", "")
    if not isinstance(label, str) or len(label) > 512:
        raise ValueError("invalid_argument")
    result = {"search": search, "recent": recent, "category_label": label}
    for key in ("shown", "focus"):
        ids = options.get(key, [])
        if not isinstance(ids, list) or any(type(a) is not int or not 0 < a <= 4294967295 for a in ids):
            raise ValueError("invalid_argument")
        if ids:
            result[key] = ids
    return result


def project(db, c, device, name, q, rights, now, secret, local, panel=None):
    if panel is not None and not local:
        raise ValueError("permission_denied")
    p = c.profile
    states = []
    cursor = None
    partial = False
    display = None
    out = {}
    if getattr(q, "include_display_estimate", False):
        display = fx.display(db, p.country, p.fx, c.configured, now, local)
        out["display_fx"] = display
        if panel is not None and p.fx.mode == "auto" and p.country == "KZ":
            panel["rate"] = source_status(db, c, "fx", now).model_dump(mode="json")

    def result(data):
        status = (
            "unavailable"
            if data is None
            else "partial"
            if partial or any(s.state != "fresh" for s in states)
            else "ok"
        )
        return m.Response[tools.TOOLS[name][1]](
            account_ref=c.scope,
            device_id=device,
            status=status,
            data=data,
            sources=states,
            next_cursor=cursor,
            **out,
        )

    def require(grant):
        if grant not in rights:
            raise ValueError("permission_denied")

    # Build each source index at most once per projection. Never reuse observations across snapshots.
    grouped = {}

    def indexed(source, app):
        if source not in grouped:
            grouped[source] = {
                row["app"]: row
                for row in db.execute(
                    "SELECT * FROM sync WHERE scope=? AND source=? AND region=?",
                    (c.scope, source, sync.key(c, source)[-1]),
                )
            }
        return describe(c, source, now, grouped[source].get(app))

    def state(source, app=0):
        s = source_status(db, c, source, now, app)
        states.append(s)
        return s

    def summary(source, apps):
        # One representative per outcome. Keep successful coverage alongside failures,
        # without leaking the size or the AppIDs of an inaccessible collection.
        groups = {}
        for app_id in sorted(apps):
            status = indexed(source, app_id)
            key = (status.state, status.reason)
            prior = groups.get(key)
            if prior is None or (
                status.observed_at and (not prior.observed_at or status.observed_at < prior.observed_at)
            ):
                groups[key] = status
        if not groups:
            return [state(source)]
        entries = sorted(groups.values(), key=lambda s: (s.state != "fresh", s.state, s.reason or ""))
        states.extend(entries)
        return entries

    library_status = source_status(db, c, "library", now)
    wishlist_status = source_status(db, c, "wishlist", now)

    def allowed(source, grant):
        if grant not in rights or not visible(library_status if source == "library" else wishlist_status):
            return {}
        return sync.members(db, c, source)

    owned = allowed("library", LIBRARY)
    wished = allowed("wishlist", WISHLIST)

    def paginate(items):
        if panel is not None:
            panel["total"] = len(items)
        # Bind to the actual query projections, not the last activity heartbeat.
        revision = [device, rights, display, states, hashlib.sha256(str(items).encode()).hexdigest()]
        return page(items, q, c, revision, now, secret)

    def labels(apps):
        if panel is None:
            return
        summaries = {}
        for a in apps:
            member = json.loads(owned[a]["body"]) if a in owned else {}
            row = p.store and db.execute(
                "SELECT body FROM metadata WHERE scope=? AND app=? AND region=?", (c.scope, a, p.region)
            ).fetchone()
            meta = json.loads(row[0]) if row else {}
            if meta.get("artwork"):
                panel.setdefault("artwork", {})[f"steam:{a}"] = meta["artwork"]
            summaries[f"steam:{a}"] = {"title": meta.get("title") or member.get("title"), "cover": meta.get("cover")}
        panel["labels"] = summaries

    app = int(q.game_key[6:]) if getattr(q, "game_key", None) else None
    if app and app > 4294967295:
        raise ValueError("invalid_argument")
    if hasattr(q, "start"):
        if (q.start is None) != (q.to is None):
            raise ValueError("invalid_argument")
        if q.start and (
            q.start.utcoffset()
            or q.to.utcoffset()
            or not timedelta(0) < q.to - q.start <= timedelta(days=366)
        ):
            raise ValueError("invalid_argument")
        start, end = (q.start.timestamp(), q.to.timestamp()) if q.start else (0, now + 1)
    if type(q) is tools.Empty:
        if panel is not None:
            # Whole visible collections, independent of the page, search and sale filter.
            apps = owned.keys() | wished.keys()
            cards = prices = 0
            if p.store:
                for a, has_price in db.execute(
                    "SELECT app,price IS NOT NULL FROM metadata WHERE scope=? AND region=?",
                    (c.scope, p.region),
                ):
                    cards += a in apps
                    prices += a in wished and has_price
            panel["coverage"] = {
                "total": len(apps) if visible(library_status) or visible(wishlist_status) else None,
                "cards": cards,
                "prices": prices,
                "wishes": len(wished) if visible(wishlist_status) else None,
                "owned": len(owned) if visible(library_status) else None,
                "progress": sum(bool(visible(indexed("progress", a))) for a in owned),
            }
        return result(
            m.Readiness(
                library=[state("library")] if LIBRARY in rights else None,
                activity=[state("activity")] if ACTIVITY in rights else None,
                wishlist=[state("wishlist")] if WISHLIST in rights else None,
                store=summary("store", apps if panel is not None else wished) if WISHLIST in rights else None,
                news=summary("news", set(owned) | set(wished) | set(p.interests)) if NEWS in rights else None,
                country=p.country if WISHLIST in rights else None,
                language=p.language if WISHLIST in rights else None,
            )
        )
    if isinstance(q, (tools.Sessions, tools.Stats)):
        require(ACTIVITY)
        if not visible(state("activity")):
            return result(None)
        if isinstance(q, tools.Stats):
            data = activity.stats(db, c, device, start, end, app, q.bucket)
            partial = bool(data and data.coverage_gaps)
            if data and data.top_games:
                labels([int(data.top_games[0].game_key[6:])])
        else:
            rows = activity.sessions(db, c, device, start, end, app, q.status)
            if (
                not rows
                and not db.execute(
                    "SELECT 1 FROM coverage WHERE scope=? AND device=? AND start<? AND end>?",
                    (c.scope, device, end, start),
                ).fetchone()
            ):
                return result(None)
            items, cursor = paginate([(dict(row), spans) for row, spans in rows])
            data = [activity.session(*item) for item in items]
            labels({row["app"] for row, _ in items})
        return result(data)
    if isinstance(q, tools.News):
        require(NEWS)
        if q.scope == "library":
            require(LIBRARY)
        if q.scope == "wishlist":
            require(WISHLIST)
        apps = {
            "library": set(owned),
            "wishlist": set(wished),
            "interests": set(p.interests),
            "tracked": set(owned) | set(wished) | set(p.interests),
        }[q.scope]
        partial = q.scope == "tracked" and (
            (p.library and LIBRARY not in rights) or (p.wishlist and WISHLIST not in rights)
        )
        if q.app_id:
            apps.intersection_update([q.app_id])
        coverage = summary("news", apps)
        if not p.news or not any(map(visible, coverage)):
            return result(None)
        items = {}
        for row in db.execute(
            "SELECT * FROM news WHERE scope=? AND published>=? AND published<? ORDER BY published DESC,gid,app",
            (c.scope, start, end),
        ):
            if row["app"] not in apps:
                continue
            item = m.News.model_validate_json(row["body"])
            if q.type and q.type != item.type:
                continue
            ids = items[item.news_id].app_ids if item.news_id in items else []
            items[item.news_id] = item.model_copy(
                update={"app_ids": ids + item.app_ids, "read": bool(row["seen"])}
            )
        data, cursor = paginate(list(items.values()))
        labels({item.app_ids[0] for item in data})
        return result(data)
    if isinstance(q, tools.History):
        require(WISHLIST)
        if not p.store:
            return result(None)
        state("store", q.app_id)
        data, cursor = history(db, c, q, start, end, paginate, expand=panel is not None)
        partial = bool(data.gaps)
        return result(data if data.retained_from else None)

    store = (
        {
            r["app"]: r
            for r in db.execute(
                "SELECT * FROM metadata WHERE scope=? AND region=?" + (" AND app=?" if app else ""),
                (c.scope, p.region, app) if app else (c.scope, p.region),
            )
        }
        if p.store
        else {}
    )
    local_state = source_status(db, c, "activity", now)
    installed = sync.members(db, c, "installed") if visible(local_state) and LIBRARY in rights else None

    def game(a, library):
        row = store.get(a)
        d = json.loads(row["body"]) if row else {}
        url = f"https://store.steampowered.com/app/{a}/"
        ev = Evidence(source="steam_store", observed_at=utc(row["observed"]), url=url) if row else None
        member = json.loads(owned[a]["body"]) if a in owned else {}
        web = (
            Evidence(source="steam_web", observed_at=library_status.observed_at)
            if member
            else None
        )
        meta = m.Metadata(
            app_id=a,
            game_key=f"steam:{a}",
            title=fact(d.get("title") or member.get("title"), ev if d.get("title") else web),
            genres=fact(d.get("genres"), ev),
            categories=fact(d.get("categories"), ev),
            store_url=url,
            availability=fact(d.get("availability"), ev),
            cover_url=fact(d.get("cover"), ev),
        )
        if library:
            observed = (
                Evidence(source="steam_local", observed_at=local_state.observed_at)
                if installed is not None
                else None
            )
            return m.LibraryGame(
                metadata=meta,
                owned=fact(True, web),
                installed=fact(a in installed if installed is not None else None, observed, "not_observed"),
                lifetime_minutes=fact(member.get("minutes"), web),
                last_played_at=fact(utc(member["last"]) if member.get("last") else None, web),
            )
        price = m.Price.model_validate_json(row["price"]) if row and row["price"] else None
        added = wish = None
        if a in wished:
            added = json.loads(wished[a]["body"]).get("added")
            wish = Evidence(
                source="steam_wishlist", observed_at=wishlist_status.observed_at
            )
        extra = {"display_estimate": fx.estimate(price, display)} if display else {}
        return m.WishlistGame(
            metadata=meta,
            added_at=fact(utc(added) if added else None, wish),
            release_state=fact(d.get("release"), ev),
            release_label=fact(d.get("label"), ev),
            price=fact(price, ev, "unavailable" if row else "not_observed"),
            **extra,
        )

    if isinstance(q, tools.Game):
        if q.include_achievements:
            require(LIBRARY)
        if q.include_price:
            require(WISHLIST)
        if app not in owned and app not in wished and not (WISHLIST in rights and app in store):
            raise ValueError("not_found")
        if panel is not None and app in store:
            panel["artwork"] = {q.game_key: json.loads(store[app]["body"]).get("artwork", [])}
        if panel is not None and q.include_price:
            panel["prices"] = {q.game_key: indexed("store", app).model_dump(mode="json")}
        library = game(app, True) if app in owned else None
        if library:
            state("library")
        elif app in wished:
            state("wishlist")
        state("store", app)
        extra = {}
        if q.include_price:
            wish = game(app, False) if app in store else None
            extra["price"] = wish.price if wish else fact(reason="not_observed")
            if display:
                extra["display_estimate"] = wish.display_estimate if wish else None
        progress = (
            achievements(db, c, app, q, paginate, states, now) if library and q.include_achievements else None
        )
        return result(
            m.Game(
                metadata=library.metadata if library else game(app, False).metadata,
                library=library,
                achievements=progress,
                **extra,
            )
        )
    library = isinstance(q, tools.Library)
    require(LIBRARY if library else WISHLIST)
    if not visible(state("library" if library else "wishlist")):
        return result(None)
    apps = owned if library else wished
    if apps:
        summary("store", apps)
    known, missing = [], []
    facets = {"genres": {}, "categories": {}}
    for a in sorted(apps):
        item = game(a, library)
        if library:
            meta = item.metadata
            if panel is not None:
                for key in facets:
                    for tag in getattr(meta, key).value or []:
                        if tag.label and not tag.label.startswith("#"):
                            facets[key][tag.id] = tag.label
                if panel["category_label"]:
                    if meta.categories.value is None:
                        partial = True
                        continue
                    if not any(t.label == panel["category_label"] for t in meta.categories.value):
                        continue
                if panel["recent"]:
                    last = item.last_played_at.value
                    if not last:
                        partial = True
                        continue
                    age = now - last.timestamp()
                    if (panel["recent"] == "old" and age < 90 * sync.DAY) or (
                        panel["recent"] == "recent" and age > 14 * sync.DAY
                    ):
                        continue
            minutes = item.lifetime_minutes.value
            if (
                q.query
                and not meta.title.value
                or q.genre
                and meta.genres.value is None
                or q.category
                and meta.categories.value is None
                or q.installed is not None
                and installed is None
                or q.played != "any"
                and minutes is None
            ):
                partial = True
                continue
            if (
                q.query.casefold() not in (meta.title.value or "").casefold()
                or q.genre
                and not any(t.id == q.genre for t in meta.genres.value)
                or q.category
                and not any(t.id == q.category for t in meta.categories.value)
                or q.installed is not None
                and q.installed != item.installed.value
                or q.played != "any"
                and (q.played == "never") != (minutes == 0)
            ):
                continue
            value = {
                "title": (meta.title.value or "").casefold() or None,
                "last_played": item.last_played_at.value,
                "playtime": minutes,
            }[q.sort]
        else:
            if panel is not None and panel["search"] and panel["search"] != str(a):
                title = item.metadata.title.value
                if not title:
                    partial = True
                    continue
                if panel["search"].casefold() not in title.casefold():
                    continue
            price = item.price.value
            if q.on_sale is not None:
                if not price or price.discount_pct is None:
                    partial = True
                    continue
                if q.on_sale != (price.discount_pct > 0):
                    continue
            value = {
                "added": item.added_at.value,
                "price": price.current.minor if price else None,
                "discount": price.discount_pct if price else None,
                "release": item.release_label.value,
            }[q.sort]
        if value is None:
            missing.append(item)
        else:
            known.append((value, item))
    known.sort(
        key=lambda pair: pair[0],
        reverse=q.direction == "desc" if library else q.sort in ("discount", "added"),
    )
    ordered = [x[1] for x in known] + missing
    has_more = None
    if panel is not None:
        # Refresh payloads remain bounded. IDs/order are authoritative for all loaded rows,
        # including offscreen rows that no longer match the filter.
        shown = set(panel.pop("shown", ()))
        focus = set(panel.pop("focus", ()))
        if focus:
            panel["refresh"] = True
            loaded = shown | focus
            panel["order"] = [item.metadata.app_id for item in ordered if item.metadata.app_id in loaded]
            has_more = any(item.metadata.app_id not in loaded for item in ordered)
            ordered = [item for item in ordered if item.metadata.app_id in focus]
        elif shown:
            ordered = [item for item in ordered if item.metadata.app_id not in shown]
    data, cursor = paginate(ordered)
    if panel is not None:
        if panel.get("refresh"):
            cursor = None
        panel["has_more"] = has_more if has_more is not None else bool(cursor)
        panel["total"] = len(known) + len(missing)
    if panel is not None and p.store:
        if not library:
            panel["prices"] = {
                item.metadata.game_key: indexed("store", item.metadata.app_id).model_dump(mode="json")
                for item in data
            }
        panel["artwork"] = {
            item.metadata.game_key: json.loads(store[item.metadata.app_id]["body"]).get("artwork", [])
            for item in data
            if item.metadata.app_id in store
        }
    if panel is not None and library:
        panel.update(facets)
        counts = {}
        for item in data:
            a = item.metadata.app_id
            if visible(source_status(db, c, "schema", now, a)):
                count = achievements(db, c, a, q, lambda keys: ([], None), [], now)
                counts[item.metadata.game_key] = [count.unlocked.value, count.total.value]
        panel["counts"] = counts
    return result(data)
