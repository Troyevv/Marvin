"""One committed, bounded navigation snapshot for the native HUD and Command.

This is a local read contract, not a second tracker. All progress and distances
come from the existing EDGPT projection. View selection never changes NavRoute.
"""

from marvin.core.language import messages, tr

import hashlib
import json
import math
from datetime import datetime
from functools import lru_cache

from .live_cards import ROUTE, fact, label, number, route_card
from .player_labels import name
from .tracking import coordinate

MAP_NODES = 96
HUD_NODES = 7
# Leave room for the IPC response envelope. Geometry yields before event cards.
REPLY_BUDGET = 120 * 1024


@messages
def REASONS():
    return {
        "module_unavailable": tr("edgpt.flight_state", "EDGPT unavailable"),
        "module_stopped": tr("edgpt.flight_state", "EDGPT collection paused"),
        "no_session": tr("edgpt.flight_state", "No confirmed game session"),
        "session_closed": tr("edgpt.flight_state", "Game session ended"),
        "game_stopped": tr("edgpt.flight_state", "Elite Dangerous is not running"),
        "game_unknown": tr("edgpt.flight_state", "Game status unknown"),
        "session_mismatch": tr("edgpt.flight_state", "Waiting for current session Journal"),
        "source_unavailable": tr("edgpt.flight_state", "Game source unavailable"),
        "source_unknown": tr("edgpt.flight_state", "Game source availability unknown"),
        "projection_pending": tr("edgpt.flight_state", "Game state still updating"),
        "stale_plan": tr("edgpt.flight_state", "Route plan stale · awaiting current route"),
        "missing_route_snapshot_or_origin": tr("edgpt.flight_state", "Route start unconfirmed"),
        "missing_route_geometry": tr("edgpt.flight_state", "Jump count known · route geometry unavailable"),
        "clear_pending": tr("edgpt.flight_state", "Route cleared · flight outcome pending"),
    }


def digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    ).hexdigest()


def seal(snapshot):
    # The archive cursor can advance for an unrelated material observation.
    # Neither a read nor a projection rebuild is a new presentation event.
    snapshot["revision"] = digest({
        k: v for k, v in snapshot.items() if k not in {"revision", "data_revision", "hud"}
    })
    return snapshot


def empty_flight(reason="no_session", revision=0):
    return seal({
        "version": 1,
        "context": "",
        "data_revision": revision,
        "scope": None,
        "session": None,
        "active": False,
        "status": "no_session" if reason == "no_session" else "unavailable",
        "reason": reason,
        "reason_text": REASONS[reason],
        "commander": tr("edgpt.flight_state", "Commander"),
        "system": "",
        "source_time": None,
        "observed_at": None,
        "route": None,
        "primary": None,
    })


def stale_plan(db, seq):
    row = db.execute(
        """SELECT s.status,s.latest,o.kind FROM observations o LEFT JOIN sidecars s
            ON s.source=o.source AND s.name=o.filename WHERE o.seq=?""",
        (seq,),
    ).fetchone()
    return bool(row and row["kind"] == "snapshot"
                and (row["status"] != "ok" or row["latest"] != seq))


@lru_cache(maxsize=4)
def geometry(serialized_stops):
    """Cache an immutable frame from the whole route, never the visible leg.

    A common scale preserves proportions. Missing XYZ selects an explicitly
    schematic ordered line instead of pretending to know spatial coordinates.
    """
    stops = json.loads(serialized_stops)
    points = [coordinate(stop) for stop in stops]
    spatial = bool(points) and all(point is not None for point in points)
    if spatial:
        minimum = [min(p[i] for p in points) for i in range(3)]
        spans = [max(p[i] for p in points) - minimum[i] for i in range(3)]
        a, b = sorted(range(3), key=lambda i: (-spans[i], i))[:2]
        span = max(spans[a], spans[b])
    nodes = []
    for i, stop in enumerate(stops):
        if spatial and span:
            x = (points[i][a] - minimum[a] + (span - spans[a]) / 2) / span
            y = (points[i][b] - minimum[b] + (span - spans[b]) / 2) / span
        else:
            x, y = (0.5, 0.5) if spatial else (i / max(1, len(stops) - 1), 0.5)
        leg = (math.dist(points[i - 1], points[i])
               if i and points[i - 1] is not None and points[i] is not None else None)
        nodes.append((i, label(stop.get("StarSystem"), 64), round(x, 7), round(y, 7),
                      label(stop.get("StarClass"), 24) or None, leg))
    return "spatial" if spatial else "schematic", tuple(nodes)


