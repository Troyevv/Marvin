"""Private science views. All inputs belong to one committed GameData read."""

import json
import time
from collections import defaultdict

from .flight_state import digest
from .game import wire
from .surface import measure, reading


def forecast(rows, total):
    known = [r for r in rows if r["lower"] is not None]
    unknown = sum(r["unknown"] for r in rows)
    partial = any(r.get("partial") for r in rows) or total is None
    lo = sum(r["lower"] for r in known) if known or total == 0 else None
    hi = sum(r["upper"] for r in known) if known or total == 0 else None
    return dict(lower=lo, upper=hi, unknown=unknown, base_lo_cr=lo, base_hi_cr=hi,
                covered_groups=sum(r.get("covered_groups", 1) for r in known),
                total_groups=total, unknown_groups=unknown, partial=partial or bool(unknown),
                conditional_multiplier=5)


def groups(body):
    """Confirmed genera occupy slots before any mutually exclusive predictions."""
    candidates = defaultdict(list)
    for candidate in (body.get("estimate") or {}).get("candidates", ()):
        candidates[candidate["genus"]].append(candidate)
    genera = {g["token"]: g["localized"] or g["name"] for g in body["genera"]}
    cycles = {c["genus"]: c for c in sorted(body["cycles"], key=lambda c: c["current"])}
    result = []
    for token in dict.fromkeys([*genera, *cycles, *candidates]):
        cycle = cycles.get(token)
        choices = [cycle] if cycle else candidates[token]
        if not choices:
            choices = [dict(genus=token, name=genera.get(token), base_cr=None)]
        result.append(dict(group_id=token, observed=bool(cycle or token in genera), choices=choices))
    # A Journal count without genus or environmental matches is still evidence.
    # Group anonymous slots so a malformed inventory cannot create 100k delegates.
    unassigned = (body.get("signals") or 0) - len(result)
    if unassigned > 0:
        result.append(dict(group_id="unassigned", observed=False, slots=unassigned,
                           choices=[dict(genus="", name=None, base_cr=None)]))
    return result


def planet(b, system, covered):
    options = groups(b)
    done = sum(c["state"] == "complete" for c in b["cycles"])
    count = b["signals"]
    definite, possible = [], []
    for group in options:
        choices = group["choices"]
        if choices[0].get("state") == "complete":
            continue
        prices = [v["base_cr"] for v in choices if v.get("base_cr") is not None]
        item = dict(lower=min(prices) if prices else None, upper=max(prices) if prices else None,
                    unknown=int(len(prices) != len(choices)))
        (definite if group["observed"] else possible).append(item)
    slots = None if count is None else count - done
    conflict = slots is not None and slots < len(definite)
    rows = list(definite)
    if slots is not None and not conflict:
        free = slots - len(rows)
        lows = sorted(p["lower"] for p in possible if p["lower"] is not None)[:free]
        highs = sorted((p["upper"] for p in possible if p["upper"] is not None), reverse=True)[:free]
        rows.extend(dict(lower=l, upper=h, unknown=0) for l, h in zip(lows, highs))
    cost = forecast(rows, slots)
    if conflict:
        cost = forecast([], None)
        cost.update(partial=True, inconsistent=True)
    elif slots is not None:
        cost["unknown"] = cost["unknown_groups"] = slots - cost["covered_groups"]
        cost["partial"] = bool(cost["unknown"])
    times = b["observation_times"]
    absent = "absent" if covered else "unknown"
    name = (b["name"] or "").removeprefix((system or "") + " ") or "Название неизвестно"
    return dict(id=b["body_id"], name=name, art=str((int(b["body_id"])-1) % 6 + 1),
                reason=b["reason"], full_name=b["name"], kind=b["subtype"], gas=b["atmosphere"], gravity=b["gravity_g"], temp=b["temperature_k"],
                distance=b["arrival_ls"], mapped=b["dss"], bio=count, analysed=done,
                landed="seen" if "Touchdown" in times else absent,
                foot="seen" if "Disembark" in times else absent, first_footfall=b["footfalled"],
                footfall={True: "Уже был", False: "Не отмечен", None: "Неизвестен"}[b["footfalled"]],
                fss=bool({"Scan","FSSBodySignals"} & times.keys()), previous=b["previous_visit"],
                source_time=b["source_time"], evidence=times, landable=b["landable"],
                skipped=b["skipped"], skipped_genera=b["skipped_genera"], forecast=cost,
                signal_evidence=bool(b["cycles"] or b["genera"] or count))


