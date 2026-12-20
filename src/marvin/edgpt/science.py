"""Current-system read model over the same Journal facts as the Encyclopedia atlas."""

import json
from collections import defaultdict

from . import surface
from .atlas import body_id, local_body, truth
from .edexo import article, catalogue, estimate
from .stations import number, text, uid


def count(value):
    return value if type(value) is int and 0 <= value <= 100000 else None


def biological(data):
    signals = data.get("Signals")
    if not isinstance(signals, list):
        return None
    for signal in signals:
        if isinstance(signal, dict) and signal.get("Type") == "$SAA_SignalType_Biological;":
            return count(signal.get("Count"))
    return None


def read_system(db, base, session):
    loc = db.execute(
        """SELECT data,seq FROM entities WHERE edition=? AND scope=? AND section='navigation'
                        AND owner=? AND object='location'""",
        (*base, session),
    ).fetchone()
    location = json.loads(loc["data"]) if loc else {}
    address = uid(location.get("SystemAddress"))
    system = text(location.get("StarSystem"))
    summary = dict(
        system=system,
        system_address=address,
        scanned=None,
        total=None,
        progress=None,
        state="unobserved",
        bio_bodies=0,
        signals=None,
        source_time=None,
        source="Journal",
        reference="EDEXO 571ee1a · CC BY-NC-SA 3.0",
        limitations=["partial_species_rules", "estimated_base_only", "partial_species_photos"],
    )
    if not address:
        return summary, [], {}, None
    visit = db.execute(
        """SELECT ordering FROM game_history WHERE edition=? AND scope=? AND section='visits'
        AND object=? AND action IN ('FSDJump','CarrierJump','Location') ORDER BY ordering DESC LIMIT 1""",
        (*base, address),
    ).fetchone()
    start = visit[0] if visit else ""
    # Per-action projections already resolve late imports and repeated scans in Journal order.
    facts = defaultdict(dict)
    sources = {"system": loc["seq"]}
    scans = set()
    found, discovery = {}, {}
    latest = ""
    uncertain_signals = False
    for row in db.execute(
        """SELECT o.raw,o.source_time,o.seq,j.ordering FROM entities e
            JOIN observations o ON e.seq=o.seq JOIN journal_order j ON j.seq=o.seq
            WHERE e.edition=? AND e.scope=? AND e.section='surveys' AND e.owner=?""",
        (*base, address),
    ):
        data = json.loads(row["raw"])
        if "SystemAddress" in data and uid(data["SystemAddress"]) != address:
            continue
        action = data["event"]
        current = row["ordering"] >= start
        bid = body_id(data.get("BodyID"))
        if action in ("FSSBodySignals", "SAASignalsFound"):
            events = data.get("Signals")
            if not isinstance(events, list) or any(
                not isinstance(item, dict)
                or (
                    item.get("Type") == "$SAA_SignalType_Biological;"
                    and (count(item.get("Count")) is None or bid is None)
                )
                for item in events
            ):
                uncertain_signals = True
        if action in ("FSSDiscoveryScan", "FSSAllBodiesFound"):
            if not current:
                continue
            if action == "FSSDiscoveryScan":
                discovery = data
            else:
                found = data
        elif bid is not None:
            if action == "Scan" and current and (data.get("StarType") or data.get("PlanetClass")):
                scans.add(bid)
            facts[bid][action] = data
            if not current:
                facts[bid].setdefault("past", []).append(action)
            facts[bid].setdefault("times", {})[action] = row["source_time"]
            if row["ordering"] > facts[bid].get("ordering", ""):
                sources[bid] = row["seq"]
                facts[bid].update(ordering=row["ordering"], time=row["source_time"], previous=not current)
        else:
            continue
        if row["ordering"] > latest:
            latest = row["ordering"]
            summary["source_time"] = row["source_time"]
            sources["system"] = row["seq"]

    for row in db.execute(
        """SELECT details,action,ordering,o.source_time FROM game_history h
           JOIN observations o ON o.seq=h.seq WHERE h.edition=? AND h.scope=?
           AND h.section='visits' AND h.object=? AND h.action IN ('Touchdown','Disembark')
           ORDER BY ordering""", (*base, address)
    ):
        data = json.loads(row["details"])
        bid = body_id(data.get("BodyID"))
        if bid not in facts or ("SystemAddress" in data and uid(data["SystemAddress"]) != address):
            continue
        if ((row["action"] == "Touchdown" and data.get("PlayerControlled") is True)
                or (row["action"] == "Disembark" and data.get("OnPlanet") is True
                    and not data.get("OnStation"))):
            facts[bid]["times"][row["action"]] = row["source_time"]
    active = surface.cycles(db, base, session, address, start, facts, sources)
    total = count(found.get("Count", found.get("BodyCount", discovery.get("BodyCount"))))
    progress = number(discovery.get("Progress"))
    if progress is not None and progress > 1:
        progress = None
    complete = bool(found) or progress == 1 or (total is not None and len(scans) == total)
    state = "complete" if complete else "partial" if discovery or scans else "unobserved"
    summary["fss_observed"] = bool(discovery or found)
    if total is not None and len(scans) > total:
        state = "inconsistent"
    summary.update(
        total=total, scanned=len(scans) if state != "unobserved" else None, progress=progress, state=state
    )
    bodies = []
    for bid, facts_for_body in facts.items():
        body = describe(bid, facts_for_body, address)
        if body:
            for cycle in body["cycles"]:
                if cycle["current"]:
                    summary["surface_body"] = bid
                    summary["surface_revision"] = cycle["revision"]
            bodies.append(body)
    recommend(bodies)
    all_bodies = bodies
    bodies = [b for b in bodies if b["signals"] or b["genera"] or b["observations"]]
    summary["bio_bodies"] = len(bodies)
    if not uncertain_signals and bodies and all(b["signals"] is not None for b in bodies):
        summary["signals"] = sum(b["signals"] for b in bodies)
    elif uncertain_signals:
        summary["limitations"].append("incomplete_signal_record")
        summary["state"] = "partial"
    elif not bodies and state == "complete":
        summary.update(signals=0, state="empty")
    return summary, all_bodies, sources, active


