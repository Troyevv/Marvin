"""Profile-specific investigations, outside the public server status and shared history."""
from uuid import uuid4

from marvin.core.link import encode
from . import household, measurements
from .watch_sources import ACTIVE

WEEK = 7 * 86400
LIMITS = {"battery": 15, "battery_c": 45, "disk": 90}


def events(watch):
    for item in watch.briefings.profiles.values():
        yield from item.get("incidents", [])


def forget(watch, device):
    for item in watch.briefings.profiles.values():
        dirty = False
        for key in ("incidents", "reports"):
            rows = item.get(key, [])
            if any(r["target"] == device for r in rows):
                item[key] = [r for r in rows if r["target"] != device]
                dirty = True
        if dirty:
            watch.save()


def allowed(watch, family, profile):
    return {r.device_id:r for r in watch.devices.clients()
            if getattr(r,"kind",None) in ("phone", "tablet") and family.group(r)["profile_id"] == profile}


def sample(watch, family, row, now):
    live = watch.devices.sessions.get(row.device_id)
    if (not live or live.row != row or not live.active or not live.fresh()
            or not live.tools.get("android_get_system_load", {}).get("read")):
        return None
    status = watch.store.run(measurements.status, row.device_id, measurements.binding(family,row), True, now)
    return status["latest"] if status["fresh"] else None


def triggered(values, key):
    if not values or key not in values:
        return False
    if key == "battery":
        return values[key] <= LIMITS[key] and values.get("charging") is False
    return values[key] >= LIMITS[key]


def expire(watch, now):
    # Maintenance suspends sampling, not the retention deadline.
    for item in watch.briefings.profiles.values():
        reports = item.get("reports", [])
        keep = [r for r in reports if now-WEEK < r["received"] <= now]
        if len(keep) != len(reports):
            item["reports"] = keep
            watch.save()


def observe(watch, now):
    if not watch.briefings.profiles:
        return
    family = watch.store.run(household.read)
    for profile, item in watch.briefings.profiles.items():
        if not item.get("research"):
            continue
        rows = allowed(watch, family, profile)
        item["reports"] = [r for r in item.get("reports", []) if now - WEEK < r["received"] <= now
                           and r["target"] in rows and r["owner"] == rows[r["target"]].digest][:8]
        previous = {(e["target"],e["metric"]):e for e in item.get("incidents", [])}
        current = item["incidents"] = []
        for device, row in rows.items():
            value = sample(watch, family, row, now)
            for metric in LIMITS:
                old = previous.get((device,metric))
                if old and row.digest != old["owner"]:
                    old = None
                if not value or metric not in value:
                    if old and old["phase"] == "reported":
                        current.append(old)
                    continue
                if not triggered(value,metric):
                    continue
                if old and (old["phase"] != "observing" or 0 <= value["observed"] - old["observed"] <= 120):
                    if old["phase"] == "observing" and value["observed"] > old["observed"]:
                        old.update(phase="queued", observed=value["observed"], deliver_by=now+3600, expires=now+5400)
                    elif old["phase"] in ACTIVE and (now >= old["expires"] or
                            old["phase"] in {"queued","retry"} and now >= old["deliver_by"]):
                        old["phase"] = "expired"
                    current.append(old)
                else:
                    current.append(dict(group="devices", metric=metric, id=uuid4().hex, phase="observing",
                        target=device, owner=row.digest, profile=profile, since=value["observed"],
                        observed=value["observed"], attempts=0))


def investigate(watch, ev, report, now):
    family = watch.store.run(household.read)
    profile = ev["profile"]
    row = allowed(watch,family,profile).get(ev["target"])
    item = watch.briefings.profiles.get(profile)
    if not row or row.digest != ev["owner"] or not item or not item.get("research"):
        raise ValueError("permission_denied")
    if ev["phase"] == "reported":
        saved = next((r for r in item["reports"] if r["id"] == ev["id"]),None)
        if not saved or saved["report"] != report:
            raise ValueError("conflict")
        return dict(status="accepted", received=saved["received"])
    current = sample(watch, family, row, now)
    if not triggered(current, ev["metric"]):
        raise ValueError("stale_target")
    if report:
        if ev["phase"] != "investigating" or len(encode(report)) > 24000:
            raise ValueError("invalid_argument")
        ev["phase"] = "reported"
        saved = dict(id=ev["id"], target=row.device_id, owner=row.digest, report=report,
                     observed=ev["observed"],received=now)
        item["reports"] = [saved, *item.get("reports", [])[:7]]
        watch.save()
        return dict(status="accepted", received=now)
    ev["phase"] = "investigating"
    watch.save()
    return dict(profile_id=profile, profile_name=family.profiles[profile], device_kind=row.kind,
                target=row.device_id, metric=ev["metric"], since=ev["since"], observed=current["observed"],
                readings={k:current[k] for k in (*LIMITS,"charging") if k in current}, units=measurements.UNITS,
                instruction="Publish only this device's evidence, time and next step. Do not mix profiles.")


def feed(watch, family, profile, now, mobile):
    if not watch.briefings.policy(profile):
        return []
    item = watch.briefings.profiles[profile]
    rows = allowed(watch,family,profile)
    result = []
    for r in item.get("reports", []):
        row = rows.get(r["target"])
        if row and row.digest == r["owner"] and now - WEEK < r["received"] <= now:
            result.append(dict(id=r["id"], source="devices", received=r["received"], observed=r["observed"],
                               **r["report"]))
    if mobile:
        # Windows already receives shared reports through its normal discovery queue.
        for ev in watch.state["events"]:
            if (ev.get("report") and ev["group"] != "devices" and now-WEEK < ev["received"] <= now
                    and len(encode(ev["report"])) <= 24000):
                result.append(dict(id=ev["id"],source="server",received=ev["received"],
                                   observed=ev["observed"], **ev["report"]))
    return sorted(result, key=lambda r:r["received"], reverse=True)[:8]
