"""Passive measurements. No service control, log reads or user-supplied targets."""

from datetime import datetime
import time
from uuid import uuid4
from zoneinfo import ZoneInfo

from marvin.core.server_watch import Facts, Reading
from .linux import sources, system

UNITS = {**sources.UNITS, **{name: name + ".service" for name in (
    "docker", "containerd", "marvin-forms", "marvin-review", "marvin-n8n-lan",
    "marvin-vpn-control", "marvin-vpn-ui", "adguard-berlin", "ssh", "tailscaled")}}
ACTIVE = {"queued", "retry", "delivered", "investigating"}
THRESHOLDS = {"ram": 95, "disk": 90, "temperature": 90, "cpu": 98}


def quiet(now, zone):
    return not 7 <= datetime.fromtimestamp(now, ZoneInfo(zone)).hour < 22


def collect(core, policy):
    units = {name: UNITS[name] for name in policy["units"]}
    readings = []
    metrics = {}
    if units:
        try:
            rows = sources.service_states(system.Page(), units).items
        except ValueError:
            rows = []
        states = {row.alias: row.active for row in rows
                  if row.load == "loaded" and row.active in {"active", "inactive", "failed"}}
        readings.extend(Reading(target=name, state=states.get(name, "unknown")) for name in units)
    if policy["n8n"]:
        source = core.operations.registration.source
        state = "not_configured"
        if source:
            ready = sources.readiness(source.port).ready
            state = {True: "ready", False: "not_ready", None: "unknown"}[ready]
        readings.append(Reading(target="n8n", state=state))
    info = None
    if policy["resources"]:
        try:
            info = system.summary()
        except ValueError:
            pass
    if info:
        metrics.update(cpu=info.cpu_percent, temperature=info.cpu_temperature_c)
        if info.ram and info.ram.total_bytes:
            metrics["ram"] = round(100 * (1 - info.ram.available_bytes / info.ram.total_bytes), 1)
        if info.root_disk and info.root_disk.total_bytes:
            metrics["disk"] = round(100 * (1 - info.root_disk.free_bytes / info.root_disk.total_bytes), 1)
    return Facts(observed=time.time(), readings=readings, **metrics)


def signals(facts):
    """Unknown breaks a run. A stopped service is not proof of failure."""
    for row in facts.readings:
        group = "n8n" if row.target == "n8n" else "devices" if len(row.target) == 36 else "services"
        bad = row.state in {"failed", "not_ready", "offline"}
        good = row.state in {"active", "ready", "online"}
        yield group, row.target, bad if bad or good else None
    for name, threshold in THRESHOLDS.items():
        value = getattr(facts, name)
        yield "resources", name, None if value is None else value >= threshold


def observe(state, facts):
    now = facts.observed
    episodes = state["episodes"]
    events = state["events"]
    current = {}
    for group, key, bad in signals(facts):
        prev = episodes.get(key, {})
        if bad is None:
            # Forget the baseline on loss of coverage, keep deduplication for an open incident.
            if prev.get("event"):
                current[key] = dict(event=prev["event"])
            continue
        if not bad:
            current[key] = {"healthy": True}
            continue
        if prev.get("event"):
            current[key] = prev
            continue
        # A sustained numerical limit is meaningful even at startup. Services
        # and devices still need a known-good state before a transition.
        if group != "resources" and not prev.get("healthy"):
            continue
        if "since" not in prev or not 0 <= now - prev.get("last", now) <= 125:
            current[key] = dict(healthy=group != "resources", since=now, last=now)
            continue
        current[key] = dict(prev, last=now)
        delay = {"devices": 180, "resources": 120}.get(group, 25)
        if now - prev["since"] >= delay:
            event_id = uuid4().hex
            current[key] = dict(event=event_id)
            events.append(dict(id=event_id, target=key, group=group, observed=now,
                               since=prev["since"], phase="queued", attempts=0,
                               deliver_by=now + 3600, expires=now + 5400))
    state["episodes"] = current
    state["facts"] = facts.model_dump()
    for event in events:
        if event["phase"] not in ACTIVE:
            continue
        if event["expires"] <= now or (event["phase"] in {"queued", "retry"} and event["deliver_by"] <= now):
            event["phase"] = "expired"
        elif current.get(event["target"], {}).get("event") != event["id"]:
            event["phase"] = "resolved"
    # Retain all live work and only a bounded tail of receipts.
    state["events"] = [ev for i, ev in enumerate(events) if ev["phase"] in ACTIVE or i >= len(events) - 24]
    state["budget"] = [at for at in state["budget"] if now - at < 86400]
