"""Slow Windows providers share one lane, independent of the resource sampler."""

import asyncio
import time
import logging
from uuid import uuid4

from . import history
from .collect import collect
from .sources import SOURCES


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


async def run(monitor):
    module = monitor.module
    last_apps = None
    next_services = next_volumes = next_apps = 0.0
    volume_samples = {}
    while not monitor.stopped:
        try:
            now = time.monotonic()
            busy = (monitor.hardware.get("cpu") or 0) > 85
            inventory = monitor.permission("system_inventory")
            if inventory is not None:

                def authorize():
                    if monitor.stopped:
                        raise ValueError("unavailable")
                    module.probe.access.require("system_inventory", inventory)

                if now >= next_services and monitor.settings.get("services", True):
                    next_services = now + (60 if busy else 45)
                    (src,) = SOURCES["services"]
                    report, rows = await collect(src, {})
                    if monitor.settings.get("services", True):
                        seq = await asyncio.to_thread(
                            module.store.run,
                            history.save,
                            uuid4().hex,
                            "services",
                            [report],
                            rows,
                            authorize,
                        )
                        module.bus.publish("system", seq)
                if now >= next_volumes and monitor.settings.get("disks", True):
                    next_volumes = now + 60
                    src = next(s for s in SOURCES["storage"] if s.key == "volumes")
                    _, rows = await collect(src, {})
                    authorize()
                    for row in rows:
                        item = history.evidence(row)
                        if (
                            not item
                            or row.volume_role not in ("system", "user")
                            or not monitor.settings.get("disks", True)
                        ):
                            continue
                        await asyncio.to_thread(
                            module.store.run, publish_space, item, authorize
                        )
                        key = item.subject_id
                        free = item.facts["free_bytes"]
                        previous = volume_samples.get(key)
                        if (
                            previous
                            and previous[0] == inventory
                            and 0 < now - previous[1] <= 180
                        ):
                            loss = previous[2] - free
                            threshold = max(
                                2 * 1024**3, int(0.05 * item.facts["capacity_bytes"])
                            )
                            if loss >= threshold:
                                await asyncio.to_thread(
                                    module.store.run,
                                    publish_loss,
                                    item,
                                    loss,
                                    now - previous[1],
                                    authorize,
                                )
                        volume_samples[key] = (inventory, now, free)
                    module.changed.set()
            else:
                volume_samples.clear()
            epoch = monitor.permission("system_app_inventory")
            if (
                epoch is not None
                and monitor.settings.get("applications", True)
                and now >= next_apps
            ):
                next_apps = now + (60 if busy else 30)
                stamp = (epoch, await asyncio.to_thread(application_stamp))
                snap = module.lifecycle.snapshots.get("applications")
                if monitor.stopped or not monitor.settings.get("applications", True) or monitor.permission("system_app_inventory") != epoch:
                    continue
                if stamp != last_apps or not snap or now - snap.collected > 240:
                    await module.lifecycle.refresh("applications")
                    last_apps = stamp
        except Exception as exc:
            logging.getLogger(__name__).warning(
                "System background inventory: %s", type(exc).__name__
            )
        await asyncio.sleep(5)


def publish_space(db, item, authorize):
    from marvin.core.observations import Observation, enqueue

    authorize()
    db.execute("BEGIN IMMEDIATE")
    enqueue(db, Observation.model_validate(item.model_dump(mode="json")))
    authorize()


def publish_loss(db, item, lost, elapsed, authorize):
    from marvin.core.observations import Observation, enqueue

    authorize()
    db.execute("BEGIN IMMEDIATE")
    event = item.model_dump(mode="json")
    event.update(
        kind="system.free_space_drop",
        transition="point",
        source_event_id=history.opaque("space_drop", item.source_event_id),
    )
    event["facts"].update(lost_bytes=lost, interval_seconds=elapsed)
    enqueue(db, Observation.model_validate(event))
    authorize()
