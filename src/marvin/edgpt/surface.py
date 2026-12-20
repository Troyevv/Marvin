"""Project the current sampler from ordered Journal evidence, never saved UI state."""

import heapq
import json
import math
from datetime import UTC, datetime

from .atlas import body_id
from .edexo import article, habitat, identify
from .stations import number, text, uid


def moment(raw):
    try:
        t = datetime.fromisoformat(raw)
        if t.tzinfo:
            return t.astimezone(UTC)
    except (TypeError, ValueError, OverflowError):
        pass


def same_session(db, row, sample):
    # Status has no commander. Reject a snapshot unless its adjacent journal
    # context matches the raw session, world, FID and save of the organic event.
    prior = db.execute(
        """SELECT environment,commander,epoch,session FROM observations
        WHERE source=? AND kind='event' AND seq<=? ORDER BY seq DESC LIMIT 1""",
        (sample["source"], row["seq"]),
    ).fetchone()
    return prior and prior["session"] and all(prior[k] == sample[k] for k in prior.keys())


def coordinates(data, radius):
    lat, lon = data.get("Latitude"), data.get("Longitude")
    if (type(lat) in (int, float) and type(lon) in (int, float)
            and -90 <= lat <= 90 and -180 <= lon <= 180 and radius):
        return math.radians(lat), math.radians(lon), radius


def position(row, body, *, foot):
    data = json.loads(row["raw"])
    if not body["name"] or text(data.get("BodyName")) != body["name"]:
        return
    if ("BodyID" in data and body_id(data["BodyID"]) != body["body_id"]) or (
        "SystemAddress" in data and uid(data["SystemAddress"]) != body["system_address"]
    ):
        return
    flags, extra = data.get("Flags"), data.get("Flags2")
    if type(flags) != int or flags < 0 or not flags & (1 << 21):
        return
    if foot and (type(extra) != int or extra < 0 or extra & 17 != 17):
        return
    radius = number(data.get("PlanetRadius", body["radius_m"]))
    if not radius or body["radius_m"] and not math.isclose(radius, body["radius_m"], rel_tol=0.0001):
        return
    return coordinates(data, radius)


def anchor(db, sample, body, revision, radius):
    stamp = moment(sample["source_time"])
    if not stamp:
        return
    # Elite can record the exact discovery in Journal while Status.json
    # remains unchanged throughout the scan.
    variant = text(json.loads(sample["details"]).get("Variant"))
    if variant:
        for row in db.execute(
            """SELECT raw FROM observations WHERE source=? AND event='CodexEntry'
            AND source_time=? AND kind='event' AND session=? AND seq<=?""",
            (sample["source"], sample["source_time"], sample["session"], revision),
        ):
            entry = json.loads(row["raw"])
            if (entry.get("Name") == variant and body_id(entry.get("BodyID")) == body["body_id"]
                    and uid(entry.get("SystemAddress")) == body["system_address"]):
                point = coordinates(entry, radius)
                if point:
                    return point

    # Walk outwards from the scan using two index seeks. A long flight
    # before the first on-foot fix must not be re-read for every HUD frame.
    def fixes(op, order):
        for row in db.execute(
            f"""SELECT seq,raw,source_time FROM observations INDEXED BY correlate_snapshot
            WHERE source=? AND event='Status' AND (source_time,seq) {op} (?,?) AND kind='snapshot'
            AND filename='Status.json' AND seq<=? ORDER BY source_time {order},seq {order}""",
            (sample["source"], sample["source_time"], sample["seq"], revision),
        ):
            t = moment(row["source_time"])
            if not t:
                continue
            if not same_session(db, row, sample):
                break
            yield abs(t - stamp), row

    # Stable merge prefers the last fix before the scan on an equal delta.
    for _, row in heapq.merge(fixes("<", "DESC"), fixes(">", "ASC"), key=lambda item: item[0]):
        point = position(row, body, foot=True)
        if point:
            return point


def distance(point, other):
    lat, lon, r = point
    a, b, _ = other
    h = math.sin((a - lat) / 2) ** 2 + math.cos(a) * math.cos(lat) * math.sin((b - lon) / 2) ** 2
    return 2 * r * math.asin(math.sqrt(min(1, max(0, h))))