def indices(count, current, limit, *, overview=True):
    if count <= limit:
        return list(range(count))
    at = max(0, min(current or 0, count - 1))
    if not overview:
        first = max(0, min(at - 2, count - limit))
        return list(range(first, first + limit))
    # Endpoints and nearby confirmed legs survive overview decimation. Original
    # indices stay intact; callers disclose the returned and total node counts.
    keep = {0, count - 1, at, max(0, at - 1), min(count - 1, at + 1)}
    slots = limit - len(keep)
    for i in range(1, slots + 1):
        keep.add(round(i * (count - 1) / (slots + 1)))
    if len(keep) < limit:
        for i in range(limit):
            keep.add(round(i * (count - 1) / (limit - 1)))
            if len(keep) >= limit:
                break
    return sorted(keep)


def map_nodes(frame, revision, current, limit, *, overview=True):
    prefix = digest(revision)[:16]
    result = []
    for idx in indices(len(frame), current, limit, overview=overview):
        i, title, x, y, star_class, leg = frame[idx]
        state = ("unconfirmed" if current is None else "visited" if i < current else
                 "current" if i == current else "next" if i == current + 1 else "future")
        result.append({
            "key": f"{prefix}/{i}", "index": i, "name": title,
            "x": x, "y": y, "star_class": star_class, "leg_ly": leg,
            "state": state, "current": state == "current", "next": state == "next",
            "final": i == len(frame) - 1,
        })
    return result


def count(value):
    return value if type(value) is int and value >= 0 else None


def measurement(value):
    return value if type(value) in (int, float) and math.isfinite(value) and value >= 0 else None


def jump_unit(value):
    from marvin.core.language import plural
    return plural("edgpt.flight_state", "jump", "jumps", value or 0)


def hud_context(db, base, session, location, location_seq):
    """Keep flight manoeuvres separate from the route's semantic revision.

    One indexed lookup per signal (query_history_action), including when there
    is no NavRoute. A new location ends earlier local activity.
    """
    boundary = location_seq
    local = bool(location.get("Docked"))
    busy_until = 0
    for action, seconds in (("StartJump", 30), ("UnderAttack", 6), ("Interdicted", 6),
                            ("Touchdown", 0), ("Liftoff", 3)):
        row = db.execute(
            """SELECT h.session,h.seq,o.source_time FROM game_history h
               JOIN observations o ON o.seq=h.seq
               WHERE h.edition=? AND h.scope=? AND h.action=?
               ORDER BY h.ordering DESC LIMIT 1""", (*base, action)
        ).fetchone()
        if not row or row["session"] != session["id"] or row["seq"] <= location_seq:
            continue
        if row["seq"] > boundary:
            boundary = row["seq"]
            local = action == "Touchdown"
        if seconds:
            try:
                stamp = datetime.fromisoformat(row["source_time"])
                if stamp.tzinfo:
                    busy_until = max(busy_until, stamp.timestamp() + seconds)
            except (TypeError, ValueError, OverflowError, OSError):
                pass
    return dict(boundary=boundary, local=local, busy_until=busy_until, ship=session["ship"])


