"""X3. Derive a journal from one committed edition and local Notebook intervals."""

from bisect import bisect_right
from collections import defaultdict
from datetime import UTC, datetime
import json

from .atlas import body_id
from .domains import credits, organic_receipt
from .edexo import identify
from .stations import text, uid
from .surface import moment

# Use query_history_action. Never read unscoped raw events or use the sale station as the origin.
ACTIONS = {
    "sessions": ("NewCommander", "LoadGame", "Shutdown", "ClearSavedGame", "DamagedRecord"),
    "visits": ("Location", "CarrierJump", "FSDJump", "Docked", "Touchdown", "Liftoff", "Disembark", "LeaveBody"),
    "exploration": ("FSSDiscoveryScan", "FSSAllBodiesFound", "FSSBodySignals", "SAASignalsFound",
                    "SAAScanComplete", "Scan", "ScanOrganic", "SellOrganicData"),
    "combat": ("Died",),
}
EVENT_NAMES = tuple(action for actions in ACTIONS.values() for action in actions)
PLACEHOLDERS = ",".join("?" for _ in EVENT_NAMES)


def events(db, base):
    seen = set()
    for r in db.execute(f"""SELECT h.action,h.section,h.seq,h.details,o.source_time
        FROM game_history h INDEXED BY query_history_action JOIN observations o ON o.seq=h.seq
        WHERE h.edition=? AND h.scope=? AND h.action IN ({PLACEHOLDERS})
          AND (h.action!='Scan' OR json_type(h.details,'$.Landable')='true')
        ORDER BY h.ordering""", (*base, *EVENT_NAMES)):
        if r["action"] not in ACTIONS.get(r["section"], ()):
            continue
        action = r["action"]
        stamp = moment(r["source_time"])
        if stamp and action in ("ScanOrganic", "SellOrganicData", "Died", "FSDJump", "CarrierJump"):
            key = stamp, action, r["details"]
            if key in seen:
                continue
            seen.add(key)
        yield r, stamp, json.loads(r["details"])


def species(data):
    obs = {k.lower(): text(data.get(k)) for k in ("Species", "Genus", "Variant")}
    obs["species_name"] = text(data.get("Species_Localised"))
    ref = identify(obs) or {}
    return dict(**obs, name=ref.get("name") or obs["species_name"], base_cr=ref.get("base_cr"))


def taxon(item):
    return tuple((item[k] or "").casefold() for k in ("genus", "species"))


def sale_lines(data, event, pending, known):
    """Match only when the scan candidates and receipt make the assignment unique."""
    raw = data.get("BioData")
    lines = []
    grouped = defaultdict(list)
    for i, raw_line in enumerate(raw if isinstance(raw, list) else []):
        d = raw_line if isinstance(raw_line, dict) else {}
        item = species(d)
        value, bonus = credits(d.get("Value")), credits(d.get("Bonus"))
        total = credits(value + bonus) if value is not None and bonus is not None else None
        line = dict(event, **item, index=i, value_cr=value, bonus_cr=bonus, paid_cr=total,
                    attribution="unknown_origin", finding_id=None, attributed_trip=None)
        lines.append(line)
        grouped[taxon(item)].append(line)
    for key, group in grouped.items():
        matches = pending.get(key, [])
        if not matches or not all(key):
            continue
        for line in group:
            variant = line["variant"]
            options = [m for m in matches if not variant or not m["variant"]
                       or variant.casefold() == m["variant"].casefold()]
            competing = [s for s in group if not variant or not s["variant"]
                         or variant.casefold() == s["variant"].casefold()]
            if (known and len(options) == len(competing) == 1 and options[0]["state"] == "aboard"
                    and options[0]["time"] and options[0]["time"] < line["time"]
                    and (options[0]["variant"] or len(group) == 1)):
                found = options[0]
                found.update(state="sold", sale_id=event["seq"], sale_index=line["index"])
                line.update(attribution="unique_match", finding_id=found["seq"],
                            attributed_trip=found["trip_id"])
                matches.remove(found)
            elif options:
                line["attribution"] = "ambiguous" if known else "incomplete_archive"
                for found in options:
                    found["state"] = "uncertain_sale"
    return lines


