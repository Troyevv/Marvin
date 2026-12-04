"""Read the control centre's active tab from one committed game edition."""

import json
from importlib.resources import files
from datetime import UTC, datetime, timedelta

from .live_cards import number
from .player_labels import material, mission_goal, mission_name, utc_time
from .queries import latest_scope

SHIPS = json.loads(files("marvin.edgpt").joinpath("locales/ships.json").read_text(encoding="utf-8"))
SIZE = 20
CATEGORIES = {
    "Raw": "Сырьё",
    "Manufactured": "Промышленные",
    "Encoded": "Закодированные",
}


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
            model, manufacturer = SHIPS.get(symbol, ("Неизвестная модель", None))
            callsign = ship.get("UserShipName") or ship.get("ShipName")
            ident = ship.get("UserShipId") or ship.get("ShipIdent")
            ship_name = callsign or model
            instruments = first(ship_rows, "instruments")
            fuel = instruments.get("FuelLevel")
            shields = instruments.get("ShieldsUp")
            shield_text = ("Подняты" if shields else "Опущены") if type(shields) is bool else None
            hull = ship.get("HullHealth")
            hull_text = (
                number(hull * 100, " %") if isinstance(hull, (int, float)) else "—"
            )
            if tab == 1:
                stock = items("inventory")
        if tab == 0:
            pilot = items("commander")
            location = first(pilot, "navigation", "location")
            commander = first(pilot, "commander", "identity") or first(
                pilot, "commander"
            )
            amounts = [r["value"] for r in pilot if r["kind"] == "balance"]
            missions = [
                r
                for r in items("missions")
                if r["kind"] == "missions" and r["value"].get("status") == "active"
            ]
            session = game.read_session_summary(db, c, scope, ctx["id"])
            sections.update(
                location={
                    "value": location.get("StarSystem"),
                    "subtitle": location.get("StationName")
                    or location.get("Body")
                    or "Последнее наблюдение журнала",
                },
                ship={"value": ship_name, "detail": ship.get("ShipIdent")},
                credits={"value": number(amounts[0] if amounts else None, " CR")},
                fuel={"value": number(fuel, " т")},
                missionsCount={
                    "value": str(len(missions)),
                    "detail": "Активные в журнале",
                },
                lastSession={
                    "stats": [
                        number(session["duration_seconds"] / 60, " мин")
                        if session["duration_seconds"] is not None
                        else "—",
                        number(session["known_net_credits"], " CR"),
                        str(session["changes"].get("jumps", 0)),
                    ],
                    "fields": fields(
                        utc_time(session["first"]["source_time"]),
                        str(session["observed_events"]),
                        str(session["known_transactions"]),
                        session["last"]["filename"],
                    ),
                },
                condition={
                    "fields": fields(
                        hull_text, shield_text, number(fuel, " т")
                    )
                },
            )
            if type(hull) in (float, int):
                sections["condition"]["fields"][0]["percent"] = hull * 100
            counts = dict(
                db.execute(
                    "SELECT section, count(*) FROM entities WHERE edition=? AND scope=? GROUP BY section",
                    (c["active"], scope),
                )
            )
            coverage = []
            for group in (
                ("fleet",),
                ("engineers",),
                ("surveys", "codex"),
                ("biology",),
                ("carrier",),
                ("powerplay",),
            ):
                count = sum(counts.get(kind, 0) for kind in group)
                coverage.append(
                    {
                        "detail": number(count),
                        "foot": "Записи журнала" if count else "Нет наблюдений",
                    }
                )
            sections["commander"] = {
                "cards": coverage,
                "title": commander.get("Commander")
                or commander.get("Name")
                or "Данные командира",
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
            sections["modules"] = {
                "rows": [
                    [
                        m.get("Item_Localised") or m.get("Item") or "Модуль",
                        m.get("Slot") or "—",
                        (m.get("Engineering") or {}).get("BlueprintName") or "—",
                        number(m["Health"] * 100, " %")
                        if isinstance(m.get("Health"), (int, float))
                        else "—",
                    ]
                    for m in page(modules)
                ]
            }
            fleet = [r["value"] for r in items("fleet") if r["kind"] == "fleet"]
            sections["fleet"] = {
                "rows": [
                    [
                        v.get("Name") or v.get("ShipType") or "Корабль",
                        v.get("StarSystem") or "—",
                        "Хранение",
                    ]
                    for v in page(fleet)
                ]
            }
            cargo = [
                r
                for r in stock
                if r["kind"] == "stock" and r["container"].startswith("cargo/")
            ]
            sections["cargo"] = {
                "rows": [
                    [r["item"], number(r["value"], " т"), "Груз"] for r in page(cargo)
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
                and query.strip().casefold() in " ".join((r["item"], material(r["item"]) or "")).casefold()
            ]
            sections["materials"] = {
                "rows": [
                    [
                        material(r["item"]) or r["item"],
                        categories.get(r["item"], "—"),
                        number(r["value"], " ед."),
                    ]
                    for r in page(rows)
                ]
            }
        elif tab == 3:
            missions = [
                r["value"]
                for r in items("missions")
                if r["kind"] == "missions" and r["value"].get("status") == "active"
            ]
            cards = []
            for m in page(missions):
                p = m.get("objective_progress") or {}
                have, total = p.get("confirmed"), p.get("required")
                known = isinstance(have, int) and isinstance(total, int) and total > 0
                cards.append(
                    dict(
                        title=mission_name(m) or "Задание командира",
                        detail=" · ".join(
                            filter(
                                None,
                                [
                                    mission_goal(m),
                                    m.get("DestinationSystem"),
                                    m.get("DestinationStation"),
                                ],
                            )
                        ),
                        percent=min(100, 100 * have / total) if known else None,
                        progress=f"{have} / {total}"
                        if known
                        else "Прогресс неизвестен",
                        reward=number(m.get("Reward"), " CR"),
                        deadline=utc_time(m.get("Expiry") or m.get("Expires")),
                    )
                )
            sections["missions"] = {"missions": cards}
        elif tab == 4:
            end = datetime.now(UTC)
            stats = game.read_period_summary(
                db,
                c,
                scope,
                (end - timedelta(days=period)).isoformat(),
                end.isoformat(),
            )
            sessions = db.execute(
                """SELECT s.id FROM sessions s JOIN journal_order j ON j.seq=s.last_seq
                WHERE edition=? AND scope=? ORDER BY j.ordering DESC LIMIT ? OFFSET ?""",
                (c["active"], scope, SIZE + 1, offset),
            ).fetchall()
            more = len(sessions) > SIZE
            rows = []
            for row in sessions[:SIZE]:
                report = game.read_session_summary(db, c, scope, row[0])
                rows.append(
                    [
                        utc_time(report["first"]["source_time"]),
                        number(report["duration_seconds"] / 60, " мин")
                        if report["duration_seconds"] is not None
                        else "—",
                        number(report["known_net_credits"], " CR"),
                        number(report["observed_events"]),
                    ]
                )
            sections.update(
                sessions={"rows": rows},
                balance={"value": number(stats["known_net_credits"], " CR")},
                visited={"value": str(stats["changes"].get("jumps", 0))},
                playtime={"value": number(len(stats["sessions_with_changes"]))},
            )
        return dict(
            state="ready",
            sections=sections,
            revision=c["revision"],
            observed_at=ctx["source_time"],
            last_known=env["collector"].get("game_running") is not True
            or ctx["session_status"] != "open_observed",
            next_offset=offset + SIZE if more else None,
        )
