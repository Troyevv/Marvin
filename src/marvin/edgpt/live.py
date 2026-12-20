"""Private, read-only cockpit feed over one committed EDGPT edition per request."""

import hashlib
import json
import os
from datetime import UTC, datetime

from . import science
from .flight_state import empty_flight, fit_reply, snapshot, stale_plan
from .live_cards import (
    Card,
    Instrument,
    activity_card,
    fact,
    label,
    mission_card,
    number,
    route_card,
)
from .player_labels import mission_goal, mission_name, name
from .ranks import rank_badge, rank_name

# Narrow the chronological scan to actions with cockpit semantics.
ACTIONS = (
    "Missions",
    "MissionAccepted",
    "MissionCompleted",
    "MissionFailed",
    "MissionAbandoned",
    "MissionRedirected",
    "CargoDepot",
    "FSDJump",
    "NavRoute",
    "NavRouteClear",
    "SupercruiseEntry",
    "SupercruiseExit",
    "CarrierJump",
    "Location",
    "Loadout",
    "LoadGame",
    "ShipyardSwap",
    "ShipyardNew",
    "ShipyardBuy",
    "HullDamage",
    "Docked",
    "Undocked",
    "Promotion",
    "Shutdown",
    "MaterialCollected",
    "MaterialDiscarded",
    "MaterialTrade",
    "EngineerCraft",
    "Synthesis",
    "Bounty",
    "FactionKillBond",
    "CapShipBond",
    "ScanOrganic",
    "SellOrganicData",
    "CodexEntry",
)
SECTIONS = (
    "missions",
    "jumps",
    "routes",
    "combat",
    "inventory",
    "exploration",
    "visits",
    "state",
    "sessions",
)
PICKS = (
    " AND h.action IN ("
    + ",".join("?" for _ in ACTIONS)
    + ") AND h.section IN ("
    + ",".join("?" for _ in SECTIONS)
    + ")"
)


def fresh(stamp, now):
    try:
        age = (now - datetime.fromisoformat(stamp)).total_seconds()
        return -2 <= age <= 30
    except (ValueError, TypeError, OverflowError):
        return False


def mission_at(db, base, change):
    """Previous projection deltas supply the mission label and terms as of this change."""
    data = {}
    for (raw,) in db.execute(
        """SELECT details FROM game_history WHERE edition=? AND scope=? AND section='missions'
           AND object=? AND ordering<=? ORDER BY ordering""",
        (*base, change["object"], change["ordering"]),
    ):
        data.update(json.loads(raw))
    return data


def warning(db, base, c, threshold):
    d = c["details"]
    fuel = c["section"] == "jumps"
    if fuel and (d.get("Taxi") or d.get("Multicrew")):
        return None
    if not fuel and (d.get("PlayerPilot") is not True or d.get("Fighter") is True):
        return None
    ship = d.get("ship_id") if fuel else c["object"]
    if not ship:
        return None
    val = d.get("FuelLevel" if fuel else "Health")
    if type(val) not in (int, float) or val < 0 or (not fuel and val > 1):
        return None
    low = threshold if fuel else threshold / 100
    high = low + (1 if fuel else 0.05)
    if val > low:
        return None
    # Look up the previous decisive observation. Values inside the dead band retain state.
    # This also restores the latch after restart without a second writable store.
    field = "FuelLevel" if fuel else "Health"
    expr = f"json_extract(details,'$.{field}')"
    owner = (
        " AND json_extract(details,'$.ship_id')=? AND coalesce(json_extract(details,'$.Taxi'),0)=0"
        " AND coalesce(json_extract(details,'$.Multicrew'),0)=0"
        if fuel
        else " AND object=? AND json_extract(details,'$.PlayerPilot')=1"
        " AND coalesce(json_extract(details,'$.Fighter'),0)=0 AND " + expr + "<=1"
    )
    previous = db.execute(
        f"""SELECT {expr} FROM game_history WHERE edition=? AND scope=? AND session=? AND section=?
            AND action=? AND ordering<? {owner} AND json_type(details,'$.{field}') IN ('real','integer')
            AND {expr}>=0 AND ({expr}<=? OR {expr}>=?) ORDER BY ordering DESC LIMIT 1""",
        (
            *base,
            c["session"],
            c["section"],
            c["action"],
            c["ordering"],
            ship,
            low,
            high,
        ),
    ).fetchone()
    if previous and previous[0] <= low:
        return None
    hud = Instrument(
        "fuel" if fuel else "hull",
        "gas-pump" if fuel else "shield",
        "В БАКЕ" if fuel else "ЦЕЛОСТНОСТЬ",
        number(val if fuel else val * 100),
        "т" if fuel else "%",
        "Ниже порога",
        "danger",
        [fact("Порог", number(threshold, " т" if fuel else "%"))],
        ratio=min(1, val / (2 * low)) if fuel else val,
        threshold=0.5 if fuel else low,
    )
    return Card(
        "warnings",
        "Низкий запас топлива" if fuel else "Повреждение корпуса",
        label(d.get("StarSystem") or ""),
        [fact("Остаток", number(val, " т") if fuel else number(val * 100, "%"))],
        priority=3,
        instrument=hud,
    )


