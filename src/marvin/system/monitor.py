"""One System-owned sampling worker. Local counters survive the control centre closing."""

import asyncio
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from marvin.core.observations import Observation, enqueue
import logging
import os
import time

import psutil

from .telemetry import Telemetry

LOG = logging.getLogger(__name__)


def process_sample(previous, elapsed):
    """Match both end points by PID and creation time, including on PID reuse."""
    current, rows = {}, {}
    cores = max(1, psutil.cpu_count() or 1)
    for process in psutil.process_iter():
        try:
            # process_iter caches Process objects; Windows can reuse their PID.
            if not process.is_running():
                continue
            with process.oneshot():
                born, name = process.create_time(), process.name()
                cpu = process.cpu_times()
                ram = process.memory_info().rss
                try:
                    io = process.io_counters()
                    transferred = io.read_bytes + io.write_bytes
                except (psutil.Error, AttributeError, OSError):
                    transferred = None
            if not process.is_running():
                continue
        except (psutil.Error, OSError):
            continue
        key = (process.pid, born)
        total = cpu.user + cpu.system
        current[key] = (total, transferred, ram)
        old = previous.get(key)
        comparable = old is not None and 0 < elapsed < 30
        rows[key] = dict(
            pid=process.pid,
            born=born,
            name=name[:256],
            ram=ram,
            cpu=min(100.0, max(0.0, 100 * (total - old[0]) / (elapsed * cores)))
            if comparable
            else None,
            io=max(0.0, (transferred - old[1]) / elapsed)
            if comparable and transferred is not None and old[1] is not None
            else None,
            growth=(ram - old[2]) / elapsed if comparable else None,
        )
    return current, rows


