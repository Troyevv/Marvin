"""Slow Windows providers share one lane, independent of the resource sampler."""

import asyncio
from datetime import UTC, datetime
import time
import logging
from uuid import uuid4

from . import history
from .collect import collect, cpu_reading
from .sources import SOURCES
from .contracts import EventFilter


def application_stamp():
    import winreg

    signature = []
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY):
            for path in (
                r"Software\Microsoft\Windows\CurrentVersion\Uninstall",
                r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\Repository\Packages",
            ):
                try:
                    with winreg.OpenKey(hive, path, 0, winreg.KEY_READ | view) as key:
                        signature.append(winreg.QueryInfoKey(key))
                except OSError:
                    signature.append(None)
    return tuple(signature)


def inventory_stamp(category):
    """Cheap invalidation hints; periodic collection also covers missed notifications."""
    import os
    import winreg
    from pathlib import Path

    if category == "adapters":
        import psutil
        return tuple(sorted((name, s.isup, s.speed) for name, s in psutil.net_if_stats().items()))
    signature = []
    if category == "hardware":
        keys = [(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Enum", 0)]
    else:
        run = r"Software\Microsoft\Windows\CurrentVersion"
        keys = [(hive, run + "\\" + suffix, view) for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE)
                for suffix in ("Run", "RunOnce") for view in (winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY)]
        for env in ("APPDATA", "PROGRAMDATA"):
            try:
                folder = Path(os.environ[env]) / "Microsoft/Windows/Start Menu/Programs/Startup"
                signature.append(folder.stat().st_mtime_ns)
            except (KeyError, OSError):
                signature.append(None)
    for hive, path, view in keys:
        try:
            with winreg.OpenKey(hive, path, 0, winreg.KEY_READ | view) as key:
                signature.append(winreg.QueryInfoKey(key))
                if category == "hardware":
                    for index in range(signature[-1][0]):
                        bus = winreg.EnumKey(key, index)
                        with winreg.OpenKey(key, bus) as devices:
                            signature.append((bus, winreg.QueryInfoKey(devices)))
        except OSError:
            signature.append(None)
    return tuple(signature)


# One serial lane serves all inventory views. Fast changing counters stay in Monitor.
STATIC = {"hardware", "gpu", "adapters"}
INTERVALS = {"hardware": 1800, "temperatures": 30, "storage": 60, "services": 45,
             "startup": 300, "scheduler": 600, "adapters": 120, "reachability": 120,
             "events": 60, "gpu": 600}
SETTINGS = {"storage": "disks", "scheduler": "services", "adapters": "network",
            "reachability": "network", "connections": "network", "hardware": "resources",
            "startup": "applications"}


async def run(monitor):
    from .module import grant_for
    module = monitor.module

    def permission(category, epoch=None):
        access = module.probe.access
        grants = ("system_app_inventory",) if category == "applications" else (
            "system_inventory", grant_for(category)
        )
        if epoch is None:
            return access.generation(*grants)
        for grant in grants:
            access.require(grant, epoch)
        return epoch

    deadlines = monitor.inventory_deadlines
    sensor_sampled = None
    from .transitions import Changes
    changes = Changes()
    previous_space = {}
    last_apps = None
    checked = {}
    stamps = {}
    while not monitor.stopped:
        monitor.inventory_wake.clear()
        now = time.monotonic()
        busy = monitor.busy
        focus = monitor.inspecting if now < monitor.focus_until else None
        # A foreground page requests its category even during a fullscreen session.
        idle = not busy and (monitor.idle_seconds or 0) >= 60
        watching = focus == "temperatures" or now < monitor.want_dashboard
        sensor_interval = 15 if busy else 5 if watching else 10
        selected = None
        try:
            candidates = list(INTERVALS) + ["applications"]
            if focus in candidates:
                candidates.remove(focus)
                candidates.insert(0, focus)
            for category in candidates:
                if not monitor.settings.get(SETTINGS.get(category, category), True):
                    deadlines.pop(category, None)
                    continue
                try:
                    epoch = permission(category)
                except ValueError:
                    deadlines.pop(category, None)
                    continue
                if category in STATIC and not idle and category != focus:
                    continue
                if category == monitor.manual_category:
                    continue
                changed = False
                if category in {"startup", "hardware", "adapters"} and now >= checked.get(category, 0):
                    checked[category] = now + (60 if busy else 20)
                    stamp = await asyncio.to_thread(inventory_stamp, category)
                    changed = category in stamps and stamp != stamps[category]
                    stamps[category] = stamp
                    if category == monitor.manual_category:
                        continue
                old_epoch, due = deadlines.get(category, (None, 0))
                if changed:
                    due = 0
                if category == "temperatures" and sensor_sampled is not None:
                    due = sensor_sampled + sensor_interval
                if epoch != old_epoch or now >= due:
                    selected = category
                    break
            if selected is None:
                try:
                    await asyncio.wait_for(monitor.inventory_wake.wait(), 2)
                except TimeoutError:
                    pass
                continue
            category = selected
            interval = INTERVALS.get(category, 30)
            # Keep periodic volume evidence for space-drop alerts even during active use.
            if category not in STATIC and (busy or (category == "storage" and not idle and focus != category)):
                interval *= 2
            deadlines[category] = reservation = epoch, now + interval
            if category == "temperatures":
                sensor_sampled = None
            if category == "applications":
                stamp = (epoch, await asyncio.to_thread(application_stamp))
                # Grants and the background toggle may change during the registry read.
                if monitor.stopped or not monitor.settings.get("applications", True):
                    continue
                permission(category, epoch)
                snap = module.lifecycle.snapshots.get(category)
                if stamp != last_apps or not snap or now - snap.collected >= 240:
                    await module.lifecycle.refresh(category)
                    last_apps = stamp
                continue

            def authorize():
                if monitor.stopped or not monitor.settings.get(SETTINGS.get(category, category), True):
                    raise ValueError("unavailable")
                permission(category, epoch)

            reports, rows = [], []
            for src in SOURCES[category]:
                if category == "gpu" and src.key not in {"display", "dxgi"}:
                    continue  # NVML utilization and memory are already sampled by Telemetry.
                if deadlines.get(category) is not reservation:
                    break
                if category in STATIC and monitor.busy and category != focus:
                    # Do not start further native readers when a game takes focus.
                    deadlines.pop(category)
                    break
                authorize()
                options = EventFilter().bounds() if category == "events" else {}
                if src.key == "nvtemp" and monitor.settings.get("resources", True):
                    from .contracts import Hardware, SourceReport
                    from marvin.core.models import now as utc_now
                    stamp = monitor.hardware.get("measuredAt")
                    at = datetime.fromtimestamp(stamp, UTC) if stamp is not None else utc_now()
                    temp = monitor.hardware.get("gpuTemp") if stamp is not None and 0 <= time.time()-stamp <= 8 else None
                    batch = [Hardware(kind="sensor", name=monitor.hardware.get("gpuName") or "NVIDIA",
                                      observed_at=at, source=src.key,
                                      metrics=[dict(name="temperature", unit="celsius", value=temp)])] if temp is not None else []
                    report = SourceReport(source=src.key, coverage=src.coverage, observed_at=at,
                                          rows=len(batch), issues=[] if batch else ["no_sensor"])
                else:
                    report, batch = await collect(src, options)
                reports.append(report)
                rows.extend(batch)
            if deadlines.get(category) is not reservation:
                continue
            authorize()
            if category == "temperatures":
                lhm = next(r for r in reports if r.source == "lhm")
                monitor.cpu_sensor = epoch, cpu_reading(rows, lhm.issues)
                if lhm.rows:
                    sensor_sampled = time.monotonic()
                    interval = sensor_interval
            if category == "adapters":
                rows.sort(key=lambda r: (r.state != "Up", bool(r.virtual), r.name.casefold()))
            if old_epoch != epoch:
                changes.last.pop(category, None)
                if category == "storage":
                    previous_space.clear()
            baselines = set()
            if category == "storage":
                current_space = {}
                for row in rows:
                    if row.kind != "volume" or row.volume_role not in {"system", "user"}:
                        continue
                    item = history.evidence(row)
                    if not item:
                        continue
                    key, free = item.subject_id, item.facts.free_bytes
                    previous = previous_space.get(key)
                    if not previous or not 0 < now - previous[0] <= 180 or previous[2] != item.facts.capacity_bytes:
                        baselines.add(key)

                    def save_capacity(db):
                        from . import volume_history
                        authorize()
                        at = item.observed_at.timestamp()
                        volume_history.add(db, row.device_id.lower(), observed_at=at,
                            capacity=item.facts.capacity_bytes, used=item.facts.capacity_bytes-free, free=free)
                        delta = volume_history.change24h(db, row.device_id.lower(), now=at)
                        previous_episode = db.execute("SELECT active FROM monitor_episodes WHERE kind='space_drop_24h' AND subject=?", (key,)).fetchone()
                        active = bool(previous_episode and previous_episode[0])
                        loss = -delta["free_delta"] if delta["quality"] == "observed" else None
                        threshold = max((1 if active else 2) * 1024**3, int((.025 if active else .05) * item.facts.capacity_bytes))
                        current = loss is not None and loss >= threshold
                        db.execute("INSERT OR REPLACE INTO monitor_episodes VALUES('space_drop_24h',?,?)", (key, int(current)))
                        if current and not active and key not in baselines:
                            publish_loss(db, item, loss, delta["interval_seconds"], authorize, "space_drop_24h")
                    await asyncio.to_thread(module.store.run, save_capacity)
                    if key not in baselines:
                        loss = previous[1] - free
                        if loss >= max(2 * 1024**3, int(.05 * item.facts.capacity_bytes)):
                            await asyncio.to_thread(module.store.run, publish_loss, item, loss, now - previous[0], authorize)
                    current_space[key] = now, free, item.facts.capacity_bytes
                previous_space = current_space
            transitions = changes.observe(category, reports, rows, epoch)
            seq = await asyncio.to_thread(module.store.run, history.save, uuid4().hex, category, reports, rows, authorize, transitions, baselines)
            module.bus.publish("system", seq)
            module.changed.set()
            if deadlines.get(category) is reservation:
                deadlines[category] = epoch, time.monotonic() + interval
        except Exception as exc:
            changes.last.pop(selected, None)
            if selected == "storage":
                previous_space.clear()
            logging.getLogger(__name__).warning("System inventory %s: %s", selected, type(exc).__name__)
            if selected is None:
                await asyncio.sleep(2)


def publish_loss(db, item, lost, elapsed, authorize, source="space_drop"):
    from marvin.core.observations import Observation, enqueue

    authorize()
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    event = item.model_dump(mode="json")
    event.update(
        kind="system.free_space_drop",
        transition="point",
        source_event_id=history.opaque(source, item.source_event_id),
    )
    event["facts"].update(lost_bytes=lost, interval_seconds=elapsed)
    enqueue(db, Observation.model_validate(event))
    authorize()
