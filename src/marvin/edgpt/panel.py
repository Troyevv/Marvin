"""Read the control centre's active tab from one committed game edition."""

from marvin.core.language import timestamp, current, tr
from .player_labels import material_names
from marvin.core.language import messages

import json
from datetime import UTC, datetime, timedelta

from .live_cards import number
from .player_labels import SHIPS, material, mission_goal, mission_name, utc_time
from .queries import latest_scope
from .outfitting import catalogue, display_module, GROUPS
from .ranks import rank_badge, rank_name

SIZE = 20


@messages
def CATEGORIES():
    return {
        "Raw": tr("edgpt.panel", "Raw"),
        "Manufactured": tr("edgpt.panel", "Manufactured"),
        "Encoded": tr("edgpt.panel", "Encoded"),
    }


def local_time(stamp):
    try:
        return timestamp(datetime.fromisoformat(stamp).astimezone(), "%d.%m.%Y · %H:%M")
    except (TypeError, ValueError, OverflowError):
        return None


def duration(seconds):
    if seconds is None:
        return tr("edgpt.panel", "Unknown duration")
    minutes = int(seconds) // 60
    if not minutes:
        return tr("edgpt.panel", "< 1 min") if seconds else tr("edgpt.panel", "0 min")
    return tr("edgpt.panel", "{0} h {1} min").format(minutes // 60, minutes % 60) if minutes >= 60 else tr("edgpt.panel", "{0} min").format(minutes)


def observed_interval(begin, finish):
    try:
        first, last = datetime.fromisoformat(begin), datetime.fromisoformat(finish)
        if first.tzinfo and last.tzinfo and last >= first:
            return first, last
    except (ValueError, TypeError, OverflowError):
        pass
    return None


def observed_playtime(rows, start, end, active_session):
    # Multiple imports can describe overlapping play. Count the union inside the selected period.
    intervals = []
    partial = False
    for row in rows:
        live = row["id"] == active_session and not row["closed"]
        pair = observed_interval(row["begin"], end.isoformat() if live else row["finish"])
        if not pair:
            partial = True
            continue
        begin, finish = max(start, pair[0]), min(end, pair[1])
        if finish >= begin:
            intervals.append((begin, finish))
        partial |= not (row["closed"] == 1 or live) or row["boundary"] not in ("Commander", "LoadGame", "NewCommander")
    if not intervals:
        return None, partial
    seconds, until = 0, start
    for begin, finish in sorted(intervals):
        seconds += max(0, (finish - max(begin, until)).total_seconds())
        until = max(until, finish)
    return seconds, partial


def project(game, tab, offset=0, period=7, query="", material_type=""):
    sections = {}
    more = False

    def page(records):
        nonlocal more
        more |= len(records) > offset + SIZE
        return records[offset : offset + SIZE]

    with game.read() as (db, c):
        env = game.envelope(db, c)
        scope = latest_scope(db, c)
        if not scope:
            return dict(sections={}, state="empty", revision=c["revision"])
        ctx = game.scope_context(db, c, scope)

        def items(section):
            return game.read_state(db, c, scope, section, recent=False, envelope=env)[
                "items"
            ]

        def first(rows, kind, key=None):
            return next(
                (
                    r["value"]
                    for r in rows
                    if r["kind"] == kind and (key is None or r["key"] == key)
                ),
                {},
            )

        def fields(*values):
            return [{"text": v or "—"} for v in values]

        if tab in (0, 1):
            ship_rows = items("ships")
            ship = first(ship_rows, "ships")
            symbol = str(ship.get("Ship") or ship.get("ShipType") or "").casefold()
            model, manufacturer = SHIPS.get(symbol, (tr("edgpt.panel", "Unknown model"), None))
            callsign = ship.get("UserShipName") or ship.get("ShipName")
            ident = ship.get("UserShipId") or ship.get("ShipIdent")
            ship_name = callsign or model
            instruments = first(ship_rows, "instruments")
            fuel = instruments.get("FuelLevel")
            shields = instruments.get("ShieldsUp")
            shield_text = (tr("edgpt.panel", "Up") if shields else tr("edgpt.panel", "Down")) if type(shields) is bool else None
            hull = ship.get("HullHealth")
            hull_text = (
                number(hull * 100, " %") if isinstance(hull, (int, float)) else "—"
            )
            if tab == 1:
                stock = items("inventory")
        if tab == 0:
            pilot = items("commander")
            location = first(pilot, "navigation", "location")
            commander = first(pilot, "commander", "LoadGame") or first(pilot, "commander", "Commander")
            amounts = [r["value"] for r in pilot if r["kind"] == "balance"]
            missions = [
                r
                for r in items("missions")
                if r["kind"] == "missions" and r["value"].get("status") in {"active", "complete"}
            ]
            session = game.read_session_summary(db, c, scope, ctx["id"])
            session_time = session["duration_seconds"]
            boundaries = observed_interval(session["first"]["source_time"], session["last"]["source_time"])
            shown_time = duration(session_time) if session_time is not None or not boundaries else (
                "≥ " + duration((boundaries[1]-boundaries[0]).total_seconds()))
            sections.update(
                location={
                    "value": location.get("StarSystem"),
                    "subtitle": next((v for v in (location.get("StationName"), location.get("Body"))
                                      if v and v != location.get("StarSystem")), tr("edgpt.panel", "Interstellar navigation")),
                },
                ship={"value": model, "detail": " · ".join(dict.fromkeys(v for v in (callsign, ident) if v and v != model))},
                credits={"value": number(amounts[0] if amounts else None, " CR")},
                fuel={"value": number(fuel, tr("edgpt.panel", " t"))},
                missionsCount={
                    "value": str(len(missions)),
                    "detail": tr("edgpt.panel", "Active in Journal"),
                },
                lastSession={
                    "active_since": session["first"]["source_time"] if session_time is not None and game.session_live(ctx, env["collector"]) else None,
                    "title": tr("edgpt.panel", "Current session") if game.session_live(ctx, env["collector"]) else tr("edgpt.panel", "Last session"),
                    "stats": [
                        shown_time,
                        number(session["known_net_credits"], " CR"),
                        str(session["changes"].get("jumps", 0)),
                    ],
                    "fields": fields(
                        local_time(session["first"]["source_time"]),
                        local_time(session["last"]["source_time"]),
                    ),
                },
                condition={
                    "silhouette": symbol if symbol in SHIPS else "unknown", "model": model,
                    "fields": fields(
                        hull_text, shield_text, number(fuel, tr("edgpt.panel", " t")), number(instruments.get("Cargo"), tr("edgpt.panel", " t"))
                    )
                },
            )
            capacity = ship.get("FuelCapacity")
            capacity = capacity.get("Main") if isinstance(capacity, dict) else capacity
            if type(fuel) in (float, int) and type(capacity) in (int, float) and capacity > 0:
                sections["condition"]["fields"][2].update(text=number(fuel) + " / " + number(capacity, tr("edgpt.panel", " t")), percent=100 * fuel / capacity)
            cargo_used, cargo_max = instruments.get("Cargo"), ship.get("CargoCapacity")
            if type(cargo_used) in (int, float) and type(cargo_max) in (int, float) and cargo_max > 0:
                sections["condition"]["fields"][3].update(text=number(cargo_used) + " / " + number(cargo_max, tr("edgpt.panel", " t")), percent=100*cargo_used/cargo_max)
            if type(hull) in (float, int):
                sections["condition"]["fields"][0]["percent"] = hull * 100
            ranks = first(pilot, "commander", "Rank")
            progress = first(pilot, "commander", "Progress")
            coverage = [
                {"kind": "rank", "category": key, "label": label, "detail": rank_name(key, ranks[key]),
                 "progress": progress.get(key), "glyph": rank_badge(key, ranks[key]),
                 "foot": number(progress[key], " %") if key in progress else tr("edgpt.panel", "Rank")}
                for key, label in (("Combat",tr("edgpt.panel", "Combat")),("Trade",tr("edgpt.panel", "Trade")),("Explore",tr("edgpt.panel", "Exploration")),
                                   ("CQC","CQC"),("Soldier",tr("edgpt.panel", "Mercenary")),("Exobiologist",tr("edgpt.panel", "Exobiology")),("Empire",tr("edgpt.panel", "Empire")),("Federation",tr("edgpt.panel", "Federation")))
                if key in ranks
            ]
            for group, field, caption, unit in (
                ("Exploration","Total_Hyperspace_Distance",tr("edgpt.panel", "Distance travelled"),tr("edgpt.panel", " ly")),
                ("Exploration","Systems_Visited",tr("edgpt.panel", "Systems visited"),""),
                ("Exploration","Greatest_Distance_From_Start",tr("edgpt.panel", "Furthest from start"),tr("edgpt.panel", " ly")),
                ("Trading","Goods_Sold",tr("edgpt.panel", "Commodities sold"),tr("edgpt.panel", " t")),
                ("Combat","Bounties_Claimed",tr("edgpt.panel", "Bounties claimed"),""),
                ("Mining","Mining_Profits",tr("edgpt.panel", "Mining earnings")," CR"),
            ):
                value = first(pilot, "statistics", group).get(field)
                if type(value) in (int, float):
                    coverage.append({"kind": "stat", "category": field, "label": caption, "detail": number(value, unit)})
            sections["commander"] = {
                "cards": coverage,
                "title": commander.get("Commander")
                or commander.get("Name")
                or tr("edgpt.panel", "Commander data"),
            }
        elif tab == 1:
            sections["loadout"] = {
                "value": ship_name, "model": model, "manufacturer": manufacturer,
                "callsign": callsign, "ident": ident,
                "silhouette": symbol if symbol in SHIPS else "unknown",
                "hull": hull * 100 if type(hull) in (float, int) else None,
                "shields": shield_text, "fuel": fuel,
                "fuel_capacity": ship.get("FuelCapacity", {}).get("Main")
                    if isinstance(ship.get("FuelCapacity"), dict) else ship.get("FuelCapacity"),
                "jump": ship.get("MaxJumpRange"), "cargo": instruments.get("Cargo"),
                "cargo_capacity": ship.get("CargoCapacity"), "mass": ship.get("UnladenMass"),
            }
            modules = [r["value"] for r in ship_rows if r["kind"] == "modules"]
            fitted = [display_module(m) for m in modules]
            sections["modules"] = {"groups": [
                {"title": title, "icon": glyph, "items": [m for m in fitted if m["group"] == key]}
                for key, (title, glyph) in GROUPS.items() if any(m["group"] == key for m in fitted)
            ]}
            fleet_rows = items("fleet")
            fleet = [r["value"] for r in fleet_rows if r["kind"] == "fleet"]
            snapshot = first(fleet_rows, "fleet_snapshot")
            sections["fleet"] = {
                "subtitle": (tr("edgpt.panel", "No ships in storage") if not fleet else tr("edgpt.panel", "From Shipyard"))
                    if snapshot else tr("edgpt.panel", "Incomplete fleet history") if fleet else tr("edgpt.panel", "No ship list from game yet"),
                "rows": [
                    [
                        v.get("Name") or SHIPS.get(str(v.get("ShipType") or "").casefold(), (tr("edgpt.panel", "Unknown model"),))[0],
                        v.get("StarSystem") or "—",
                        tr("edgpt.panel", "Retention"),
                    ]
                    for v in page(fleet)
                ]
            }
            cargo = [
                r
                for r in stock
                if r["kind"] == "stock" and r["container"].startswith("cargo/")
            ]
            cargo_names = next((r["value"].get("localised", {}) for r in stock
                               if r["kind"] == "stock_snapshot" and r["key"].startswith("cargo/")), {})
            sections["cargo"] = {
                "subtitle": tr("edgpt.panel", "Hold empty") if instruments.get("Cargo") == 0 else None,
                "rows": [
                    [(cargo_names.get(r["item"]) if current() == "ru" else None) or catalogue("commodities").get(r["item"].lower(), tr("edgpt.panel", "Unknown commodity")), number(r["value"], tr("edgpt.panel", " t")), tr("edgpt.panel", "Cargo")] for r in page(cargo)
                ]
            }
        elif tab == 2:
            stock = items("inventory")
            categories = {
                name: CATEGORIES.get(r["key"], r["key"])
                for r in stock
                if r["kind"] == "material_categories"
                for name in r["value"].get("names", [])
            }
            rows = [
                r
                for r in stock
                if r["kind"] == "stock" and r["container"] == "materials"
                and (not material_type or categories.get(r["item"]) == CATEGORIES.get(material_type))
                and query.strip().casefold() in " ".join(
                    [r["item"], *(material_names(code).get(r["item"].casefold(), "") for code in ("ru", "en"))]
                ).casefold()
            ]
            sections["materials"] = {
                "rows": [
                    [
                        material(r["item"]) or tr("edgpt.panel", "Unknown material"),
                        categories.get(r["item"], "—"),
                        number(r["value"], tr("edgpt.panel", " units")),
                    ]
                    for r in page(rows)
                ]
            }
        elif tab == 3:
            missions = [
                r["value"]
                for r in items("missions")
                if r["kind"] == "missions" and r["value"].get("status") in {"active", "complete"}
            ]
            cards = []
            for m in page(missions):
                p = m.get("objective_progress") or {}
                have, total = p.get("confirmed"), p.get("required")
                known = isinstance(have, int) and isinstance(total, int) and total > 0
                title = mission_name(m) or tr("edgpt.panel", "Commander mission")
                symbol = str(m.get("Name") or "").casefold()
                combat = "massacre" in symbol or "assassin" in symbol or m.get("KillCount") is not None
                delivery = "delivery" in symbol or "collect" in symbol or bool(m.get("Commodity"))
                expiry = m.get("Expiry")
                reference = datetime.now(UTC).isoformat() if game.session_live(ctx, env["collector"]) else ctx["source_time"]
                interval = observed_interval(reference, expiry)
                cards.append(dict(
                    title=title, icon="crosshair" if combat else "package" if delivery else "flag",
                    category=tr("edgpt.panel", "Combat operations") if combat else tr("edgpt.panel", "Supply") if delivery else tr("edgpt.panel", "Mission"),
                    status=tr("edgpt.panel", "Ready to turn in") if m.get("status") == "complete" else tr("edgpt.panel", "In progress"),
                    goal=mission_goal(m), system=m.get("NewDestinationSystem") or m.get("DestinationSystem"),
                    station=m.get("NewDestinationStation") or m.get("DestinationStation") or m.get("DestinationSettlement"),
                    percent=min(100, 100 * have / total) if known else None,
                    progress=f"{have} / {total}" if known else None,
                    reward=number(m["Reward"], " CR") if m.get("Reward") is not None else None,
                    remaining=duration((interval[1] - interval[0]).total_seconds()) if interval else None,
                    expiry=expiry, deadline=local_time(expiry), historical=reference == ctx["source_time"],
                ))
            sections["missions"] = {"missions": cards}
        elif tab == 4:
            sections, more = session_page(game, db, c, scope, ctx, env, offset, period)
        return dict(
            state="ready",
            sections=sections,
            revision=c["revision"],
            observed_at=ctx["source_time"],
            last_known=not game.session_live(ctx, env["collector"]),
            next_offset=offset + SIZE if more else None,
        )


def session_page(game, db, c, scope, ctx, env, offset, period):
    end = datetime.now(UTC)
    start = end - timedelta(days=period) if period else datetime(2014, 1, 1, tzinfo=UTC)
    # Unconfirmed save epochs are intentionally isolated by session in projections.
    # The session browser lists each observed session under its original scope.
    world, pilot, epoch = json.loads(scope)
    predicate = """s.edition=? AND json_extract(s.scope,'$[0]')=? AND json_extract(s.scope,'$[1]')=?
        AND (s.scope=? OR (? AND json_extract(s.scope,'$[2]') LIKE 'unconfirmed/%'))"""
    args = (c["active"], world, pilot, scope, epoch.startswith("unconfirmed/"))
    period_args = (*args, start.isoformat(), end.isoformat())
    select_sessions = """ FROM sessions s JOIN observations f ON f.seq=s.first_seq
        JOIN observations l ON l.seq=s.last_seq WHERE """ + predicate + """
        AND julianday(l.source_time)>=julianday(?) AND julianday(f.source_time)<julianday(?)"""
    observed = db.execute("SELECT s.scope,s.id,s.closed,f.event AS boundary,"
                          "f.source_time AS begin,l.source_time AS finish" + select_sessions +
                          " ORDER BY julianday(f.source_time) DESC,s.id", period_args).fetchall()
    count = len(observed)
    seconds, partial_time = observed_playtime(observed, start, end,
        ctx["id"] if game.session_live(ctx, env["collector"]) else None)
    sessions = observed[offset:offset+SIZE]
    more = offset + len(sessions) < count
    within = predicate + " AND julianday(o.source_time)>=julianday(?) AND julianday(o.source_time)<julianday(?)"
    def aggregate(select, table, condition):
        return db.execute("SELECT " + select + " FROM " + table + """ h JOIN observations o ON o.seq=h.seq
            JOIN sessions s ON s.edition=h.edition AND s.scope=h.scope AND s.id=h.session WHERE """
            + within + " AND " + condition, period_args).fetchone()[0]
    rows, chart = [], []
    for entry in sessions:
        report = game.read_session_summary(db, c, entry["scope"], entry["id"])
        delta = report["observed_balance_change"]
        earned = number(delta, " CR") if delta is not None else number(report["known_net_credits"], " CR")
        jumps = report["changes"].get("jumps", 0)
        seconds_seen = report["duration_seconds"]
        bounds = observed_interval(entry["begin"], entry["finish"])
        lower_bound = seconds_seen is None and bounds is not None
        if lower_bound:
            seconds_seen = (bounds[1] - bounds[0]).total_seconds()
        shown_duration = ("≥ " if lower_bound else "") + duration(seconds_seen)
        rows.append([local_time(report["first"]["source_time"]), shown_duration,
                     earned, str(jumps)])
        chart.append({"seconds": seconds_seen, "start": rows[-1][0], "jumps": jumps,
                      "income": earned, "duration": rows[-1][1],
                      "credit_basis": tr("edgpt.panel", "Between balances") if delta is not None else tr("edgpt.panel", "Based on recorded operations")})
    distance = aggregate("sum(json_extract(h.details,'$.JumpDist'))", "game_history",
                         "h.section='jumps' AND json_type(h.details,'$.JumpDist') IN ('real','integer')")
    jump_count = aggregate("count(*)", "game_history", "h.section='jumps'")
    credits = aggregate("sum(h.amount)", "ledger", "h.amount IS NOT NULL")
    # Absolute balances can confirm a change even if the individual operations are missing.
    anchors = db.execute("""SELECT h.session,h.balance FROM ledger h JOIN journal_order j ON j.seq=h.seq
        JOIN sessions s ON s.edition=h.edition AND s.scope=h.scope AND s.id=h.session
        JOIN observations o ON o.seq=h.seq WHERE """ + within + """
        AND h.kind IN ('LoadGame','CarrierBankTransfer') AND h.balance IS NOT NULL ORDER BY j.ordering""",
        period_args)
    balances = {}
    for session_id, value in anchors:
        bounds = balances.setdefault(session_id, [value, value, 0])
        bounds[1] = value
        bounds[2] += 1
    expenses = [last - first for first, last, seen in balances.values() if seen >= 2]
    period_bins = []
    bin_format = "%Y-%m-%d %H:00" if count == 1 else "%Y-%m-%d"
    buckets = db.execute("""SELECT strftime(?,o.source_time,'localtime') AS bucket,count(*) FROM game_history h
        JOIN sessions s ON s.edition=h.edition AND s.scope=h.scope AND s.id=h.session
        JOIN observations o ON o.seq=h.seq WHERE """ + within + """
        AND h.section='jumps' GROUP BY bucket ORDER BY bucket DESC LIMIT 24""", (bin_format, *period_args))
    for stamp, jumps in reversed(buckets.fetchall()):
        period_bins.append({"label": stamp, "jumps": jumps})
    sections = dict(
        sessions={"rows": rows, "chart": chart, "activity": period_bins,
                  "subtitle": tr("edgpt.panel", "Observed sessions · local time")},
        timePlayed={"value": ("≥ " if partial_time and seconds is not None else "") + duration(seconds)
                    if seconds is not None else "—", "detail": tr("edgpt.panel", "Within selected period")},
        balance={"value": number(sum(expenses) if expenses else credits, " CR"),
                 "detail": tr("edgpt.panel", "Between balance observations") if expenses else tr("edgpt.panel", "Based on recorded operations")},
        distance={"value": number(distance, tr("edgpt.panel", " ly")), "detail": tr("edgpt.panel", "Based on measured jumps")},
        visited={"value": str(jump_count) if count else "—"},
        playtime={"value": str(count), "detail": tr("edgpt.panel", "In available history")},
    )
    return sections, more