def play_times(db, base):
    # A missing Shutdown, a damaged session or an absent LoadGame cannot determine CR/h.
    spans = []
    for r in db.execute("""SELECT s.closed,a.source_time AS first,b.source_time AS last,
          (SELECT min(o.source_time) FROM game_history h JOIN observations o ON h.seq=o.seq
           WHERE h.edition=s.edition AND h.scope=s.scope AND h.session=s.id
             AND h.section='sessions' AND h.action='LoadGame') AS login
        FROM sessions s JOIN observations a ON a.seq=s.first_seq JOIN observations b ON b.seq=s.last_seq
        WHERE s.edition=? AND s.scope=?""", base):
        start, end = moment(r["login"]), moment(r["last"])
        spans.append((start or moment(r["first"]), end, bool(start and r["closed"] == 1)))
    return spans


def elapsed(spans, start, end):
    segments = []
    for a, b, closed in spans:
        if not a or not b or b < a:
            return None
        if a >= end or (closed and b <= start):
            continue
        if not closed:
            return None
        segments.append((max(start, a), min(end, b)))
    segments.sort()
    if any(right > left for (_, right), (left, _) in zip(segments, segments[1:])):
        return None
    return int(sum((b - a).total_seconds() for a, b in segments)) or None


def intervals(db, scope):
    return tuple(tuple(r) for r in db.execute(
        "SELECT id,name,started,ended,goal FROM knowledge_expeditions WHERE scope=? ORDER BY started,id",
        (scope,)))


def timed(trip, spans, start, end):
    seconds = elapsed(spans, start, end)
    income = trip["attributed_cr"]
    return dict(trip, duration_s=max(0, int((end-start).total_seconds())), play_s=seconds,
                reason=trip["reason"] or ("unknown_play_time" if not seconds else None),
                cr_per_hour=round(income * 3600 / seconds) if seconds and income is not None else None)


def with_clock(book):
    # Never mutate a projection held by another reader or a frozen MCP page.
    if not book["summary"]["active"]:
        return book
    active = book["trips"][-1]
    current = timed(active, book["spans"], moment(active["started"]), datetime.now(UTC))
    return dict(book, trips=[*book["trips"][:-1], current])