def snapshot(module, db, control, session, directory):
    game = module.game
    if session is None:
        return empty_flight(revision=control["revision"])
    scope = session["scope"]
    context = game.scope_context(db, control, scope, session["id"])
    reason = None
    if module.state != "running":
        reason = "module_stopped"
    elif session["closed"] or context["session_status"] != "open_observed":
        reason = "session_closed"
    elif module.game_running is False:
        reason = "game_stopped"
    elif module.game_running is not True:
        reason = "game_unknown"
    elif not game.session_live(context, {"game_running": module.game_running}):
        reason = "session_mismatch"
    elif module.available is False:
        reason = "source_unavailable"
    elif module.available is not True:
        reason = "source_unknown"
    elif not game.envelope(db, control)["up_to_date"]:
        reason = "projection_pending"
    base = control["active"], scope
    rows = {
        row["object"]: row for row in db.execute(
            """SELECT object,data,field_sources,seq FROM entities WHERE edition=? AND scope=?
               AND section='navigation' AND owner=? AND object IN ('location','route','target')""",
            (*base, session["id"]),
        )
    }
    location = json.loads(rows["location"]["data"]) if "location" in rows else {}
    pilot = db.execute(
        """SELECT data FROM entities WHERE edition=? AND scope=? AND section='commander'
           AND object IN ('LoadGame','Commander','NewCommander') ORDER BY seq DESC LIMIT 1""",
        base,
    ).fetchone()
    info = json.loads(pilot[0]) if pilot else {}
    source = game.provenance(db, rows["location"]["seq"]) if "location" in rows else {}
    result = {
        "version": 1,
        "context": digest([directory, scope, session["id"]]),
        "data_revision": control["revision"],
        "scope": scope,
        "session": session["id"],
        "active": reason is None,
        "status": "current" if reason is None else "last_known",
        "reason": reason,
        "reason_text": REASONS.get(reason, ""),
        "commander": name(info.get("Commander") or info.get("Name")) or tr("edgpt.flight_state", "Commander"),
        "system": label(location.get("StarSystem")),
        "system_address": str(location.get("SystemAddress") or ""),
        "location_time": (source or {}).get("source_time"),
        "docked_market": str(location.get("MarketID") or "") if location.get("Docked") else "",
        "hud": hud_context(db, base, session, location, (source or {}).get("seq", 0)),
        "source_time": (source or {}).get("source_time"),
        "observed_at": (source or {}).get("observed_at"),
        "route": None,
        "primary": None,
    }
    if "route" not in rows:
        return seal(result)
    raw = json.loads(rows["route"]["data"])
    field_sources = json.loads(rows["route"]["field_sources"])
    plan = game.provenance(db, raw.get("route_source_seq")) or {}
    progress = game.provenance(db, field_sources.get("remaining_jumps")) or plan
    route_reason = raw.get("reason")
    route_status = raw.get("status")
    stale = (route_status not in {"arrived", "clear_pending"}
             and stale_plan(db, raw.get("route_source_seq")))
    if stale:
        route_reason = route_status = "stale_plan"
    elif route_status == "clear_pending":
        route_reason = "clear_pending"
    current = count(raw.get("jump_index"))
    remaining = count(raw.get("remaining_jumps"))
    if stale:
        current = remaining = None
    elif not raw.get("stops") and remaining is not None:
        # FSDTarget can supply a real remaining count without NavRoute.json.
        # Keep that observed value, but do not invent a route geometry/origin.
        route_reason = "missing_route_geometry"
    serialized = json.dumps(raw.get("stops") or [], sort_keys=True,
                            separators=(",", ":"), ensure_ascii=True)
    mode, frame = geometry(serialized)
    nodes = map_nodes(frame, raw.get("revision_id"), current, MAP_NODES)
    target = raw.get("target_leg") or {}
    next_name = (frame[current + 1][1] if current is not None and current + 1 < len(frame)
                 else label(target.get("StarSystem")) or None)
    if not frame and raw.get("jump_target") and str(target.get("SystemAddress")) != str(raw["jump_target"]):
        # FSDTarget may already point at the following leg during this jump.
        next_name = None
    if stale or route_status == "arrived":
        next_name = None
    route = {
        "revision": raw.get("revision_id"),
        "status": route_status,
        "reason": route_reason,
        "reason_text": REASONS.get(route_reason, ""),
        "jump_index": current,
        "total_jumps": count(raw.get("total_jumps")),
        "remaining_jumps": remaining,
        "destination_address": str((raw.get("destination") or {}).get("SystemAddress") or ""),
        "destination": label((raw.get("destination") or {}).get("StarSystem")),
        "next_system": next_name,
        "source_time": plan.get("source_time"),
        "observed_at": plan.get("observed_at"),
        "progress_time": progress.get("source_time"),
        "progress_observed_at": progress.get("observed_at"),
        "map_mode": mode,
        "geometry_revision": digest([raw.get("revision_id"), serialized]),
        "nodes": nodes,
        "node_count": len(frame),
        "returned_count": len(nodes),
        "truncated": len(nodes) < len(frame),
        **{key: None if stale and key in {"remaining_route_ly", "direct_to_destination_ly"} else measurement(raw.get(key))
           for key in ("remaining_route_ly", "flown_ly", "direct_to_destination_ly", "route_length_ly")},
    }
    result["route"] = route
    result.update(source_time=progress.get("source_time"), observed_at=progress.get("observed_at"))
    if reason is None:
        display = route_card(raw | ({"remaining_jumps": None, "jump_index": None,
                                    "remaining_route_ly": None, "direct_to_destination_ly": None}
                                   if stale else {}))
        display.title = route["destination"] or ROUTE.get(route_status, tr("edgpt.flight_state", "Navigation"))
        display.instrument.caption = tr("edgpt.flight_state", "REMAINING")
        display.instrument.value = number(remaining)
        display.instrument.unit = jump_unit(remaining)
        display.instrument.state = REASONS.get(route_reason) or ROUTE.get(route_status, tr("edgpt.flight_state", "Route"))
        display.instrument.nodes = map_nodes(frame, raw.get("revision_id"), current, HUD_NODES)
        display.instrument.readings = [fact(tr("edgpt.flight_state", "Next"), next_name)] if next_name else []
        if stale:
            display.current = None
            display.instrument.tone = "caution"
        semantic_key = "navigation/" + result["context"] + "/" + digest(raw.get("revision_id"))[:16]
        result["primary"] = display.view() | {
            "id": semantic_key, "semantic_key": semantic_key, "level": 2,
            "source": {"source_time": progress.get("source_time"),
                       "observed_at": progress.get("observed_at"), "event": progress.get("event")},
            "scope": scope, "session": session["id"],
        }
    return seal(result)