def measure(db, body, samples, revision, now, *, continuous_seq=None):
    """Return one observation and distances in probe order, without rounding."""
    last = samples[-1]
    row = db.execute(
        """SELECT o.raw,o.seq,o.source_time FROM sidecars s JOIN observations o ON o.seq=s.latest
        WHERE s.name='Status.json' AND s.source=? AND s.status='ok' AND o.event='Status' AND o.seq<=?""",
        (last["source"], revision),
    ).fetchone()
    t = row and moment(row["source_time"])
    if not t:
        return row, "missing_status", []
    # ScanOrganic can follow the last movement. Only a live source can
    # keep that fix valid beyond the normal age for an unverified snapshot.
    age = (now - t).total_seconds()
    if age < -1 or (age > 5 and row["seq"] != continuous_seq):
        return row, "stale_status", []
    here = same_session(db, row, last) and position(row, body, foot=False)
    if not here:
        return row, "invalid_status", []
    points = [anchor(db, s, body, revision, here[2]) for s in samples]
    if not all(points) or len(set(p[:2] for p in points)) < len(points):
        return row, "missing_sample_position", []
    if not all(math.isclose(p[2], here[2], rel_tol=0.0001) for p in points):
        return row, "invalid_status", []
    return row, None, [distance(here, p) for p in points]


def separation(measurement):
    row, reason, distances = measurement
    if reason:
        return dict(reason=reason)
    metres = [math.floor(d) for d in distances]
    return dict(nearest_m=min(metres), distances_m=metres, position_time=row["source_time"])


def reading(body, samples, scope_key, measurement):
    cycle = next(c for c in body["cycles"] if c["current"])
    row, reason, values = measurement
    threshold = cycle["distance_m"]
    status = json.loads(row["raw"]) if row else {}
    flags, extra = status.get("Flags"), status.get("Flags2")
    transport = ""
    if type(extra) is int and extra >= 0 and extra & 1:
        transport = "Пешком"
    elif type(flags) is int and flags >= 0:
        transport = "ТРП" if flags & (1 << 26) else "Корабль" if flags & (1 << 24) else ""
    quality = {"missing_status": "missing", "stale_status": "stale",
               "missing_sample_position": "missing", "invalid_status": "invalid"}.get(reason, "fresh")
    if len(samples) == 3:
        quality, values = "analysis", []
    elif not threshold and not reason:
        quality, reason = "unknown_threshold", "unknown_threshold"
    closest = min(range(len(values)), key=values.__getitem__) if values else None
    nearest = values[closest] if values else None
    known = nearest is not None and bool(threshold)
    probes = [dict(probe_id=str(s["seq"]), ordinal=i+1, quality=quality,
                   metres=math.floor(values[i]) if values else None) for i, s in enumerate(samples)]
    return dict(scope_key=scope_key, cycle_id=cycle["attempt"], observation_seq=str(row["seq"]) if row else None,
                source_time=row["source_time"] if row else None, quality=quality, reason=reason,
                transport=transport, count=len(samples), threshold_m=threshold, distances_m=probes,
                nearest_m=math.floor(nearest) if values else None,
                nearest_probe_id=probes[closest]["probe_id"] if values else None,
                remaining_m=math.ceil(max(0, threshold-nearest)) if known else None,
                ready=nearest >= threshold if known else None,
                fraction=min(1., nearest/threshold) if known else 0., last_known=None,
                name=cycle["name"] or "Организм", body_id=body["body_id"])


