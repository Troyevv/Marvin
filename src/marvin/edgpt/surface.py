"""Project the current sampler from ordered Journal evidence, never saved UI state."""

from marvin.core import language
from marvin.core.language import tr
from .player_labels import localised

import json
import math
from datetime import UTC, datetime, timedelta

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


def position(db, row, sample, body, *, foot):
    # Status has no commander. Reject a snapshot unless its adjacent journal
    # context matches the raw session, world, FID and save of the organic event.
    prior = db.execute(
        """SELECT environment,commander,epoch,session FROM observations
        WHERE source=? AND kind='event' AND seq<=? ORDER BY seq DESC LIMIT 1""",
        (sample["source"], row["seq"]),
    ).fetchone()
    if not prior or not prior["session"] or any(prior[k] != sample[k] for k in prior.keys()):
        return
    data = json.loads(row["raw"])
    if not body["name"] or text(data.get("BodyName")) != body["name"]:
        return
    if ("BodyID" in data and body_id(data["BodyID"]) != body["body_id"]) or (
        "SystemAddress" in data and uid(data["SystemAddress"]) != body["system_address"]
    ):
        return
    lat, lon = data.get("Latitude"), data.get("Longitude")
    flags, extra = data.get("Flags"), data.get("Flags2")
    if (
        type(flags) != int
        or flags < 0
        or not flags & (1 << 21)
        or type(lat) not in (int, float)
        or type(lon) not in (int, float)
        or not -90 <= lat <= 90
        or not -180 <= lon <= 180
    ):
        return
    if foot and (type(extra) != int or extra < 0 or extra & 17 != 17):
        return
    radius = number(data.get("PlanetRadius", body["radius_m"]))
    if not radius or body["radius_m"] and not math.isclose(radius, body["radius_m"], rel_tol=0.0001):
        return
    return math.radians(lat), math.radians(lon), radius


def anchor(db, sample, body, revision):
    stamp = moment(sample["source_time"])
    if not stamp or stamp.year in (1, 9999):
        return
    candidates = []
    for index, row in enumerate(
        db.execute(
            """SELECT seq,raw,source_time FROM observations
        WHERE source=? AND event='Status' AND source_time BETWEEN ? AND ? AND kind='snapshot'
        AND filename='Status.json' AND seq<=? LIMIT 17""",
            (
                sample["source"],
                (stamp - timedelta(seconds=3)).isoformat()[:19],
                (stamp + timedelta(seconds=3)).isoformat()[:19],
                revision,
            ),
        )
    ):
        if index >= 16:
            return
        t = moment(row["source_time"])
        if t and (delta := abs((t - stamp).total_seconds())) <= 2:
            candidates.append((delta, row))
    if not candidates:
        return
    nearest = min(d for d, _ in candidates)
    points = {position(db, r, sample, body, foot=True) for d, r in candidates if d == nearest}
    if len(points) == 1:
        return points.pop()


def distance(point, other):
    lat, lon, r = point
    a, b, _ = other
    h = math.sin((a - lat) / 2) ** 2 + math.cos(a) * math.cos(lat) * math.sin((b - lon) / 2) ** 2
    return 2 * r * math.asin(math.sqrt(min(1, max(0, h))))


def separation(db, body, samples, revision, now):
    last = samples[-1]
    row = db.execute(
        """SELECT o.raw,o.seq,o.source_time FROM sidecars s JOIN observations o ON o.seq=s.latest
        WHERE s.name='Status.json' AND s.source=? AND s.status='ok' AND o.event='Status' AND o.seq<=?""",
        (last["source"], revision),
    ).fetchone()
    points = [anchor(db, s, body, revision) for s in samples]
    if not all(points) or len(set(points)) < len(points):
        return dict(reason="missing_sample_position")
    t = row and moment(row["source_time"])
    if not t or t < moment(last["source_time"]):
        return dict(reason="missing_status")
    if not -1 <= (now - t).total_seconds() <= 5:
        return dict(reason="stale_status")
    here = position(db, row, last, body, foot=False)
    if not here or not all(math.isclose(p[2], here[2], rel_tol=0.0001) for p in points):
        return dict(reason="invalid_status")
    metres = [math.floor(distance(here, p)) for p in points]
    return dict(nearest_m=min(metres), distances_m=metres, position_time=row["source_time"])


def cycles(db, base, session, address, start, facts, sources):
    # A change of landing site alone (Liftoff) does not abandon the sampler.
    for action in ("LeaveBody", "ApproachBody", "Died", "Shutdown"):
        barrier = db.execute(
            """SELECT ordering FROM game_history WHERE edition=? AND scope=?
            AND action=? ORDER BY ordering DESC LIMIT 1""",
            (*base, action),
        ).fetchone()
        if barrier:
            start = max(start, barrier[0])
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
        if language.current() == "en":
            ref = identify(obs) or {}
            for field in ("genus_name", "variant_name", "species_name"):
                obs[field] = localised(obs[field]) or None
            obs["species_name"] = ref.get("name") or obs["species_name"]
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
                appearance=ref.get(f"appearance_{language.current()}"),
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
        if cycle["progress"] in (1, 2):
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
        message = tr("edgpt.surface", "Analysis complete")
        if c["base_cr"]:
            message += tr("edgpt.surface", " · base ") + number(c["base_cr"], " CR")
    elif progress == 3:
        message = tr("edgpt.surface", "Awaiting analysis")
    elif progress is None:
        message = tr("edgpt.surface", "Sample taken · cycle start unknown")
    else:
        message = tr("edgpt.surface", "Sample taken")
        if c["distance_m"]:
            message += tr("edgpt.surface", " · move {0} m away").format(c['distance_m'])
    value = f"{progress} / 3" if progress else "—"
    instrument = Instrument(
        "scan",
        "pulse",
        tr("edgpt.surface", "SAMPLES"),
        value,
        state=message,
        tone="success" if c["state"] == "complete" else "normal",
    )
    card = Card(
        "exploration", c["name"] or tr("edgpt.surface", "Organic sample"), message, priority=2, instrument=instrument
    ).wire(change)
    return dict(
        card,
        semantic_key=f"science/{science['system_address']}/{c['attempt']}/{c['stage']}/{progress}",
        science=science["system_address"],
        sample=c["revision"],
    )