def fit_reply(reply):
    """Only reduce overview geometry when legacy history/event bursts need room."""
    flight = reply.get("flight") or {}
    route = flight.get("route")
    science = flight.get("science")
    if science and science["bodies"]:
        size = len(json.dumps(reply, ensure_ascii=False, separators=(",", ":")).encode())
        while science["bodies"] and size > REPLY_BUDGET:
            size -= len(json.dumps(science["bodies"].pop(), ensure_ascii=False, separators=(",", ":")).encode())
            science["truncated"] = True
    if not route:
        return reply
    nodes = route["nodes"]
    for limit in (48, 24, 8):
        if len(json.dumps(reply, ensure_ascii=False, separators=(",", ":")).encode()) <= REPLY_BUDGET:
            break
        if len(nodes) <= limit:
            continue
        required = {n["key"] for n in nodes if n["current"] or n["next"] or n["final"]}
        required.add(nodes[0]["key"])
        selected = [n for n in nodes if n["key"] in required]
        for idx in indices(len(nodes), None, limit):
            if nodes[idx]["key"] not in required and len(selected) < limit:
                selected.append(nodes[idx])
        nodes = sorted(selected, key=lambda n: n["index"])
        route.update(nodes=nodes, returned_count=len(nodes), truncated=True)
    return reply
