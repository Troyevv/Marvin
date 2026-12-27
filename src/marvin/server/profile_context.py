"""Profile-scoped, bounded inputs for one family briefing. No cross-profile fallback."""
from hashlib import sha256

from marvin.core.link import encode
from . import measurements


def context(devices, family, profile, now):
    if profile not in family.profiles:
        raise ValueError("permission_denied")
    assigned = {r.device_id: r for r in devices.clients() if family.group(r)["profile_id"] == profile}
    peers, sources, desktops = [], {}, []
    categories = set()
    for entry in devices.roster(family):
        key = entry["device_id"]
        row = assigned.get(key)
        if not row or entry["kind"] not in ("windows", "tablet", "phone") or not entry["online"]:
            continue
        live = devices.sessions[key]
        if live.row != row:
            continue
        if entry["kind"] == "windows":
            config = getattr(live, "desktop_dot", None)
            if (not config or config.generation != family.generation or config.profile_id != profile
                    or not live.tools.get("dot_get_context", {}).get("read")):
                continue
            desktops.append(dict(device_id=key, categories=sorted(config.categories)))
            categories.update(config.categories)
        else:
            if not live.tools.get("android_get_system_load", {}).get("read"):
                continue
            view = devices.store.run(measurements.status, key, measurements.binding(family, row), True, now)
            if not view["fresh"]:
                continue
            peers.append(dict(device_id=key, kind=entry["kind"], label=entry["label"], **view["latest"]))
            categories.add("devices")
        sources[key] = row.digest

    # Do not expose the watch roster, incidents or another profile's device state.
    facts = devices.watch.state["facts"]
    server = None
    if (devices.watch.enabled() and not devices.watch.policy["paused"] and facts
            and -10 <= now - facts["observed"] <= 120
            and (not desktops or "server" in categories)):
        server = dict(facts, readings=[r for r in facts["readings"] if len(r["target"]) != 36])
        categories.add("server")
    else:
        categories.discard("server")
    allowed = sorted(categories)
    scope = sha256(encode([family.generation, profile, sorted(sources.items()), desktops, allowed])).hexdigest()
    return dict(profile_id=profile, profile_name=family.profiles[profile], allowed=allowed,
                desktops=desktops, devices=peers, server=server, units=measurements.UNITS,
                as_of=now), sources, scope