def read(db, control, scope, bounds=None):
    base = control["active"], scope
    trips = [dict(id=str(key), name=name, started=start, ended=end, goal_cr=goal)
             for key, name, start, end, goal in (intervals(db, scope) if bounds is None else bounds)]
    starts = [moment(t["started"]) for t in trips]
    ends = [moment(t["ended"]) for t in trips]
    active = trips[-1]["id"] if trips and not trips[-1]["ended"] else None
    stops, sales = [], []
    findings, names = {}, {}
    pending = defaultdict(list)
    known = False
    issues = set()
    current = last_sample = None
    location = system = None
    missing_sales = set()
    for r, stamp, data in events(db, base):
        action = r["action"]
        if not stamp:
            issues.add("missing_time")
        index = bisect_right(starts, stamp) - 1 if stamp else -1
        trip = trips[index]["id"] if index >= 0 and (not ends[index] or stamp < ends[index]) else None
        seq = str(r["seq"])
        when = stamp.isoformat() if stamp else None
        if action == "NewCommander":
            known = True
        if action == "DamagedRecord" or stamp is None:
            known = False
            issues.add("incomplete_journal")
        if action in ("LoadGame", "Shutdown") and last_sample:
            # The journal has not confirmed whether the sampler survived a new game session.
            last_sample["finding"]["previous_session"] = True
        if action in ("DamagedRecord", "LeaveBody", "Died", "ClearSavedGame"):
            last_sample = None
        if action == "LoadGame":
            location = system = current = None
        if action in ("NewCommander", "Shutdown", "LoadGame", "ClearSavedGame", "DamagedRecord"):
            continue
        if action in ("FSDJump", "Location", "CarrierJump", "Docked"):
            address = uid(data.get("SystemAddress"))
            if address != location or action in ("FSDJump", "CarrierJump"):
                current = None
                if last_sample and (action != "Location" or address != last_sample["finding"]["address"]):
                    last_sample = None
            location, system = address, text(data.get("StarSystem"))
            if location and system:
                names[location] = system
        addr = uid(data.get("SystemAddress")) or location
        if current is None or current["trip_id"] != trip or addr != current["address"]:
            current = dict(id=seq, trip_id=trip, address=addr, system=names.get(addr), time=when,
                           bodies={}, events=[])
            stops.append(current)
        event = dict(seq=seq, trip_id=trip, stop_id=current["id"], action=action, time=when)
        if action == "SellOrganicData":
            event["station"] = text(data.get("StationName"))
            event["market_id"] = uid(data.get("MarketID"))
        if action in ("FSSDiscoveryScan", "FSSAllBodiesFound"):
            event["survey_complete"] = action == "FSSAllBodiesFound" or data.get("Progress") == 1
        if action in ("FSSBodySignals", "SAASignalsFound"):
            from .science import biological
            event["bio"] = biological(data)
        if action == "Touchdown":
            event["controlled"] = data.get("PlayerControlled") is True
        if action == "Disembark":
            event["surface"] = data.get("OnPlanet") is True and not data.get("OnStation")
            event["srv"] = data.get("SRV") is True
        bid = body_id(data.get("Body") if action == "ScanOrganic" else data.get("BodyID"))
        if action in ("Docked", "Location", "CarrierJump", "FSDJump"):
            # A station or arrival star is not a surveyed planet.
            bid = None
        if bid is not None:
            if last_sample and action == "Touchdown" and (addr, bid) != last_sample["key"][:2]:
                last_sample = None
            event["body_id"] = bid
            body = current["bodies"].setdefault(bid, dict(body_id=bid, name=None, organisms={}))
            body["name"] = text(data.get("BodyName")) or body["name"]
            if action == "Touchdown" and not body["name"]:
                body["name"] = text(data.get("Body"))
            event["body"] = body["name"]
        if action == "Died":
            # Journal v38 §5.3 does not certify destruction of unsold biology.
            for group in pending.values():
                for found in group:
                    if found["state"] == "aboard":
                        found["state"] = "uncertain_loss"
        elif action == "SellOrganicData":
            receipt = organic_receipt(data)
            event["paid_cr"] = sum(receipt) if receipt else None
            if receipt is None:
                missing_sales.add(trip)
                issues.add("incomplete_sale")
            lines = sale_lines(data, event, pending, known and bool(stamp))
            if not lines or any(not all(taxon(line)) for line in lines):
                for group in pending.values():
                    for found in group:
                        if found["state"] == "aboard":
                            found["state"] = "uncertain_sale"
            sales.extend(lines)
        elif action == "ScanOrganic":
            stage = data.get("ScanType")
            item = species(data)
            key = uid(data.get("SystemAddress")), bid, *taxon(item)
            if not all(key) or stage not in ("Log", "Sample", "Analyse"):
                issues.add("incomplete_scan")
                continue
            if key in findings:
                continue
            if stage == "Log":
                progress = 1
            elif stage == "Analyse":
                progress = 3
            else:
                progress = None
                if (last_sample and last_sample["key"] == key and last_sample["progress"]
                        and not last_sample["finding"].get("previous_session")):
                    progress = min(3, last_sample["progress"] + 1)
            event.update(stage=stage, name=item["name"], progress=progress)
            found = dict(**item, address=addr, system=names.get(addr), body_id=bid, body=body["name"],
                         seq=seq, time=when, trip_id=trip, stop_id=current["id"],
                         progress=progress, stage=stage, state="sampling")
            body["organisms"][key] = found
            if stage == "Analyse":
                found["state"] = "aboard"
                findings[key] = found
                pending[taxon(found)].append(found)
                last_sample = None
            else:
                last_sample = dict(key=key, progress=progress, finding=found)
        elif action == "SAASignalsFound":
            genera = data.get("Genuses")
            if isinstance(genera, list):
                event["genera"] = [s for v in genera[:4] if isinstance(v, dict)
                                   and (s := text(v.get("Genus_Localised")))]
        elif action == "FSSBodySignals":
            signals = data.get("Signals")
            if isinstance(signals, list):
                event["bio"] = next((v.get("Count") for v in signals if isinstance(v, dict)
                    and v.get("Type") == "$SAA_SignalType_Biological;"
                    and type(v.get("Count")) is int and v["Count"] >= 0), None)
        current["events"].append(event)
    if "incomplete_journal" in issues:
        for found in findings.values():
            if found["state"] == "aboard":
                found["state"] = "uncertain_gap"
    if not known:
        issues.add("unknown_initial_inventory")
    cargo = [f for f in findings.values() if f["state"] == "aboard"]
    uncertain = [f for f in findings.values() if f["state"].startswith("uncertain")]
    priced = [f["base_cr"] for f in cargo if f["base_cr"] is not None]
    base_cr = sum(priced) if priced or (known and not cargo and not uncertain) else None
    summary = dict(active=active, baseline_known=known, limitations=sorted(issues),
                   aboard=len(cargo), uncertain=len(uncertain), priced=len(priced), base_cr=base_cr,
                   possible_bonus_cr=4 * base_cr if base_cr is not None else None,
                   maximum_cr=5 * base_cr if base_cr is not None else None,
                   last_system=system, address=location, resume=last_sample and last_sample["finding"])
    spans = play_times(db, base)
    for t, start, end in zip(trips, starts, ends):
        period = [s for s in sales if s["trip_id"] == t["id"]]
        attributable = [s for s in period if s["attributed_trip"] == t["id"]]
        complete = t["id"] not in missing_sales and "missing_time" not in issues
        value = sum(s["value_cr"] for s in period) if complete else None
        bonus = sum(s["bonus_cr"] for s in period) if complete else None
        paid = value + bonus if complete else None
        income = paid if complete and len(attributable) == len(period) and "incomplete_journal" not in issues else None
        t.update(value_cr=value, bonus_cr=bonus, paid_cr=paid, attributed_cr=income,
                 reason="incomplete_sale" if not complete else "unattributed_sales" if income is None else None)
        if end:
            t.update(timed(t, spans, start, end))
    for stop in stops:
        stop["bodies"] = list(stop["bodies"].values())
        for body in stop["bodies"]:
            body["organisms"] = list(body["organisms"].values())
    return dict(summary=summary, trips=trips, stops=stops, findings=list(findings.values()), sales=sales,
                spans=spans if active else [])