def plan(summary, bodies, covered=False):
    planets = [planet(b, summary["system"], covered) for b in bodies]
    count = sum(p["bio"] or 0 for p in planets)
    done = sum(p["analysed"] for p in planets)
    inconsistent = any(p["forecast"].get("inconsistent") for p in planets)
    partial = (summary["state"] not in ("complete", "empty") or inconsistent
               or any(p["bio"] is None for p in planets))
    remaining = forecast([p["forecast"] for p in planets], None if partial else count-done)
    return dict(title=summary["system"], address=summary["system_address"], surveyed=sum(p["mapped"] for p in planets),
                body_count=summary["scanned"], total=summary["total"], done=done,
                signals_total=count if not partial else None, observed_signals=count,
                progress=done/count if count and not partial else None, forecast=remaining,
                payout_bodies=sum(p["analysed"] > 0 for p in planets), coverage=summary["state"],
                inconsistent=inconsistent), planets


def live(game, db, control, session, context, now, status_seq=None, continuous_seq=None):
    summary, bodies, _, active = game.system_facts(db, control, session["scope"], session["id"])
    if not active:
        return None
    body = next((b for b in bodies if b["body_id"] == active[0]), None)
    if not body:
        return None
    limit = status_seq or control["revision"]
    measurement = measure(db, body, active[1], limit, now, continuous_seq=continuous_seq)
    return instrument(body, active[1], limit, context, measurement)


def instrument(body, samples, revision, context, measurement):
    address = body["system_address"]
    scope = digest([context, address, body["body_id"]])
    packet = reading(body, samples, scope, measurement)
    packet.update(context=context, address=address, revision=str(revision))
    return packet


def accounts(book):
    trip = book["summary"]["active"]
    sales = [s for s in book["sales"] if not trip or s["trip_id"] == trip]
    stops = [s for s in book["stops"] if not trip or s["trip_id"] == trip]
    findings = [f for f in book["findings"] if not trip or f["trip_id"] == trip]
    aboard = [f for f in findings if f["state"] == "aboard"]
    uncertain = sum(f["state"].startswith("uncertain") for f in findings)
    samples = {}
    surveyed, mapped, counts, systems = set(), set(), {}, set()
    analysed = defaultdict(int)
    for found in findings:
        analysed[found["address"], found["body_id"]] += 1
    events = []
    sale_ids = {s["seq"] for s in sales}
    missing_receipts = 0
    for stop in stops:
        for b in stop["bodies"]:
            for f in b["organisms"]:
                key = (f["address"], f["body_id"], f["genus"], f["species"])
                samples[key] = f
        for e in stop["events"]:
            action = e["action"]
            address = stop["address"]
            if e.get("survey_complete"):
                surveyed.add(address)
            if action in ("Scan", "FSSDiscoveryScan", "FSSAllBodiesFound", "ScanOrganic",
                          "SAAScanComplete", "FSSBodySignals", "SAASignalsFound"):
                systems.add(address)
                if e.get("body_id"):
                    target = address, e["body_id"]
                    counts.setdefault(target, None)
                    if action in ("SAAScanComplete", "SAASignalsFound"):
                        mapped.add(target)
                    if e.get("bio") is not None:
                        counts[target] = e["bio"]
            if action not in LABELS:
                continue
            if action == "SellOrganicData" and e["seq"] not in sale_ids:
                # The event exists but there are no lines from which to
                # reconstruct its payout. Keep the gap without inventing a row.
                missing_receipts += 1
            label = e.get("name") or LABELS[action]
            if action == "Touchdown" and not e.get("controlled"):
                label = "Касание без подтверждения управления"
            if action == "Disembark":
                label = ("Высадка из ТРП" if e.get("srv") else "Высадка пешком") if e.get("surface") else "Выход вне подтверждённой поверхности"
            events.append(dict(key=e["seq"], label=label,
                               event=e.get("stage") or e["action"], utc=e["time"] or "—",
                               body=e.get("body") or stop["system"] or "—"))
    partial = [f for f in samples.values() if f["state"] == "sampling"]
    sets = [dict(key=f["seq"], name=f["name"] or "Вид неизвестен", body=f["body"] or f["system"] or "—",
                 count=f["progress"], analysed=f["state"] != "sampling", base=f["base_cr"],
                 uncertain=f["state"].startswith("uncertain"), sold=False, utc=f["time"])
            for f in [*findings, *partial] if f["state"] != "sold"]
    receipts = [dict(key=s["seq"]+"/"+str(s["index"]), sold=True, name=s["name"] or "Вид неизвестен",
                     body="Место не установлено" if not s["finding_id"] else "Продажа подтверждена",
                     station=s.get("station"), market_id=s.get("market_id"), attribution=s["attribution"], bonus=s["bonus_cr"], payout=s["paid_cr"],
                     value=s["value_cr"], utc=s["time"]) for s in sales]
    paid = [s["paid_cr"] for s in sales if s["paid_cr"] is not None]
    prices = [f["base_cr"] for f in aboard if f["base_cr"] is not None]
    missing = missing_receipts + len(sales)-len(paid)
    unknown = len(aboard)-len(prices) + uncertain
    known = book["summary"]["baseline_known"] and not "incomplete_journal" in book["summary"]["limitations"]
    observed = sum(n for n in counts.values() if n is not None)
    conflict = any(counts.get(k) is not None and counts[k] < n for k,n in analysed.items())
    complete = (known and bool(systems) and systems <= surveyed and None not in systems and not conflict
                and all(n is not None for n in counts.values()) and analysed.keys() <= counts.keys())
    summary = dict(trip=trip, done=len(findings), payout_bodies=len(analysed), surveyed=len(mapped),
                   observed_signals=observed, signals_total=observed if complete else None, inconsistent=conflict,
                   progress=len(findings)/observed if observed and complete else None, unfinished_sets=len(partial),
                   coverage="complete" if known else "partial",
                   sold=sum(paid) if paid or not missing and known else None, sold_unknown=missing,
                   earned_cr=sum(paid) if not missing and known else None,
                   bonus=sum(s["bonus_cr"] for s in sales) if not missing and (sales or known) else None,
                   aboard=sum(prices) if prices or not unknown and known else None,
                   aboard_base_cr=sum(prices) if not unknown and known else None,
                   aboard_count=len(aboard), aboard_unknown=unknown, partial_count=len(partial),
                   partial_samples=sum(f["progress"] for f in partial) if all(f["progress"] for f in partial) else None)
    return summary, dict(sets=sorted(sets, key=lambda x:x["utc"] or "", reverse=True),
                         sales=receipts[::-1], journal=events[::-1])