def describe(bid, facts, address):
    scan = facts.get("Scan", {})
    dss = facts.get("SAASignalsFound", {})
    fss = facts.get("FSSBodySignals", {})
    complete = facts.get("SAAScanComplete", {})
    past = facts.get("past", [])
    if "SAASignalsFound" in past and fss and "FSSBodySignals" not in past:
        dss = {}
    if "SAAScanComplete" in past and not dss:
        complete = {}
    signals = biological(dss)
    if signals is None:
        signals = biological(fss)
    genera = {}
    raw = dss.get("Genuses")
    for g in raw if isinstance(raw, list) else ():
        if isinstance(g, dict) and (token := text(g.get("Genus"))):
            known = catalogue()["genera"].get(token, {})
            genera[token] = dict(
                token=token,
                has_article=bool(article(token)),
                name=known.get("name"),
                localized=text(g.get("Genus_Localised")) or genera.get(token, {}).get("localized"),
            )
    observations = list(facts.get("taxa", {}).values())
    for data in (dss, fss):
        events = data.get("Signals")
        if isinstance(events, list):
            scan["GeologicalSignals"] = next(
                (
                    count(e.get("Count"))
                    for e in events
                    if isinstance(e, dict) and e.get("Type") == "$SAA_SignalType_Geological;"
                ),
                None,
            )
            break
    if not (signals is not None or genera or observations or fss or dss or complete or scan.get("Landable") is True):
        return
    body = local_body(scan, facts["time"])
    if body and body.kind == "star":
        return
    return dict(
        system_address=address,
        body_id=bid,
        source_time=facts["time"],
        previous_visit=facts["previous"]
        or ("FSSBodySignals" in past and not dss)
        or (bool(dss) and "SAASignalsFound" in past)
        or "Scan" in past,
        observation_times=facts["times"],
        name=next(
            (text(d.get("BodyName")) for d in (scan, dss, fss, complete) if text(d.get("BodyName"))), None
        ),
        kind=body.kind if body else None,
        subtype=body.subtype if body else None,
        arrival_ls=body.arrival_ls if body else None,
        landable=body.landable if body else None,
        gravity_g=body.gravity_g if body else None,
        temperature_k=body.temperature_k if body else None,
        atmosphere=text(scan.get("Atmosphere")) if scan.get("Atmosphere") != "" else "Без атмосферы",
        discovered=truth(scan.get("WasDiscovered")),
        mapped=truth(scan.get("WasMapped")),
        footfalled=truth(scan.get("WasFootfalled")),
        signals=signals,
        dss=bool(dss or complete),
        probes=count(complete.get("ProbesUsed")),
        efficiency_target=count(complete.get("EfficiencyTarget")),
        genera=list(genera.values()),
        observations=observations,
        radius_m=number(scan.get("Radius")),
        cycles=list(facts.get("cycles", {}).values()),
        photo=None,
        estimate=estimate(body, scan, signals, genera, observations),
        parent_id=body.parent_id if body and body.kind == "moon" else None,
    )


def recommend(bodies):
    groups = defaultdict(list)
    for b in bodies:
        if b["parent_id"] is not None and b["landable"] is True:
            groups[b["parent_id"]].append(b["body_id"])
    for b in bodies:
        related = groups.get(b["parent_id"], []) if b["landable"] else []
        b["siblings"] = sorted(set(related) - {b["body_id"]})
        distant = (b["arrival_ls"] or 0) >= 10000
        high = (b["estimate"] or {}).get("min_cr", 0) >= 10000000
        if b["landable"] is not True:
            rank, note = 4, "Посадка невозможна" if b["landable"] is False else "Уточните возможность посадки"
        elif high:
            rank, note = 0, "Высокая базовая оценка · от 10 млн CR по модели"
        elif b["siblings"]:
            rank, note = 1, f"У одной планеты · {len(related)} · можно совместить"
        elif distant:
            rank, note = 3, "Дальний перелёт · можно пропустить"
        else:
            rank, note = 2, "Сравните виды после DSS" if not b["dss"] else "Сравните базовую ценность видов"
        b.update(
            rank=rank,
            reason=note,
            travel="unknown" if b["arrival_ls"] is None else "far" if distant else "near",
        )
    bodies.sort(
        key=lambda b: (
            b["rank"],
            b["arrival_ls"] is None,
            b["arrival_ls"],
            -(b["signals"] or 0),
            b["body_id"],
        )
    )