def current_session(module, db, c):
    directory = os.path.normcase(str(module.source.parent.resolve()))
    session = db.execute(
        """SELECT s.*,o.commander,o.source FROM sessions s JOIN observations o ON o.seq=s.last_seq
        JOIN journal_sources f ON f.id=o.source JOIN journal_order j ON j.seq=o.seq
        WHERE s.edition=? AND f.directory=? ORDER BY j.ordering DESC LIMIT 1""",
        (c["active"], directory),
    ).fetchone()
    return directory, session


class Cockpit:
    def __init__(self, module):
        self.module = module

    def cards(self, db, edition, change, cmd, *, live=False):
        c = self.module.game.change(db, change)
        c["ordering"] = change["ordering"]
        base = (edition, c["scope"])
        section, action, d = c["section"], c["action"], c["details"]
        card = None
        if section == "missions" and c["object"]:
            if live and action == "CargoDepot" and d.get("objective_progress") == d.get("previous_progress"):
                return []
            data = mission_at(db, base, c)
            if action == "MissionCompleted":
                visit = db.execute(
                    """SELECT details FROM game_history WHERE edition=? AND scope=? AND
                    session=? AND section='visits' AND action IN ('Location','Docked','Undocked','FSDJump','CarrierJump','SupercruiseEntry')
                    AND ordering<=? ORDER BY ordering DESC LIMIT 1""",
                    (*base, c["session"], c["ordering"]),
                ).fetchone()
                site = json.loads(visit[0]) if visit else {}
                if site.get("Docked") and site.get("StationName"):
                    data["observed_handover"] = site["StationName"]
            card = mission_card(data, action, d.get("previous_progress"))
        elif section == "routes":
            # Replacement and clearing record an end for the old revision as well.
            status = d.get("status")
            if status != "replaced":
                card = route_card(d)
        elif section == "jumps":
            if d.get("revision_id") and d.get("status") in {"en_route", "arrived"}:
                plan = db.execute(
                    """SELECT json_extract(details,'$.destination'),json_extract(details,'$.route_length_ly'),data_seq,json_extract(details,'$.stops')
                       FROM game_history WHERE edition=? AND scope=? AND section='routes' AND object=?
                       AND json_type(details,'$.stops')='array' AND ordering<=? ORDER BY ordering DESC LIMIT 1""",
                    (*base, d["revision_id"], c["ordering"]),
                ).fetchone()
                if live and plan and d.get("status") != "arrived" and stale_plan(db, plan[2]):
                    d = {
                        k: d[k]
                        for k in ("JumpDist", "StarSystem", "FuelLevel")
                        if k in d
                    } | {"status": "stale_plan"}
                elif plan:
                    if plan[0]:
                        d["destination"] = json.loads(plan[0])
                    d.update(
                        route_length_ly=plan[1],
                        stops=json.loads(plan[3]),
                    )
            card = route_card(d, jump=True)
        elif section == "sessions" and action == "Shutdown":
            (jumps,) = db.execute(
                "SELECT count(*) FROM game_history WHERE edition=? AND scope=? AND session=? AND section='jumps' AND ordering<=?",
                (*base, c["session"], c["ordering"]),
            ).fetchone()
            (credits,) = db.execute(
                "SELECT sum(amount) FROM ledger l JOIN journal_order j ON j.seq=l.seq WHERE edition=? AND scope=? AND session=? AND j.ordering<=?",
                (*base, c["session"], c["ordering"]),
            ).fetchone()
            finances = (
                [fact("По известным операциям", number(credits, " CR"))]
                if credits is not None
                else []
            )
            card = Card(
                "commander",
                "Сеанс завершён",
                facts=[fact("Гиперпрыжки", jumps), *finances],
                instrument=Instrument(
                    "session",
                    "clock",
                    "ГИПЕРПРЫЖКИ",
                    number(jumps),
                    state="Сеанс закрыт",
                    readings=finances,
                ),
            )
        else:
            if section == "combat" and d.get("candidate_missions"):
                names = []
                for candidate in d["candidate_missions"]:
                    terms = mission_at(
                        db, base, dict(c, object=candidate["mission_id"])
                    )
                    title, goal = mission_name(terms), mission_goal(terms)
                    if title or goal:
                        names.append(
                            (
                                title or "Возможная цель задания",
                                goal or "Цель не указана",
                            )
                        )
                d["named_candidates"] = names
            card = activity_card(c)
            if card and action == "Promotion":
                rank = db.execute(
                    """SELECT data,field_sources FROM entities WHERE edition=? AND scope=?
                    AND section='commander' AND object='Rank'""",
                    base,
                ).fetchone()
                if rank:
                    values = json.loads(rank["data"])
                    names = {
                        "Combat": "Бой",
                        "Trade": "Торговля",
                        "Explore": "Исследования",
                        "Soldier": "Наёмник",
                        "Exobiologist": "Экзобиолог",
                        "Empire": "Империя",
                        "Federation": "Федерация",
                        "CQC": "CQC",
                    }
                    promoted = [
                        k for k, seq in json.loads(rank["field_sources"]).items()
                        if k in names
                        and seq == c["revision"]
                        and type(values.get(k)) is int
                    ]
                    if promoted:
                        steps = [fact(names[k], rank_name(k, values[k])) for k in promoted]
                        card.instrument.glyph = rank_badge(promoted[0], values[promoted[0]]) or card.instrument.glyph
                        card.instrument.value = steps[0]["value"]
                        card.instrument.caption = "РАНГ"
                        card.instrument.state = steps[0]["label"]
                        card.instrument.readings = steps[1:]
                        card.facts = steps
        cards = [card] if card else []
        if section == "jumps" or (section == "combat" and action == "HullDamage"):
            alert = warning(db, base, c, cmd.fuel if section == "jumps" else cmd.hull)
            if alert:
                cards.append(alert)
        return [item.wire(c) for item in cards]

    def deadlines(self, db, base, session, cmd, now):
        # Expiry is a published deadline. Crossing it is not evidence of MissionFailed.
        ms = int(now.timestamp() * 1000)
        if not (
            0 < ms - cmd.checked_ms <= 30000
            and self.module.game_running is True
            and not session["closed"]
        ):
            return []
        rows = db.execute(
            """SELECT object,data,json_extract(field_sources,'$.Expiry') FROM entities
            WHERE edition=? AND scope=? AND section='missions' AND json_extract(data,'$.status')='active'
            AND (julianday(json_extract(data,'$.Expiry'))-2440587.5)*86400 BETWEEN ? AND ?""",
            (*base, cmd.checked_ms / 1000 - 1, ms / 1000 + 1),
        )
        cards = []
        for key, raw, seq in rows:
            data = json.loads(raw)
            stamp = datetime.fromisoformat(data["Expiry"])
            if (
                not stamp.tzinfo
                or not cmd.checked_ms < round(stamp.timestamp() * 1000) <= ms
            ):
                continue
            source = self.module.game.provenance(db, seq)
            if not source:
                continue
            mission = mission_card(data)
            mission.detail = "Указанный срок истёк · исход миссии пока неизвестен"
            mission.instrument.state = "Срок истёк · исход неизвестен"
            mission.instrument.tone = "caution"
            change = {
                "id": f"deadline/{source['prefix_hash']}/{key}",
                "scope": base[1],
                "session": session["id"],
                "revision": seq,
                "provenance": source,
                "journal": None,
                "live_eligible": True,
            }
            cards.append(mission.wire(change) | {"effective_at": data["Expiry"]})
        return cards

    def read(self, cmd, clock=None):
        game = self.module.game
        now = clock or datetime.now(UTC)
        result = {
            "checked_ms": int(now.timestamp() * 1000),
            "version": 1,
            "revision": 0,
            "context": "",
            "cards": [],
            "reset": True,
            "flight": empty_flight("module_unavailable"),
        }
        if not self.module.store:
            return result
        with game.read() as (db, c):
            directory, session = current_session(self.module, db, c)
            result["revision"] = c["revision"]
            from . import terminal
            if cmd.view == "cockpit":
                result["flight"] = snapshot(self.module, db, c, session, directory)
            elif not session:
                return {"error":"scope_changed"}
            if not session:
                return result
            scope = session["scope"]
            if cmd.view != "cockpit":
                context = terminal.digest([directory, scope, session["id"]])
                return terminal.page(self.module, db, c, session, context, cmd)
            key = hashlib.sha256(
                json.dumps(
                    [directory, scope, session["id"], c["active"], c["replay_revision"]]
                ).encode()
            ).hexdigest()
            base = (c["active"], scope)
            result.update(
                context=key,
                reset=key != cmd.context
                or cmd.after < c["replay_revision"]
                or cmd.after > c["revision"],
            )
            fallback = not getattr(self.module, "flight_feed", None) and result["flight"]["active"]
            summary, bodies, _ = game.science(db, c, scope, session["id"], now,
                                             field_context=result["flight"]["context"] if fallback else None)
            for body in bodies:
                if "field" in body:
                    result["flight"]["exobiology"] = body.pop("field")
            result["flight"]["science"] = research = science.cockpit(summary, bodies)
            # Status snapshots alone never require a new expedition read.
            result["flight"]["journal_key"] = f"{session['last_seq']}/{c['replay_revision']}"
            from . import plan_live
            handled_redirect = plan_live.update(game, db, c, result, cmd, now)
            if cmd.dashboard:
                result["dashboard"] = self.dashboard(db, base, session, cmd, now, c)
            if (
                self.module.state == "running"
                and not result["reset"]
                and cmd.after >= 0
            ):
                result["cards"] = (result["cards"] + self.deadlines(db, base, session, cmd, now))[:12]
            if (
                self.module.state != "running"
                or cmd.after < 0
                or cmd.after >= c["revision"]
            ):
                return fit_reply(result)
            floor = max(cmd.after, c["replay_revision"])
            # Restoring an Active list is not a set of acceptances. Preserve
            # actual transitions, and leave the complete list in history.
            rows = db.execute(
                game.change_select()
                + """ WHERE h.edition=? AND h.scope=? AND h.session=?
                AND h.seq>? AND h.seq<=? AND l.published=1
                AND (h.action!='Missions' OR (json_extract(h.details,'$.previous_status') IS NOT NULL
                     AND json_extract(h.details,'$.status')!='active'))"""
                + PICKS
                # Protect the two warning inputs before the first cut, not
                # only when limiting the resulting cards to the IPC budget.
                + """ ORDER BY (h.section='jumps' OR h.action='HullDamage') DESC,
                     h.seq DESC,h.section,h.object LIMIT 48""",
                (*base, session["id"], floor, c["revision"], *ACTIONS, *SECTIONS),
            ).fetchall()
            for row in reversed(rows):
                if row["action"] == "MissionRedirected" and row["object"] == handled_redirect:
                    continue
                if row["action"] == "ScanOrganic":
                    from . import surface
                    change = game.change(db, row)
                    d = change["details"]
                    if d.get("Species") and d.get("Genus") and "Body" in d and d.get("SystemAddress"):
                        if fresh(change["provenance"]["source_time"], now) and (card := surface.episode(research, change)):
                            result["cards"].append(card)
                        continue
                if fresh(game.provenance(db, row["seq"])["source_time"], now):
                    result["cards"].extend(
                        self.cards(db, c["active"], row, cmd, live=True)
                    )
            if research["system_address"] and not result["reset"]:
                # Separate limit: a burst of Scan records must not crowd out HUD-A events.
                scans = db.execute(game.change_select() + """
                    WHERE h.edition=? AND h.scope=? AND h.session=? AND h.seq>? AND h.seq<=?
                    AND l.published=1 AND ((h.section='exploration' AND h.object>=? AND h.object<?
                    AND h.action IN ('Scan','FSSBodySignals','FSSDiscoveryScan','FSSAllBodiesFound',
                                     'SAASignalsFound','SAAScanComplete')) OR
                    (h.section='visits' AND h.object=? AND h.action IN ('FSDJump','CarrierJump','Touchdown','ApproachBody')))
                    ORDER BY CASE h.action WHEN 'Touchdown' THEN 0 WHEN 'SAASignalsFound' THEN 1
                         WHEN 'FSSBodySignals' THEN 2 ELSE 3 END, h.seq DESC LIMIT 12""",
                    (*base, session["id"], floor, c["revision"], research["system_address"]+"/",
                     research["system_address"]+"0", research["system_address"]))
                for scan in scans:
                    change = game.change(db, scan)
                    if fresh(change["provenance"]["source_time"], now) and (card := science.episode(research, change)):
                        result["cards"].append(card)
                        break
            # Retain high priorities during bursts and bound local IPC independently of the overlay queue.
            result["cards"] = sorted(
                result["cards"],
                key=lambda x: (x["priority"], x["revision"]),
                reverse=True,
            )[:12]
            if (
                len(json.dumps(result["cards"], ensure_ascii=False).encode())
                > 44 * 1024
            ):
                # The overlay reads instrument data. Full evidence remains on history pages.
                for card in result["cards"]:
                    card["facts"] = []
            return fit_reply(result)

    def dashboard(self, db, base, session, cmd, now, control):
        rows = db.execute(
            """SELECT object,data FROM entities WHERE edition=? AND scope=? AND section='missions'
            AND json_extract(data,'$.status') IN ('active','complete') ORDER BY object LIMIT 7 OFFSET ?""",
            (*base, cmd.mission_offset),
        ).fetchall()
        more_missions = len(rows) > 6
        missions = []
        for key, raw in rows[:6]:
            data = json.loads(raw)
            card = mission_card(data)
            try:
                if (
                    data.get("status") == "active"
                    and datetime.fromisoformat(data["Expiry"]) <= now
                ):
                    card.detail += " · указанный срок истёк"
            except (KeyError, ValueError, TypeError):
                pass
            missions.append(card.view() | {"key": key})
        nav = {
            key: json.loads(raw)
            for key, raw in db.execute(
                """SELECT object,data FROM entities WHERE edition=? AND scope=?
               AND section='navigation' AND owner=? AND object IN ('location','route','target')""",
                (*base, session["id"]),
            )
        }
        route = route_card(nav["route"]) if "route" in nav else None
        if route and nav["route"].get("status") not in {"arrived", "clear_pending"} and stale_plan(db, nav["route"].get("route_source_seq")):
            route = route_card({"status": "stale_plan"})
        history = []
        rows = db.execute(
            self.module.game.change_select()
            + " WHERE h.edition=? AND h.scope=?"
            + PICKS
            + " AND o.source=? ORDER BY h.ordering DESC,h.section,h.object LIMIT 13 OFFSET ?",
            (*base, *ACTIONS, *SECTIONS, session["source"], cmd.history_offset),
        ).fetchall()
        consumed = used = 0
        for row in rows[:12]:
            entries = self.cards(db, base[0], row, cmd)
            cost = len(json.dumps(entries, ensure_ascii=False).encode())
            if consumed and used + cost > 54 * 1024:
                break
            history.extend(entries)
            used += cost
            consumed += 1
        pilot = db.execute(
            """SELECT data FROM entities WHERE edition=? AND scope=? AND section='commander'
                AND object IN ('LoadGame','Commander','NewCommander') ORDER BY seq DESC LIMIT 1""",
            base,
        ).fetchone()
        info = json.loads(pilot[0]) if pilot else {}
        commander = name(info.get("Commander") or info.get("Name")) or "Командир"
        return {
            "mission_offset": cmd.mission_offset,
            "history_offset": cmd.history_offset,
            "commander": commander,
            "session": session["id"],
            "closed": bool(session["closed"]),
            "fresh": self.module.state == "running"
            and self.module.game_running is True
            and not session["closed"]
            and self.module.available is True
            and self.module.game.envelope(db, control)["up_to_date"],
            "system": label(nav.get("location", {}).get("StarSystem")),
            "target": label(nav.get("target", {}).get("Name")),
            "route": (
                route.view() | {"revision": nav["route"].get("revision_id")}
                if route
                else {}
            ),
            "missions": missions,
            "more_missions": more_missions,
            "history": history,
            "more_history": len(rows) > consumed,
            "next_history": cmd.history_offset + consumed,
        }