def save_interval(db, minute, peaks, events, authorize):
    authorize()
    db.executemany(
        "INSERT OR REPLACE INTO process_minutes VALUES(?,?,?,?,?,?,?)",
        (
            (minute, r["pid"], r["born"], r["name"], r["cpu"], r["ram"], r["io"])
            for r in peaks
        ),
    )
    db.executemany(
        """INSERT INTO process_hours VALUES(?,?,?,?,?,?,?,?)
        ON CONFLICT(hour,pid,born) DO UPDATE SET
          cpu=max(coalesce(cpu,excluded.cpu),coalesce(excluded.cpu,cpu)),
          ram=max(ram,excluded.ram),io=max(coalesce(io,excluded.io),coalesce(excluded.io,io)),
          observed=max(observed,excluded.observed)""",
        (
            (
                minute // 60,
                r["pid"],
                r["born"],
                r["name"],
                r["cpu"],
                r["ram"],
                r["io"],
                minute * 60,
            )
            for r in peaks
        ),
    )
    db.execute("DELETE FROM process_hours WHERE hour < ?", (minute // 60 - 168,))
    db.executemany("INSERT INTO process_events VALUES(?,?,?,?,?)", events)
    db.executemany(
        "DELETE FROM monitor_episodes WHERE kind='system.process_growth' AND subject=?",
        (
            (sha256(f"memory_growth_mib_s{pid}:{born}".encode()).hexdigest(),)
            for _, pid, born, _, kind in events
            if kind == "ended"
        ),
    )
    db.execute("DELETE FROM process_minutes WHERE minute < ?", (minute - 1440,))
    db.execute(
        "DELETE FROM process_events WHERE rowid <= (SELECT rowid FROM process_events ORDER BY rowid DESC LIMIT 1 OFFSET 5000) OR observed < ?",
        (minute * 60 - 86400,),
    )
    authorize()


def record_episode(db, kind, subject, active, facts, authorize):
    authorize()
    saved = db.execute(
        "SELECT active FROM monitor_episodes WHERE kind=? AND subject=?",
        (kind, subject),
    ).fetchone()
    if active == bool(saved):
        return False
    if active:
        db.execute("INSERT INTO monitor_episodes VALUES(?,?,1)", (kind, subject))
    else:
        db.execute(
            "DELETE FROM monitor_episodes WHERE kind=? AND subject=?", (kind, subject)
        )
    at = datetime.now(UTC)
    position = int(at.timestamp() * 1_000_000)
    enqueue(
        db,
        Observation(
            schema_version=1,
            source_event_id=f"{subject}.{position}",
            kind=kind,
            subject_id=subject,
            position=position,
            observed_at=at,
            expires_at=at + timedelta(minutes=15),
            transition="entered" if active else "cleared",
            historical=False,
            facts=facts,
        ),
    )
    authorize()
    return True


class Monitor:
    def __init__(self, module):
        self.module = module
        self.sampler = None
        self.inventory_wake = asyncio.Event()
        self.inventory_deadlines = {}
        self.manual_category = None
        self.idle_seconds = None
        self.fullscreen = False
        self.inspecting = None
        self.focus_until = 0.0
        self.network_epoch = None
        self.cpu_sensor = None
        self.connections = None
        self.worker = self.task = self.inventory_task = None
        self.wake = asyncio.Event()
        self.want_dashboard = self.want_processes = self.sampled = self.last_process = (
            0.0
        )
        self.period = 60
        self.hardware = {}
        self.rows = {}
        self.counters = {}
        self.events = deque(maxlen=1024)
        self.peaks = {}
        self.minute = None
        self.process_epoch = None
        self.settings = {}
        self.stopped = True
        self.thresholds = {}

    def start(self):
        if self.task:
            return
        self.settings = self.module.store.run(
            lambda db: dict(db.execute("SELECT category,enabled FROM monitor_settings"))
        )
        self.worker = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="system-monitor"
        )
        self.stopped = False
        self.task = asyncio.create_task(self.run())
        if os.name == "nt":
            from .slow_monitor import run

            self.inventory_task = asyncio.create_task(run(self))

    async def work(self, fn, *args):
        return await asyncio.get_running_loop().run_in_executor(self.worker, fn, *args)

    async def stop(self):
        self.stopped = True
        self.wake.set()
        if self.inventory_task:
            self.inventory_task.cancel()
            await asyncio.gather(self.inventory_task, return_exceptions=True)
            self.inventory_task = None
        if self.task:
            await self.task
            self.task = None
        if self.sampler:
            await self.work(self.sampler.close)
            self.sampler = None
        if self.worker:
            self.worker.shutdown()
            self.worker = None
        self.hardware = {}
        self.connections = None
        self.cpu_sensor = None
        self.inventory_deadlines.clear()
        self.idle_seconds = self.inspecting = None
        self.fullscreen = False
        self.sampled = self.want_dashboard = self.want_processes = self.focus_until = 0.0
        self.reset_processes()

    def reset_processes(self):
        self.rows, self.counters = {}, {}
        self.peaks.clear()
        self.events.clear()
        self.minute = self.process_epoch = None
        self.last_process = 0.0

    def permission(self, grant, *others):
        try:
            return self.module.probe.access.generation(grant, *others)
        except ValueError:
            return None

    def observe_page(self, category):
        if category != self.inspecting or time.monotonic() >= self.focus_until:
            self.inventory_wake.set()
            self.wake.set()
        self.inspecting = category
        self.focus_until = time.monotonic() + 8

    def reading(self):
        """Project the same observation for both readers, without waking either sampler."""
        data = dict(self.hardware)
        if not self.settings.get("disks", True):
            data.update(diskReadReason="disabled", diskWriteReason="disabled")
            for key in ("disks", "disksMeasuredAt", "diskRead", "diskWrite"):
                data.pop(key, None)
        if not self.settings.get("temperatures", True):
            data.update(cpuTemp=None, gpuTemp=None, cpuTempMeasuredAt=None, cpuTempReason="disabled", gpuTempReason="disabled")
        elif self.cpu_sensor and self.permission("system_inventory") == self.cpu_sensor[0]:
            _, sensor = self.cpu_sensor
            data.update(sensor)
        at = data.get("cpuTempMeasuredAt")
        if at is not None and not 0 <= time.time() - at < 45:
            data.update(cpuTemp=None, cpuTempReason="stale")
        if data.get("measuredAt") is not None:
            data["sampleStale"] = not 0 <= time.time() - data["measuredAt"] <= 8
        return data

    @property
    def busy(self):
        return self.fullscreen or (self.hardware.get("cpu") or 0) > 85 or (self.hardware.get("gpu") or 0) > 85

    def dashboard(self, period):
        self.period = period
        now = time.monotonic()
        if now >= self.want_dashboard:
            self.wake.set()
            self.inventory_wake.set()
        self.want_dashboard = now + 5
        result = self.reading()
        apps = self.module.lifecycle.snapshots.get("applications")
        if apps and self.permission("system_app_inventory") == apps.epoch:
            result["applicationRevision"] = apps.identifier
        if self.network_epoch is None or self.network_epoch != self.permission("system_network") or not self.settings.get("network", True):
            result.pop("interfaces", None)
            result.pop("netRx", None)
            result.pop("netTx", None)
        return result

    async def run(self):
        self.sampler = await self.work(Telemetry)
        resource_interval = 0.0
        while not self.stopped:
            self.wake.clear()
            now = time.monotonic()
            next_wake = now + 5
            try:
                allowed = self.permission("system_inventory") is not None
                foreground = now < self.want_dashboard
                if allowed and os.name == "nt":
                    # Reuse the local Windows hint. No process enumeration or disk probe.
                    from .scan_admission import activity
                    try:
                        self.idle_seconds, self.fullscreen = await self.work(activity)
                    except OSError:
                        self.idle_seconds, self.fullscreen = None, False
                else:
                    self.idle_seconds, self.fullscreen = None, False
                if self.settings.get("resources", True) and (allowed or foreground):
                    # The table may wake this loop between two resource samples.
                    if foreground and not self.busy:
                        resource_interval = 1.5
                    if not self.hardware or now >= self.sampled + resource_interval:
                        net_epoch = self.permission("system_network") if self.settings.get("network", True) else None
                        if net_epoch != self.network_epoch:
                            await self.work(self.sampler.reset_network)
                        self.network_epoch = net_epoch
                        self.hardware = await self.work(
                            self.sampler.sample,
                            self.period,
                            self.settings.get("gpu", True),
                            self.settings.get("temperatures", True),
                            net_epoch is not None,
                            self.settings.get("disks", True),
                        )
                        self.sampled = now
                        resource_interval = 5 if self.busy else 1.5 if foreground else 3
                        if allowed:
                            for key, name, high, low in (
                                ("cpu", "cpu_percent", 90, 75),
                                ("ram", "ram_percent", 95, 85),
                            ):
                                await self.threshold(
                                    name,
                                    self.hardware.get(key),
                                    high,
                                    low,
                                    "system_inventory",
                                )
                            maximum = self.hardware.get("gpuSlowdown")
                            if maximum:
                                await self.threshold(
                                    "gpu_temperature_c",
                                    self.hardware.get("gpuTemp"),
                                    maximum,
                                    maximum - 6,
                                    "system_inventory",
                                )
                    next_wake = self.sampled + resource_interval
                elif self.hardware:
                    self.hardware = {}
                    await self.work(self.sampler.close)
                network_epoch = self.permission("system_inventory", "system_network")
                if os.name == "nt" and allowed and network_epoch is not None and self.settings.get("network", True):
                    focused = self.inspecting == "connections" and now < self.focus_until
                    delay = (5 if self.busy else 3) if focused else 45
                    if not self.connections or self.connections[0] != network_epoch or now - self.connections[1] >= delay:
                        from .live_connections import sample
                        page = await self.work(sample)
                        if self.permission("system_inventory", "system_network") == network_epoch:
                            self.connections = network_epoch, now, page
                else:
                    self.connections = None
                epoch = self.permission("system_app_inventory")
                if self.process_epoch != epoch or not self.settings.get(
                    "processes", True
                ):
                    self.reset_processes()
                if epoch is not None and self.settings.get("processes", True):
                    self.process_epoch = epoch
                    interval = 1.5 if now < self.want_processes else 10 if self.busy else 6
                    if not self.last_process or now >= self.last_process + interval:
                        await self.sample_processes(now, epoch)
                    next_wake = min(next_wake, self.last_process + interval)
                # File analysis retains its own admission checks while pending.
                if hasattr(self.module, "files"):
                    await self.work(self.module.files.analysis.observe_load, self.hardware)
            except Exception as exc:
                LOG.warning("System monitor: %s", type(exc).__name__)
            if not self.stopped:
                with suppress(TimeoutError):
                    await asyncio.wait_for(self.wake.wait(), max(0, next_wake - time.monotonic()))
        if (
            self.process_epoch is not None
            and self.permission("system_app_inventory") == self.process_epoch
        ):
            await self.flush()

    async def threshold(
        self, name, value, high, low, grant, *, application=None, identity=None
    ):
        now = time.monotonic()
        subject = sha256((name + (identity or "")).encode()).hexdigest()
        epoch = self.permission(grant)
        if value is None or high is None or epoch is None:
            self.thresholds.pop(subject, None)
            return
        above = value >= high
        if not above and value > low:
            self.thresholds.pop(subject, None)
            return
        prev, started, sampled, published, previous_epoch = self.thresholds.get(
            subject, (None, now, now, False, epoch)
        )
        if prev != above or now - sampled > 15 or previous_epoch != epoch:
            started, published = now, False
        elapsed = now - started
        if not published and elapsed >= 30:
            kind = "system.process_growth" if application else "system.resource_alert"
            facts = dict(
                metric=name,
                value=float(value),
                threshold=float(high if above else low),
                duration_seconds=elapsed,
                application=application,
            )

            def authorize():
                self.module.probe.access.require(grant, epoch)

            if await self.work(
                self.module.store.run,
                record_episode,
                kind,
                subject,
                above,
                facts,
                authorize,
            ):
                self.module.changed.set()
            published = True
        self.thresholds[subject] = above, started, now, published, epoch

    async def flush(self):
        if not self.peaks and not self.events:
            return
        epoch = self.process_epoch

        def authorize():
            self.module.probe.access.require("system_app_inventory", epoch)

        await self.work(
            self.module.store.run,
            save_interval,
            self.minute,
            tuple(self.peaks.values()),
            tuple(self.events),
            authorize,
        )
        self.peaks.clear()
        self.events.clear()

    async def sample_processes(self, now, epoch):
        if self.minute is not None and self.minute != int(time.time() // 60):
            await self.flush()
        self.minute = int(time.time() // 60)
        counters, rows = await self.work(
            process_sample, self.counters, now - self.last_process
        )
        gpu = {}
        if (
            self.settings.get("gpu", True)
            and self.permission("system_inventory") is not None
            and self.sampler
        ):
            gpu = await self.work(self.sampler.process_gpu, now - self.last_process)
        self.module.probe.access.require("system_app_inventory", epoch)
        for (pid, born), row in rows.items():
            observation = gpu.get(pid)
            row["gpu"] = (
                observation[1] if observation and observation[0] >= born else None
            )
        if self.last_process:
            for keys, source, kind in (
                (rows.keys() - self.rows.keys(), rows, "started"),
                (self.rows.keys() - rows.keys(), self.rows, "ended"),
            ):
                if kind == "ended":
                    # Preserve the last observation of short-lived applications too.
                    for key in keys:
                        if key in self.peaks or len(self.peaks) < 1024:
                            self.remember_peak(key, source[key])
                self.events.extend(
                    (time.time(), *k, source[k]["name"], kind) for k in keys
                )
        self.counters, self.rows = counters, rows
        self.last_process = now
        for row in rows.values():
            identity = f"{row['pid']}:{row['born']}"
            subject = sha256(("memory_growth_mib_s" + identity).encode()).hexdigest()
            growth = row.get("growth")
            if growth is not None and (
                growth >= 16 * 1048576 or subject in self.thresholds
            ):
                await self.threshold(
                    "memory_growth_mib_s",
                    growth / 1048576,
                    16,
                    2,
                    "system_app_inventory",
                    application=row["name"],
                    identity=identity,
                )
        self.thresholds = {k: v for k, v in self.thresholds.items() if now - v[2] <= 60}
        for metric in ("cpu", "ram", "io"):
            for row in sorted(
                rows.values(), key=lambda r: r[metric] or 0, reverse=True
            )[:6]:
                key = (row["pid"], row["born"])
                self.remember_peak(key, row)

    def remember_peak(self, key, row):
        old = self.peaks.get(key)
        if old is None:
            self.peaks[key] = dict(row)
        else:
            for metric in ("cpu", "ram", "io"):
                if row[metric] is not None and (old[metric] is None or old[metric] < row[metric]):
                    old[metric] = row[metric]

    def process_metrics(self, pid, ticks):
        # The Windows lifecycle identity stays native and exact for every action.
        if (
            not ticks
            or pid is None
            or self.process_epoch is None
            or self.process_epoch != self.permission("system_app_inventory")
            or not self.settings.get("processes", True)
        ):
            return {}
        born = (int(ticks) - 116444736000000000) / 10000000
        # psutil converts FILETIME to a float before subtracting the Unix epoch.
        row = self.rows.get((pid, born)) or self.rows.get(
            (pid, int(ticks) / 10000000 - 11644473600)
        )
        return (
            dict(
                cpu=row["cpu"],
                io=row["io"],
                gpu=row.get("gpu")
                if self.permission("system_inventory") is not None
                else None,
                memory_bytes=row["ram"],
            )
            if row
            else {}
        )

    async def history(self, period, query):
        epoch = self.module.probe.access.require("system_app_inventory")
        cutoff = time.time() - period

        def read(db):
            hourly = period > 86400
            source, observed = (
                ("process_hours", "observed")
                if hourly
                else ("process_minutes", "minute*60")
            )
            bounds, bucket = ("hour", 3600) if hourly else ("minute", 60)
            peaks = db.execute(
                f"""SELECT name,pid,born,max(cpu) AS cpu,max(ram) AS ram,
                       max(io) AS io,max({observed}) AS observed FROM {source}
                       WHERE {bounds}>=? AND instr(lower(name),lower(?))>0 GROUP BY name,pid,born
                       ORDER BY cpu DESC,ram DESC LIMIT 20""",
                (int(cutoff // bucket), query),
            )
            events = db.execute(
                """SELECT * FROM process_events WHERE observed>=? AND
                       instr(lower(name),lower(?))>0 ORDER BY rowid DESC LIMIT 20""",
                (cutoff, query),
            )
            return dict(
                peaks=[dict(r) for r in peaks], events=[dict(r) for r in events]
            )

        result = await self.work(self.module.store.run, read)
        self.module.probe.access.require("system_app_inventory", epoch)
        if self.process_epoch == epoch and self.minute is not None:
            combined = {(r["pid"], r["born"]): r for r in result["peaks"]}
            for key, peak in self.peaks.items():
                if query.casefold() not in peak["name"].casefold():
                    continue
                old = combined.setdefault(
                    key,
                    dict(
                        pid=key[0],
                        born=key[1],
                        name=peak["name"],
                        cpu=None,
                        ram=0,
                        io=None,
                    ),
                )
                old["observed"] = self.minute * 60
                for metric in ("cpu", "ram", "io"):
                    if peak[metric] is not None and (
                        old[metric] is None or peak[metric] > old[metric]
                    ):
                        old[metric] = peak[metric]
            result["peaks"] = sorted(
                combined.values(), key=lambda r: (r["cpu"] or 0, r["ram"]), reverse=True
            )[:20]
            recent = [
                dict(observed=at, pid=pid, born=born, name=name, kind=kind)
                for at, pid, born, name, kind in reversed(self.events)
                if at >= cutoff and query.casefold() in name.casefold()
            ]
            result["events"] = (recent + result["events"])[:20]
        return result

    def configure(self, category, enabled):
        self.module.store.run(
            lambda db: db.execute(
                "INSERT OR REPLACE INTO monitor_settings VALUES(?,?)",
                (category, enabled),
            )
        )
        self.settings[category] = enabled
        if enabled and category in {"resources", "disks", "temperatures", "gpu", "network"}:
            self.sampled = 0.0
        if category == "temperatures" and not enabled:
            self.cpu_sensor = None
        self.inventory_wake.set()
        self.wake.set()