LABELS = {"ScanOrganic":"Проба", "SellOrganicData":"Продажа биоданных", "FSSDiscoveryScan":"Обзор системы",
          "FSSAllBodiesFound":"Завершён обзор", "SAASignalsFound":"Сигналы DSS", "FSSBodySignals":"Сигналы FSS",
          "SAAScanComplete":"Картографирование", "Touchdown":"Касание поверхности",
          "Liftoff":"Взлёт", "Disembark":"Высадка", "Died":"Возможная потеря данных"}


def page(module, db, control, session, context, cmd):
    game = module.game
    if cmd.context != context:
        return {"error": "scope_changed"}
    scope = session["scope"]
    summary, bodies, _ = game.science(db, control, scope, session["id"], terminal=True)
    from .expedition import intervals
    revision = digest([context, session["last_seq"], control["replay_revision"], intervals(db, scope),
                       [(b["body_id"], b["skipped"], b["skipped_genera"]) for b in bodies]])
    if cmd.page_revision and cmd.page_revision != revision:
        return {"error":"stale_page"}
    result = dict(schema_version=1, scope_key=context, revision=revision)
    if cmd.view == "planets":
        evidence = {r[0] for r in db.execute(
            """SELECT DISTINCT action FROM game_history WHERE edition=? AND scope=?
               AND section='sessions' AND action IN ('NewCommander','DamagedRecord')""", (control["active"], scope))}
        complete = evidence == {"NewCommander"}
        result["system"], rows = plan(summary, bodies, complete)
    elif cmd.view == "signals":
        body = next((b for b in bodies if b["body_id"] == cmd.body), None)
        rows = groups(body) if body else []
    else:
        book = game.expedition(db, control, scope)
        cache = getattr(game, "_terminal_ledger", None)
        if not cache or cache[0] is not book["stops"]:
            cache = game._terminal_ledger = book["stops"], accounts(book)
        ledger, lists = cache[1]
        system, _ = plan(summary, bodies)
        result["expedition_summary"] = dict(ledger, remaining_forecast=system["forecast"],
                                            forecast_address=system["address"])
        result["recent"] = lists["journal"][:4]
        rows = lists[cmd.view]
    data, size = [], 0
    for row in rows[cmd.offset:cmd.offset+50]:
        size += len(json.dumps(row,ensure_ascii=False).encode())
        if size > 97000:
            break
        data.append(row)
    end = cmd.offset + len(data)
    if end == cmd.offset and end < len(rows):
        return {"error":"oversize"}
    return wire(dict(result, rows=data, cursor=end if end<len(rows) else None))