def stop_label(stop):
    return {k: v for k, v in stop.items() if k not in ("events", "bodies")} | dict(
        bodies_count=len(stop["bodies"]), events_count=len(stop["events"]),
        completed=sum(o["stage"] == "Analyse" for b in stop["bodies"] for o in b["organisms"]),
    )


def records(book):
    """Flat, fragmentable GamePage rows. IDs are local to the selected scope."""
    yield "expedition_summary", "summary", book["summary"]
    for trip in reversed(book["trips"]):
        yield "expedition_interval", trip["id"], trip
    for item in reversed(book["findings"]):
        yield "expedition_finding", item["seq"], item
    for item in reversed(book["sales"]):
        yield "expedition_sale", item["seq"] + "/" + str(item["index"]), item
    for stop in reversed(book["stops"]):
        yield "expedition_stop", stop["id"], stop_label(stop)
        for event in stop["events"]:
            yield "expedition_event", event["seq"], event


def panel(book, cmd):
    selected = cmd.entry or book["summary"]["active"]
    trip = next((t for t in book["trips"] if t["id"] == selected), None)
    if selected and not trip:
        raise ValueError("not_found")
    stops = [s for s in book["stops"] if not selected or s["trip_id"] == selected]
    index = next((i for i, s in enumerate(stops) if s["id"] == cmd.stop_id), len(stops) - 1)
    stop = stops[index] if stops else None
    start = max(0, min(index - 1, len(stops) - 4))
    bodies = []
    for b in stop["bodies"] if stop else []:
        for item in b["organisms"] or [None]:
            bodies.append(dict(body_id=b["body_id"], body=b["name"], sample=item))
    events = stop["events"] if stop else []
    # The compact stop dossier and full list both retain the newest observations.
    bodies.sort(key=lambda b: int((b["sample"] or {}).get("seq", 0)), reverse=True)
    tab = cmd.journal_tab
    if tab == "archive":
        items = [t for t in reversed(book["trips"]) if t["ended"]]
    elif tab == "samples":
        items = [s for s in reversed(book["findings"]) if s["state"] != "sold"]
    elif tab == "sales":
        items = [s for s in reversed(book["sales"]) if not selected or s["trip_id"] == selected]
    else:
        items = events if tab == "events" else bodies
    offset = cmd.offset
    return dict(summary=book["summary"], trip=trip, stop=stop_label(stop) if stop else None,
                stops=[stop_label(s) for s in stops[start:start+4]],
                previous=stops[start-1]["id"] if start else None,
                following=stops[start+4]["id"] if start+4 < len(stops) else None,
                systems=len({s["address"] for s in stops if s["address"]}),
                body_count=len({(s["address"], b["body_id"]) for s in stops for b in s["bodies"]}),
                bodies=bodies[:8], events=events[-8:], tab=tab, offset=offset, count=len(items),
                items=items[offset:offset+8])