def assistant_context(module, pid):
    """Resolve the current Live session without preparing a dashboard or a report."""
    from .queries import SECTION_TOOLS

    process = module.game_process
    if not process or process.pid != pid:
        return None
    access = module.probe.access
    generation = access.generation("edgpt_game")
    with module.game.read() as (db, control):
        directory, session = current_session(module, db, control)
        if not session or session["closed"] or module.game_running is not True:
            return None
        scope = session["scope"]
        context = module.game.scope_context(db, control, scope, session["id"])
        if not module.game.session_live(context, {"game_running": True}):
            return None
        current = module.game.envelope(db, control)["up_to_date"]
        stamp = module.revision
        info = dict(game_id="elite_dangerous", available=True, source_type="journal",
                    scope=scope, session_id=session["id"], snapshot_id=control["revision"],
                    source_time=context["source_time"], freshness="live" if current else "projection_pending",
                    views=list(SECTION_TOOLS) + ["science", "expedition", "engineering"],
                    tools=list(SECTION_TOOLS.values()) + ["edgpt_list_engineering_plans",
                          "edgpt_get_engineering_plan", "edgpt_get_engineering_options"])

    def guard():
        if (module.state != "running" or module.game_process != process or not module.available
                or module.game_running is not True or access.generation("edgpt_game") != generation):
            raise ValueError("permission_denied")
        if module.revision != stamp:
            # New telemetry within the same flight is expected between tool calls.
            with module.game.read() as (db, latest):
                folder, active = current_session(module, db, latest)
                if (folder != directory or not active or active["closed"]
                        or active["scope"] != scope or active["id"] != session["id"]):
                    raise ValueError("permission_denied")

    guard()
    return (generation, directory, scope, session["id"]), info, guard