def current_reading(module, db, control, status_seq=None):
    from datetime import UTC, datetime
    from .live import current_session

    directory, session = current_session(module, db, control)
    if not session or session["closed"] or control["target"] is not None:
        return None
    scope = session["scope"]
    ctx = module.game.scope_context(db, control, scope, session["id"])
    if not module.game.session_live(ctx, {"game_running": True}):
        return None
    context = digest([directory, scope, session["id"]])
    # A heartbeat certifies the source, never a new position. Require an
    # uninterrupted series of successful reads and a single live process.
    c, before = module.collector, module.last_field
    process = getattr(module, "game_process", None)
    checked = c.checked_ns if c and c.continuous_seq and process is not None else 0
    if checked and not process.is_running():
        return None
    if checked and (time.monotonic_ns() - checked > 5_000_000_000 or c.directory_error):
        checked = 0
    same = (checked and before and before.get("checked_ns") and before["context"] == context
            and before["observation_seq"] == str(c.continuous_seq)
            and before["quality"] in ("fresh", "held", "unknown_threshold")
            and 0 <= checked - int(before["checked_ns"]) <= 5_000_000_000)
    if same and not status_seq:
        # Even with a resident game process, removal of the session journal
        # invalidates continuity. Use the actual source file, never a UI path.
        from .status_watch import stamp
        journal = db.execute("SELECT filename FROM observations WHERE seq=?",
                             (session["last_seq"],)).fetchone()
        if not journal or not journal[0] or not stamp(c.directory / journal[0]):
            same = False
            checked = 0
    now = datetime.now(UTC)
    packet = live(module.game, db, control, session, context, now, status_seq,
                  c.continuous_seq if same else None)
    if packet and packet["quality"] in ("fresh", "unknown_threshold") and c:
        packet["position_changed_at"] = c.moved_at
        if checked and packet["observation_seq"] == str(c.continuous_seq):
            if same and (before["cycle_id"], before["scope_key"], before["count"]) != (
                    packet["cycle_id"], packet["scope_key"], packet["count"]):
                return live(module.game, db, control, session, context, now, status_seq)
            packet["checked_ns"] = str(checked)
            if same and packet["quality"] == "fresh" and (
                    (now - datetime.fromisoformat(packet["source_time"])).total_seconds() > 5
                    or checked - c.received_ns > 5_000_000_000):
                packet["quality"] = "held"
    return packet


def position_observed(module, db, seq):
    """Update an already committed sampler from the validated Status bytes.

    The status has an observation ID but its WAL flush may still be pending.
    This transient measurement cannot open a cycle or advance the Journal.
    A busy slot falls back to publish(). A failed commit resets the instrument
    in the collector's error path.
    """
    before = module.last_field
    if not before or module.game_running is not True:
        return
    c = db.execute("SELECT * FROM projection_control").fetchone()
    if seq != c["revision"] + 1 or c["target"] is not None or c["building"] is not None:
        return
    packet = current_reading(module, db, c, seq)
    if (packet and packet["observation_seq"] == str(seq)
            and packet["scope_key"] == before["scope_key"] and packet["cycle_id"] == before["cycle_id"]):
        deliver(module, packet, wait=False)


def publish(module, *, reset=False):
    """Commit-time authority for structural changes, recovery and resets."""
    if module.flight_feed is None:
        return
    packet = None
    if not reset and module.game_running is True:
        with module.game.read() as (db, c):
            packet = current_reading(module, db, c)
    deliver(module, packet)


def deliver(module, packet, *, wait=True):
    before = module.last_field
    if before and packet and (before["scope_key"], before["cycle_id"]) == (packet["scope_key"], packet["cycle_id"]):
        packet["last_known"] = before["last_known"]
    if packet and packet["quality"] in ("fresh", "unknown_threshold"):
        packet["last_known"] = dict(value=packet["nearest_m"], utc=packet["source_time"])
    if before and packet and before.get("checked_ns") and packet.get("checked_ns"):
        # A stopped player needs only the independent watchdog heartbeat.
        if (int(packet["checked_ns"]) - int(before["checked_ns"]) < 2_000_000_000
                and dict(packet, checked_ns=before["checked_ns"]) == before):
            return
    if packet != before:
        # Keep the original receipt time even on a source-only heartbeat.
        received = module.collector.received_ns if module.collector and packet and packet["observation_seq"] else 0
        if module.flight_feed.send(packet, received, wait=wait):
            module.last_field = packet