def cycles(db, base, session, address, start, facts, sources):
    # A change of landing site alone (Liftoff) does not abandon the sampler.
    for action in ("LeaveBody", "Died", "Shutdown", "DamagedRecord"):
        barrier = db.execute(
            """SELECT ordering FROM game_history WHERE edition=? AND scope=?
            AND action=? ORDER BY ordering DESC LIMIT 1""",
            (*base, action),
        ).fetchone()
        if barrier:
            start = max(start, barrier[0])
    # Returning to the original site must not resurrect a sampler invalidated
    # at a different body in between. Keep only the latest visit per site.
    sites = {}
    for visit in db.execute(
        """SELECT details,ordering FROM game_history WHERE edition=? AND scope=? AND session=?
           AND ordering>=? AND action IN ('ApproachBody','Touchdown','Disembark') ORDER BY ordering""",
        (*base, session, start),
    ):
        d = json.loads(visit["details"])
        sites[uid(d.get("SystemAddress")), body_id(d.get("BodyID"))] = visit["ordering"]
    cycle = previous = None
    complete = set()
    seen = set()
    anchors = []
    for row in db.execute(
        """SELECT h.details,h.ordering,h.session AS game_session,
        o.source,o.seq,o.source_time,o.session,o.environment,o.commander,o.epoch
        FROM game_history h JOIN observations o ON o.seq=h.seq WHERE h.edition=? AND h.scope=?
        AND h.section='exploration' AND h.object>=? AND h.object<? AND h.action='ScanOrganic'
        ORDER BY h.ordering""",
        (*base, address + "/", address + "0"),
    ):
        d = json.loads(row["details"])
        bid = body_id(d.get("Body"))
        stage = d.get("ScanType")
        if uid(d.get("SystemAddress")) != address or bid is None or stage not in ("Log", "Sample", "Analyse"):
            continue
        obs = {
            k.lower() + suffix: text(d.get(k + field))
            for k in ("Genus", "Species", "Variant")
            for field, suffix in (("", ""), ("_Localised", "_name"))
        }
        if not obs["species"] or not obs["genus"]:
            continue
        key = bid, obs["genus"].casefold(), obs["species"].casefold()
        stamp = row["source_time"]
        event = key, stage, moment(stamp)
        if event in seen or key in complete:
            continue
        seen.add(event)
        item = facts[bid]
        if row["ordering"] > item.get("ordering", ""):
            sources[bid] = row["seq"]
            item.update(ordering=row["ordering"], time=stamp, previous=row["ordering"] < start)
        item.setdefault("times", {})["ScanOrganic"] = stamp
        item.setdefault("taxa", {})[(key, obs["variant"])] = obs
        current = row["game_session"] == session and row["ordering"] >= start
        if current and any(order > row["ordering"] and (site not in (None, address) or planet not in (None, bid))
                           for (site, planet), order in sites.items()):
            current = False
        run = key, row["game_session"], current
        if run != previous:
            if previous:
                cycle["current"] = False
                if cycle["state"] != "complete":
                    cycle["state"] = "interrupted"
            ref = identify(obs) or {}
            cycle = dict(
                **obs,
                body_id=bid,
                attempt=str(row["seq"]),
                steps=[],
                progress=None,
                current=current,
                has_article=bool(article(obs["genus"])),
                name=ref.get("name") or obs["species_name"],
                base_cr=ref.get("base_cr"),
                distance_m=ref.get("distance_m"),
                id=ref.get("id"),
                appearance=ref.get("appearance_ru"),
                habitat=habitat(ref.get("conditions", {})),
            )
            item.setdefault("cycles", {})[key] = cycle
            anchors = []
            previous = run
        if stage == "Log":
            if cycle["progress"] is not None:
                continue
            cycle["progress"] = 1
            anchors = [row]
        elif stage == "Sample":
            if cycle["progress"] == 3:
                continue
            if cycle["progress"] is not None:
                cycle["progress"] += 1
                anchors.append(row)
        else:
            complete.add(key)
            cycle["progress"] = 3
        cycle.update({k: v for k, v in obs.items() if v})
        cycle.update(
            stage=stage,
            source_time=stamp,
            revision=row["seq"],
            state="complete" if stage == "Analyse" else "collecting" if current else "interrupted",
        )
        if len(cycle["steps"]) < 4 or stage == "Analyse":
            cycle["steps"].append(dict(event=stage, seq=str(row["seq"]), source_time=stamp))
    if previous and cycle["current"]:
        if cycle["state"] == "collecting" and anchors:
            return cycle["body_id"], anchors


def episode(science, change):
    from .live_cards import Card, Instrument, number

    if change["revision"] != science.get("surface_revision"):
        return
    b = next((b for b in science["bodies"] if b["body_id"] == science["surface_body"]), None)
    if not b:
        return
    c = next(c for c in b["cycles"] if c["current"])
    progress = c["progress"]
    if (b["skipped"] or c["genus"] in b["skipped_genera"]) and c["state"] != "complete":
        return
    if c["state"] == "complete":
        message = "Анализ завершён"
        if c["base_cr"]:
            message += " · база " + number(c["base_cr"], " CR")
    elif progress == 3:
        message = "Ожидается анализ"
    elif progress is None:
        message = "Проба взята · начало цикла неизвестно"
    else:
        message = "Проба взята"
        if c["distance_m"]:
            message += f" · отойдите на {c['distance_m']} м"
    value = f"{progress} / 3" if progress else "—"
    instrument = Instrument(
        "scan",
        "pulse",
        "ОБРАЗЦЫ",
        value,
        state=message,
        tone="success" if c["state"] == "complete" else "normal",
    )
    card = Card(
        "exploration", c["name"] or "Органический образец", message, priority=2, instrument=instrument
    ).wire(change)
    return dict(
        card,
        semantic_key=f"science/{science['system_address']}/{c['attempt']}/{c['stage']}/{progress}",
        science=science["system_address"],
        sample=c["revision"],
    )