def cockpit(summary, bodies):
    # Keep the normal cockpit compact. Full candidate lists remain pageable over GamePage.
    visible = []
    size = 0
    for row in sorted(bodies, key=lambda b: b["body_id"] != summary.get("surface_body")):
        size += len(json.dumps(row, ensure_ascii=False).encode())
        if size > 60000:
            break
        visible.append(row)
    return dict(summary, bodies=visible, truncated=len(visible) < len(bodies))


def episode(science, change):
    from .live_cards import Card, Instrument, fact, number

    bodies = science["bodies"]
    action = change["action"]
    address = science["system_address"]
    current = [b for b in bodies if not b["previous_visit"]]
    names = []
    readings = [fact("Система", science["system"])]
    if action in ("Touchdown", "ApproachBody"):
        if action == "Touchdown" and change["details"].get("PlayerControlled") is not True:
            return
        if uid(change["details"].get("SystemAddress")) not in (None, address):
            return
        bid = body_id(change["details"].get("BodyID"))
        b = next((b for b in bodies if b["body_id"] == bid), None)
        if not b:
            return
        key = action + "/" + bid
        heading = b["name"] or "Цель исследования"
        message = "Касание поверхности" if action == "Touchdown" else "Подлёт к цели"
        value = number(b["signals"])
    elif action in ("FSDJump", "CarrierJump"):
        from datetime import datetime

        if not bodies or bodies[0]["landable"] is not True:
            return
        try:
            age = datetime.fromisoformat(change["provenance"]["source_time"]) - datetime.fromisoformat(
                bodies[0]["source_time"]
            )
            if not 0 <= age.total_seconds() <= 7 * 86400:
                return
        except (TypeError, ValueError):
            return
        key, heading = "arrival", "Ранее отмечены биосигналы"
        value, message = str(len(bodies)), bodies[0]["name"] or "Проверьте в FSS"
    elif action in ("SAASignalsFound", "SAAScanComplete"):
        bid = body_id(change["details"].get("BodyID"))
        b = next((b for b in current if b["body_id"] == bid), None)
        if b is None:
            return
        names = [g["localized"] or g["name"] or "Род неизвестен" for g in b["genera"]]
        key = "dss/" + bid + "/" + ",".join(sorted(g["token"] for g in b["genera"]))
        heading = "DSS · " + (b["name"] or bid)
        value = str(len(names)) if names else number(b["signals"])
        if names and b["signals"] is not None:
            readings = [fact("Биосигналы", number(b["signals"]))]
        message = " · ".join(names[:3]) if names else "Карта готова · роды неизвестны"
    elif action == "FSSBodySignals":
        if not current or not biological(change["details"]):
            return
        key = "bio/" + str(sorted((b["body_id"], b["signals"]) for b in current))
        heading, value = "FSS · биосигналы", number(science["signals"])
        lead = current[0]
        message = (lead["name"] or "Тело " + lead["body_id"]) + " · " + number(lead["arrival_ls"], " св. с.")
    elif (
        action == "Scan"
        and current
        and current[0]["landable"] is True
        and current[0]["body_id"] == body_id(change["details"].get("BodyID"))
    ):
        lead = current[0]
        key = f"lead/{lead['body_id']}/{lead['rank']}"
        heading = "Биоцель · " + (lead["name"] or lead["body_id"])
        value, message = number(lead["signals"]), lead["reason"]
    else:
        if not science.get("fss_observed") or science["state"] == "unobserved":
            return
        seen, total = science["scanned"], science["total"]
        done = science["state"] in ("empty", "complete")
        key = "fss/" + str(4 if done else min(3, 4 * (seen or 0) // (total or 1)))
        heading, value = "FSS · исследование", number(seen) + " / " + number(total)
        message = (
            "Биосигналов не найдено"
            if science["state"] == "empty"
            else (f"Биоцелей · {len(bodies)}" if bodies else "Сканирование не завершено")
        )
    priority = 1 if key == "arrival" or key.startswith("lead/") or action == "ApproachBody" else 2
    instrument = Instrument(
        "discovery",
        "planet",
        "ТЕЛА"
        if key.startswith("fss/")
        else "РОДЫ"
        if key.startswith("dss/") and names
        else "БИОЦЕЛИ"
        if key == "arrival"
        else "СИГНАЛЫ",
        value,
        state=message,
        readings=readings,
    )
    card = Card("exploration", heading, message, priority=priority, instrument=instrument).wire(change)
    if key.startswith("dss/"):
        card["dss_body"] = bid
        card["await_genera"] = not names
    card.update(semantic_key=f"science/{address}/{key}", science=address)
    if action in ("Touchdown", "ApproachBody"):
        card["selected_body"] = bid
    return card
