import asyncio
import json
import os
import sys
import time
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from marvin.core.jobs import Jobs
from marvin.core.modules import EventBus, Registry
from marvin.core.storage import Store
from marvin.mcp.access import LocalAccess
from marvin.mcp.gateway import Gateway
from marvin.system import history
from marvin.system.collect import read_lines
from marvin.system.contracts import Disk, Event, EventFilter, Hardware, SourceReport
from marvin.system.sources import SOURCES


class Diagnostics(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.profile = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.stores = {
            key: Store(self.profile, key) for key in ("core", "system", "edgpt")
        }
        for store in self.stores.values():
            self.addCleanup(store.close)
        self.access = LocalAccess()
        probe = SimpleNamespace(
            access=self.access, check=self.access.require, window=SimpleNamespace()
        )
        self.jobs = Jobs(self.stores, self.profile)
        self.registry = Registry(self.stores, EventBus(), self.access, self.jobs, probe)
        self.system = self.registry.modules["system"]
        self.gateway = Gateway("system-test", probe=probe)
        self.registry.register_tools(self.gateway)
        await self.registry.change("system", True)
        self.access.configure(
            {"jobs", "system_inventory", "system_network", "system_event_metadata"}
        )
        await self.jobs.start()
        self.addAsyncCleanup(self.jobs.stop)
        self.addAsyncCleanup(self.system.stop)

    async def test_sensor_contract_and_failure_reasons(self):
        from marvin.system import sensor_client, sensor_package
        from marvin.system.collect import collect

        for version in (None, "2.1.0", "2.1.0.0", "2.2.0", "2.2.0.0"):
            self.assertTrue(sensor_package.pawn_compatible(version))
        for version in ("2.0.1.0", "2.0.1", "2.3.0", "unknown"):
            with patch.object(sensor_package, "pawn_version", return_value=version), \
                 patch.object(sensor_package.SensorPackage, "allowed", return_value=False):
                package = self.system.sensor_package
                self.assertFalse((await package.command("status"))["driverCompatible"])
                with self.assertRaisesRegex(ValueError, "permission_denied"):
                    await package.command("install")

        stamp = datetime.now(UTC) - timedelta(seconds=2)
        page = dict(protocol=1, pid=13, observed_at=stamp.isoformat(), rows=[])
        def validate(**changes):
            return sensor_client.validate_snapshot(json.dumps(page | changes).encode(), 13)
        self.assertEqual(validate(), page)
        self.assertIsNone(validate(pid=12))
        for delta in (-10, 15):
            self.assertIsNone(validate(observed_at=(stamp + timedelta(seconds=delta)).isoformat()))
        with self.assertRaisesRegex(ValueError, "component_incompatible"):
            validate(protocol=2)
        with self.assertRaisesRegex(ValueError, "size_limit"):
            validate(rows=[{}]*193)
        with self.assertRaisesRegex(ValueError, "invalid_source_data"):
            validate(observed_at=stamp.replace(tzinfo=None).isoformat())
        for reason in ("component_missing", "component_incompatible", "access_denied",
                       "driver_unavailable", "no_sensor", "timeout"):
            with patch("marvin.system.collect.sys", SimpleNamespace(platform="win32")), \
                 patch.object(sensor_client, "observe", return_value=page | dict(issue=reason)):
                report, rows = await collect(SOURCES["temperatures"][1], {})
                self.assertEqual(report.observed_at, stamp)
                self.assertEqual(rows, [])
                self.assertEqual(report.unavailable_fields[0].reason, reason)

    async def test_load_source_time(self):
        monitor = self.system.monitor
        await monitor.stop()
        tool = next(t for t in await self.gateway.list_tools() if t.name == "system_get_current_load")
        schemas = Path(__file__).with_name("system-tools.json")
        if not schemas.is_file():
            schemas = Path(__file__).parents[1] / "docs/integration/system-tools.json"
        published = json.loads(schemas.read_text(encoding="utf8"))
        self.assertEqual(tool.description, published["tools"][tool.name]["description"])
        self.assertEqual(tool.outputSchema, published["tools"][tool.name]["outputSchema"])
        for age in (0, 120, None):
            stamp = time.time() - age if age is not None else None
            monitor.hardware = dict(measuredAt=stamp, cpu=0, ram=40) if stamp else {}
            # Two real calls may fall on the same Windows clock tick. Advance only
            # the envelope clock and require both exact values on the wire.
            generated = [(datetime.now(UTC) + timedelta(seconds=i)).isoformat() for i in (1, 2)]
            with patch("marvin.mcp.results.now", side_effect=generated):
                first, second = [(await self.gateway.call_tool("system_get_current_load", {}))[1]
                                 for _ in range(2)]
            self.assertEqual([first["meta"]["generated_at"], second["meta"]["generated_at"]], generated)
            for response in (first, second):
                meta = response["meta"]
                self.assertEqual(response["data"]["measuredAt"], monitor.dashboard(60).get("measuredAt"))
                self.assertEqual(meta["source_time"], meta["observed_at"])
                if stamp:
                    self.assertEqual(meta["observed_at"], datetime.fromtimestamp(stamp, UTC).isoformat())
                    self.assertNotIn("source_time_unavailable", meta["limitations"])
                    self.assertEqual("sample:stale" in meta["limitations"], age == 120)
                else:
                    self.assertIsNone(meta["observed_at"])
                    self.assertIn("source_time_unavailable", meta["limitations"])
                self.assertEqual(meta["completeness"], "partial")
                self.assertIn("cpuTemp:not_reported", meta["limitations"])
        self.access.set_grant("system_inventory", False)
        denied = await self.gateway.call_tool("system_get_current_load", {})
        self.assertTrue(denied.isError)

    async def test_adaptive_sampler_and_passive_reads(self):
        from marvin.system import monitor as sampling, scan_admission
        from marvin.system.telemetry import Telemetry

        monitor = self.system.monitor
        await monitor.stop()
        monitor.settings.update(processes=False, network=False, disks=False, gpu=False)
        monitor.stopped = False
        # Keep the simulated deadlines ahead of the live sampler, but on an
        # exact half-second grid even when the clock crosses a power of two.
        start = int(time.monotonic()) + 100
        tick = [0.]
        clock = SimpleNamespace(monotonic=lambda: start + tick[0], time=time.time)
        samples = []
        def sample(*args):
            samples.append(tick[0])
            return dict(measuredAt=time.time(), cpu=1, gpu=95 if tick[0] == 14 else 5, ram=40)
        async def advance(waiter, timeout):
            waiter.close()
            tick[0] += timeout
            if tick[0] >= 19:
                monitor.stopped = True
        def activity():
            return 0, 9 <= tick[0] < 14
        with patch.object(sampling, "time", clock), patch.object(sampling, "os", SimpleNamespace(name="nt")), \
             patch.object(scan_admission, "activity", activity), patch.object(Telemetry, "sample", sample), \
             patch.object(sampling, "asyncio", SimpleNamespace(wait_for=advance, get_running_loop=asyncio.get_running_loop)):
            monitor.dashboard(60)
            await monitor.run()
            self.assertEqual(samples, [0, 1.5, 3, 4.5, 6, 9, 14])
            self.assertEqual(tick[0], 19)
            monitor.wake.clear()
            previous = monitor.hardware["measuredAt"]
            monitor.dashboard(60)
            self.assertTrue(monitor.wake.is_set())
            monitor.wake.clear()
        for _ in range(2):
            reading = (await self.gateway.call_tool("system_get_current_load", {}))[1]
            self.assertEqual(reading["data"]["measuredAt"], previous)
            self.assertFalse(monitor.wake.is_set())

    async def test_active_process_table_has_independent_deadlines(self):
        from marvin.system import monitor as sampling, scan_admission
        from marvin.system.telemetry import Telemetry

        monitor = self.system.monitor
        await monitor.stop()
        self.access.set_grant("system_app_inventory", True)
        monitor.settings.update(network=False, disks=False, temperatures=False, processes=True)
        for mode in ("fullscreen", "cpu", "gpu", "background"):
            with self.subTest(mode=mode):
                tick = [0.]
                clock = SimpleNamespace(monotonic=lambda: 100 + tick[0], time=time.time)
                metrics, processes = [], []
                def sample(*args):
                    metrics.append(tick[0])
                    return dict(measuredAt=time.time(), ram=40, cpu=90 if mode == "cpu" else 1,
                                gpu=95 if mode == "gpu" else 5)
                def process_sample(*args):
                    processes.append(tick[0])
                    if mode == "background":
                        tick[0] += .125  # Work consumes part of the interval.
                    return {}, {}
                async def advance(waiter, timeout):
                    waiter.close()
                    self.assertGreater(timeout, 0)
                    tick[0] += timeout
                    if tick[0] >= 15:
                        monitor.stopped = True

                monitor.stopped = False
                monitor.want_processes = 120
                monitor.want_dashboard = 0 if mode == "background" else 120
                with patch.object(sampling, "time", clock), patch.object(sampling, "os", SimpleNamespace(name="nt")), \
                     patch.object(scan_admission, "activity", return_value=(0, mode == "fullscreen")), \
                     patch.object(Telemetry, "sample", sample), patch.object(sampling, "process_sample", process_sample), \
                     patch.object(sampling, "asyncio", SimpleNamespace(wait_for=advance, get_running_loop=asyncio.get_running_loop)):
                    await monitor.run()
                await monitor.stop()
                self.assertEqual(metrics, [0, 3, 6, 9, 12] if mode == "background" else [0, 5, 10])
                self.assertEqual(processes, [1.5 * n for n in range(10)])

    async def test_background_inventory_defers_and_shares_with_jobs(self):
        from marvin.system import slow_monitor
        monitor = self.system.monitor
        await monitor.stop()
        monitor.settings["applications"] = False
        monitor.stopped = False
        monitor.idle_seconds = 0
        monitor.fullscreen = True
        visits, manual = [], []
        async def collect(src, options):
            visits.append(src.key)
            return SourceReport(source=src.key, coverage="Windows", observed_at=datetime.now(UTC),
                                rows=1, issues=[]), [Hardware(kind="os", name="Windows",
                                observed_at=datetime.now(UTC), source=src.key)]
        async def collect_manual(src, options):
            result = await collect(src, options)
            manual.append(visits.pop())
            return result
        phases = []
        async def advance():
            phases.append(1)
            if len(phases) == 1:
                monitor.fullscreen = False
            elif len(phases) == 2:
                monitor.idle_seconds = 61
            elif len(phases) == 3:
                monitor.observe_page("hardware")
            else:
                monitor.stopped = True
        with patch.object(slow_monitor, "INTERVALS", {"hardware": 1800}), \
             patch.object(slow_monitor, "inventory_stamp", return_value=(1,)) as stamp, \
             patch.object(slow_monitor, "collect", collect), patch.object(monitor.inventory_wake, "wait", advance), \
             patch("marvin.system.module.collect", collect_manual):
            job = await self.system.submit("hardware", "a4", None)
            self.assertEqual((await self.finish(job))["state"], "succeeded")
            await asyncio.wait_for(slow_monitor.run(monitor), 5)
            self.assertEqual(manual, [src.key for src in SOURCES["hardware"]])
            self.assertEqual(visits, [])
            self.assertEqual(stamp.call_count, 1)
            # Changing the permission generation invalidates a fresh static snapshot.
            monitor.stopped = False
            monitor.idle_seconds = 0
            monitor.observe_page("hardware")
            self.access.set_grant("system_inventory", False)
            self.access.set_grant("system_inventory", True)
            await asyncio.wait_for(slow_monitor.run(monitor), 5)
            self.assertEqual(visits, manual)

            # A due background refresh already inside its first source loses
            # the reservation to a new explicit Job. Only the Job may publish.
            monitor.stopped = False
            monitor.inventory_deadlines.clear()
            visits.clear()
            async def overlap(src, options):
                job = await self.system.submit("hardware", "a4-again", None)
                self.assertEqual((await self.finish(job))["state"], "succeeded")
                return await collect(src, options)
            with patch.object(slow_monitor, "collect", overlap):
                await asyncio.wait_for(slow_monitor.run(monitor), 10)
            self.assertEqual(visits, ["os"])
            self.assertEqual(len(manual), 2 * len(SOURCES["hardware"]))

    def test_graphics_identity_lives_only_as_long_as_handle(self):
        from marvin.system.telemetry import Telemetry
        from unittest.mock import Mock

        gpu = Mock()
        gpu.nvmlDeviceGetName.side_effect = ["First", "Second"]
        gpu.nvmlDeviceGetUtilizationRates.side_effect = [SimpleNamespace(gpu=n) for n in (10, 55, 80)]
        gpu.nvmlDeviceGetMemoryInfo.return_value = None
        sampler = Telemetry()
        with patch("marvin.system.telemetry.nv", gpu):
            def read(enabled=True):
                return sampler.sample(60, graphics=enabled, thermal=False, disks=False)
            first, second = read(), read()
            self.assertEqual([first["gpu"], second["gpu"]], [10, 55])
            self.assertEqual([first["gpuName"], second["gpuName"]], ["First", "First"])
            self.assertFalse(read(False)["gpuName"])
            sampler.close()
            self.assertEqual(read()["gpuName"], "Second")
            sampler.close()
            self.assertEqual(gpu.nvmlDeviceGetName.call_count, 2)

    async def test_temperature_schedule_changes_without_restarting(self):
        from marvin.system import slow_monitor
        monitor = self.system.monitor
        await monitor.stop()
        monitor.stopped = False
        monitor.settings["applications"] = False
        tick = [100.]
        clock = SimpleNamespace(monotonic=lambda: tick[0], time=time.time)
        visits = []
        async def sensor(src, options):
            visits.append(tick[0])
            at = datetime.now(UTC)
            return SourceReport(source="lhm", coverage="LHM", rows=1, observed_at=at, issues=[]), [
                Hardware(kind="sensor", name="Core (Tctl/Tdie)", source="lhm",
                         sensor_group="/amdcpu/0", observed_at=at,
                         metrics=[dict(name="temperature", unit="celsius", value=50)])]
        async def advance():
            tick[0] += 1
            if tick[0] == 111:
                monitor.want_dashboard = 150
            if tick[0] == 116:
                monitor.fullscreen = True
            if tick[0] > 130:
                monitor.stopped = True
        with patch.object(slow_monitor, "time", clock), patch.object(slow_monitor, "collect", sensor), \
             patch.object(slow_monitor, "INTERVALS", {"temperatures": 30}), \
             patch.object(monitor.inventory_wake, "wait", advance):
            await asyncio.wait_for(slow_monitor.run(monitor), 5)
        self.assertEqual(visits, [100, 110, 115, 130])

    async def test_game_interrupts_background_inventory_before_next_source(self):
        from marvin.system import slow_monitor
        monitor = self.system.monitor
        await monitor.stop()
        monitor.stopped = False
        monitor.idle_seconds = 61
        monitor.settings["applications"] = False
        visits = []
        async def collect(src, options):
            visits.append(src.key)
            monitor.fullscreen = True
            return SourceReport(source=src.key, coverage="Windows", observed_at=datetime.now(UTC),
                                rows=0, issues=["not_reported"]), []
        async def advance():
            monitor.stopped = True
        with patch.object(slow_monitor, "INTERVALS", {"hardware": 1800}), \
             patch.object(slow_monitor, "inventory_stamp", return_value=(1,)), \
             patch.object(slow_monitor, "collect", collect), patch.object(monitor.inventory_wake, "wait", advance), \
             patch.object(self.system.bus, "publish") as publish:
            await asyncio.wait_for(slow_monitor.run(monitor), 5)
            self.assertEqual(visits, ["os"])
            publish.assert_not_called()
            self.assertNotIn("hardware", monitor.inventory_deadlines)

    async def test_background_disks(self):
        from marvin.system.telemetry import Telemetry
        from marvin.system import slow_monitor
        monitor = self.system.monitor
        await monitor.stop()
        for key in ("network", "processes", "gpu", "temperatures", "applications"):
            monitor.configure(key, False)
        monitor.configure("disks", False)
        tick = [100.]
        # The monitor may already have sampled during asyncSetUp. Keep the
        # simulated intervals ahead of that observation across stop/start.
        origin = time.monotonic()
        clock = SimpleNamespace(monotonic=lambda: origin + tick[0], time=time.time)
        async def advance():
            tick[0] += 61
            if tick[0] == 283:
                volumes.assert_not_called()
                counters.assert_not_called()
                self.assertFalse(monitor.settings["disks"])
                monitor.configure("disks", True)
            elif tick[0] >= 344:
                monitor.stopped = True

        with patch("marvin.system.monitor.time", clock), patch("marvin.system.telemetry.time", clock), \
             patch.object(Telemetry, "disks", return_value=[]) as volumes, \
             patch("psutil.disk_io_counters", return_value=None) as counters, \
             patch.object(monitor.wake, "wait", advance), patch("marvin.system.monitor.os", SimpleNamespace(name="test")):
            monitor.start()  # reload saved settings, no dashboard requests
            await monitor.task
            self.assertTrue(monitor.settings["disks"])
            self.assertIsNotNone(monitor.hardware["cpu"])
            self.assertIsNotNone(monitor.hardware["ram"])
            volumes.assert_called_once()
            counters.assert_called_once()
            self.assertIn("disksMeasuredAt", monitor.hardware)
        monitor.configure("disks", False)
        monitor.stopped = False
        tick[0] = 100.
        async def storage(src, options):
            return SourceReport(source=src.key, coverage="Windows", observed_at=datetime.now(UTC),
                                rows=0, issues=["not_reported"]), []
        async def slow_tick():
            tick[0] += 61
            if tick[0] >= 283:
                collect.assert_not_called()
                monitor.configure("disks", True)
        def finish(*args):
            monitor.stopped = True
        with patch.object(slow_monitor, "INTERVALS", {"storage":60}), patch.object(slow_monitor, "time", clock), \
             patch.object(monitor.inventory_wake, "wait", slow_tick), patch.object(self.system.bus, "publish", finish), \
             patch.object(slow_monitor, "collect", side_effect=storage) as collect:
            await asyncio.wait_for(slow_monitor.run(monitor), 5)
            self.assertEqual(collect.await_count, len(SOURCES["storage"]))

    async def test_temperature_summary_across_pages(self):
        from marvin.core.ipc import SystemInspection
        from marvin.system.panel import inspect

        await self.system.monitor.stop()
        stamp = datetime.now(UTC)
        def sensor(name, value, group="/amdcpu/0", source="lhm"):
            return Hardware(kind="sensor", name=name, source=source, sensor_group=group,
                            observed_at=stamp, metrics=[dict(name="temperature", unit="celsius", value=value)])
        rows = [sensor("GPU", 40, None, "nvtemp")]
        rows.extend(sensor(f"Temperature #{i}", 42, "/lpc/board/0") for i in range(38))
        rows.extend([sensor("Core (Tctl/Tdie)", 58.875), sensor("CCD1 (Tdie)", 44.875)])
        self.system.store.run(history.save, "a"*32, "temperatures", [], rows, lambda: None)
        cmd = SystemInspection(op="system_inspection", panel_token="0"*64, key="1"*32,
                               category="temperatures")
        for offset, query in ((0, ""), (30, ""), (0, "CCD1")):
            result = await inspect(self.system, cmd.model_copy(update=dict(offset=offset, query=query)))
            self.assertLessEqual(len(result["items"]), 15)
            self.assertEqual(result["cpuReading"]["cpuTemp"], 58.875)
            self.assertEqual(result["gpuReading"]["gpuTemp"], 40)
            if query:
                self.assertEqual([item["name"] for item in result["items"]], ["CCD1 (Tdie)"])

    async def test_ryzen_temperature(self):
        from marvin.system import slow_monitor
        monitor = self.system.monitor
        await monitor.stop()
        monitor.stopped = False
        monitor.settings["applications"] = False
        stamp = datetime.now(UTC) - timedelta(seconds=6)
        monitor.hardware = dict(cpu=0, ram=45, measuredAt=time.time()-1, gpuTemp=50)
        def sensor(name, value, group="/amdcpu/0"):
            return Hardware(kind="sensor", name=name, source="lhm", sensor_group=group,
                            observed_at=stamp, metrics=[dict(name="temperature", unit="celsius", value=value)])
        rows = [sensor("CCD1 (Tdie)", 41), sensor("CPU Package", 60, "/mainboard/0"),
                sensor("Core (Tctl)", 58), sensor("Core (Tctl/Tdie)", 54)]
        async def collect(src, options):
            return SourceReport(source="lhm", coverage="LHM", rows=len(rows), observed_at=stamp,
                                issues=[] if rows else ["driver_unavailable"]), rows
        def finished(*args):
            monitor.stopped = True
        with patch.object(slow_monitor, "INTERVALS", {"temperatures":30}), \
             patch.object(slow_monitor, "collect", collect), patch.object(self.system.bus, "publish", finished):
            await slow_monitor.run(monitor)
            current = (await self.gateway.call_tool("system_get_current_load", {}))[1]
            self.assertEqual(current["data"]["cpuTemp"], 54)
            self.assertEqual(monitor.dashboard(60)["cpuTemp"], 54)
            with patch("marvin.system.monitor.time", SimpleNamespace(time=lambda: stamp.timestamp()+46)):
                self.assertIsNone(monitor.reading()["cpuTemp"])
                self.assertEqual(monitor.reading()["cpuTempReason"], "stale")
            self.assertEqual(monitor.dashboard(60)["cpuTempMeasuredAt"], stamp.timestamp())
            self.assertIn("cpuTemp:independent_at=" + stamp.isoformat(), current["meta"]["limitations"])
            snapshot = self.system.store.run(history.history, "temperatures", None, 1).items[0]
            self.assertEqual(snapshot.sources[0].observed_at,
                             datetime.fromtimestamp(monitor.hardware["measuredAt"], UTC))
            for remaining, reason in ((1, "no_sensor"), (0, "driver_unavailable")):
                del rows[remaining:]
                monitor.inventory_deadlines.pop("temperatures")  # next independent sensor fixture
                monitor.stopped = False
                await slow_monitor.run(monitor)
                current = (await self.gateway.call_tool("system_get_current_load", {}))[1]
                self.assertIsNone(current["data"]["cpuTemp"])
                self.assertIn("cpuTemp:" + reason, current["meta"]["limitations"])
                self.assertEqual(current["data"]["gpuTemp"], 50)

    async def finish(self, identifier, timeout=6):
        async with asyncio.timeout(timeout):
            while (task := self.jobs.get(identifier, True))["state"] in (
                "running",
                "queued",
            ):
                await asyncio.sleep(0.03)
        return task

    async def test_panel_reads_existing_observation_without_job_and_honors_revocation(self):
        from marvin.core.ipc import SystemInspection
        from marvin.system.panel import inspect

        self.access.set_grant("jobs", False)
        identifier = "a" * 32
        row = Hardware(kind="cpu", source="processor", observed_at=datetime.now(UTC), name="CPU")
        self.system.store.run(history.save, identifier, "hardware", [], [row], lambda: None)
        cmd = SystemInspection(op="system_inspection", panel_token="0"*64, key="1"*32, category="hardware")
        page = await inspect(self.system, cmd)
        self.assertEqual((page["snapshot_id"], page["items"][0]["name"]), (identifier, "CPU"))
        same = cmd.model_copy(update={"known": identifier})
        self.assertTrue((await inspect(self.system, same))["unchanged"])
        failed = SourceReport(source="processor", coverage="Windows", observed_at=datetime.now(UTC),
                              rows=0, issues=["timeout"])
        self.system.store.run(history.save, "b"*32, "hardware", [failed], [], lambda: None)
        latest = await inspect(self.system, same)
        self.assertTrue(latest["stale"])
        self.assertEqual(latest["items"][0]["name"], "CPU")
        self.assertEqual(latest["failed_attempt"]["sources"][0]["issues"], ["timeout"])
        self.access.set_grant("system_inventory", False)
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            await inspect(self.system, same)

    async def test_connection_page_cannot_replay_previous_grant_session(self):
        from marvin.core.ipc import SystemInspection
        from marvin.system.panel import inspect

        cmd = SystemInspection(op="system_inspection", panel_token="0"*64, key="2"*32, category="connections")
        epoch = self.system.generation("connections")
        self.system.monitor.connections = (epoch, time.monotonic(), dict(snapshot_id="a"*32,
            items=[dict(name="TCP", pid=42, local_port=3080)]))
        self.assertEqual((await inspect(self.system, cmd))["items"][0]["local_port"], 3080)
        self.access.set_policy("read", "session")
        self.assertEqual((await inspect(self.system, cmd))["items"][0]["local_port"], 3080)
        self.access.set_grant("system_network", False)
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            await inspect(self.system, cmd)
        self.access.set_grant("system_network", True)
        self.assertFalse((await inspect(self.system, cmd))["items"])

    async def test_live_gateway_catalog_and_retries(self):
        catalog = {t.name: t for t in await self.gateway.list_tools()}
        for name in (
            "system_collect_snapshot",
            "system_get_snapshot",
            "system_list_snapshots",
            "system_get_observations",
        ):
            tool = catalog[name]
            for schema in (tool.inputSchema, tool.outputSchema):
                self.assertIsNotNone(schema)

                def check(node):
                    if isinstance(node, dict):
                        if "$ref" in node:
                            self.assertIn(node["$ref"].split("/")[-1], schema["$defs"])
                        for v in node.values():
                            check(v)
                    if isinstance(node, list):
                        for v in node:
                            check(v)

                check(schema)
        with patch("marvin.system.collect.sys.platform", "linux"):
            arguments = {"category": "gpu", "idempotency_key": "screen"}
            first = await self.gateway.call_tool("system_collect_snapshot", arguments)
            task = first[1]["data"]["task_id"]
            self.access.set_policy("read", "session")
            self.assertEqual(
                (await self.gateway.call_tool("system_collect_snapshot", arguments))[1][
                    "data"
                ]["task_id"],
                task,
            )
            self.assertEqual((await self.finish(task))["state"], "succeeded")
            page = await self.gateway.call_tool(
                "system_get_snapshot", {"category": "gpu", "snapshot_id": task}
            )
            self.assertEqual(page[1]["data"]["snapshot"]["status"], "unavailable")
            self.assertEqual(page[1]["data"]["items"], [])
            missing = page[1]["data"]["snapshot"]["sources"][-1]["unavailable_fields"]
            self.assertIsNone(missing[0]["value"])
            self.assertEqual(missing[0]["reason"], "unsupported")
            with self.assertRaisesRegex(ValueError, "conflict"):
                await self.system.submit("resources", "screen", None)
        self.access.set_grant("system_event_metadata", False)
        denied = await self.gateway.call_tool(
            "system_list_snapshots", {"category": "events"}
        )
        self.assertTrue(denied.isError)
        self.assertEqual(denied.structuredContent["code"], "permission_denied")

    async def test_cancellation_revoke_shutdown_and_storage_jobs(self):
        for action in ("cancel", "revoke", "disable", "shutdown"):
            with self.subTest(action=action):
                started, closed = asyncio.Event(), asyncio.Event()

                async def hanging(*args):
                    started.set()
                    try:
                        await asyncio.Future()
                    finally:
                        closed.set()

                with patch("marvin.system.module.collect", hanging):
                    task = await self.system.submit("resources", action, None)
                    await asyncio.wait_for(started.wait(), 4)
                    for kind in ("backup", "verify_storage"):
                        job = self.jobs.submit(kind, "mcp-" + kind + action)
                        self.jobs.wake.set()
                        self.assertEqual((await self.finish(job))["state"], "succeeded")
                    if action == "cancel":
                        self.jobs.cancel(task, True)
                    elif action == "revoke":
                        self.access.set_grant("system_inventory", False)
                    elif action == "disable":
                        await self.registry.change("system", False)
                    else:
                        await asyncio.wait_for(self.jobs.stop(), 3)
                    self.assertIn(
                        (await self.finish(task))["state"], ("cancelled", "failed")
                    )
                    self.assertTrue(closed.is_set())
                    self.assertFalse(
                        self.stores["system"]
                        .run(history.history, "resources", None, 20)
                        .items
                    )
                await self.registry.change("system", True)
                self.access.configure({"jobs", "system_inventory"})

    async def test_partial_sources_frozen_pages_and_evidence(self):
        at = datetime.now(UTC)

        async def storage(src, options):
            rows = (
                []
                if src.key != "volumes"
                else [
                    Disk(
                        kind="volume",
                        name=f"volume{i}",
                        device_id=f"id{i}",
                        source=src.key,
                        observed_at=at,
                        metrics=[
                            {"name": "free", "value": 1, "unit": "bytes"},
                            {"name": "capacity", "value": 100, "unit": "bytes"},
                        ],
                    )
                    for i in range(5)
                ]
            )
            return SourceReport(
                source=src.key,
                coverage=src.coverage,
                observed_at=at,
                rows=len(rows),
                issues=[] if rows else ["access_denied"],
            ), rows

        with patch("marvin.system.module.collect", storage):
            task = await self.system.submit("storage", "page", None)
            self.assertEqual((await self.finish(task))["state"], "succeeded")
        store = self.stores["system"]
        pg = store.run(history.page, task, "storage", 0, 2, "VOLUME")
        saved = self.system.dashboard_snapshot()
        self.assertEqual(saved["category"], "storage")
        self.assertEqual(datetime.fromisoformat(saved["completed_at"]), pg.snapshot.completed_at)
        self.assertEqual(pg.snapshot.status, "partial")
        self.assertEqual([r.name for r in pg.items], ["volume0", "volume1"])
        self.assertEqual(
            store.run(history.page, task, "storage", pg.next_offset, 2, "volume")
            .items[0]
            .name,
            "volume2",
        )
        obs = store.run(history.observations, task, "storage", 0, 10).items
        self.assertEqual(len(obs), 5)
        self.assertEqual(obs[0].expires_at, at + timedelta(minutes=15))
        self.assertEqual(obs[0].facts.free_bytes, 1)
        self.assertEqual(pg.items[0].observed_at, at)
        self.assertEqual(
            len(store.run(history.page, task, "storage", 0, 2, "%").items), 0
        )
        with self.assertRaisesRegex(ValueError, "source_unavailable"):
            store.run(history.page, task, "events", 0, 2, "")
        stream = asyncio.StreamReader()
        stream.feed_data(b'{"issue":"access_denied"}\n{"unknown":1}\n')
        stream.feed_eof()
        issues = set()
        await read_lines(stream, "event", [], issues)
        self.assertEqual(issues, {"invalid_source_data", "access_denied"})
        with self.assertRaises(ValueError):
            EventFilter(start=at - timedelta(days=12), end=at)

    async def test_migration_preserves_recovery_rows_and_backup(self):
        import pysqlite3
        from contextlib import closing
        from marvin.system.descriptor import SYSTEM_SCHEMA

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            with closing(pysqlite3.connect(path / "system.sqlite")) as db, db:
                for migration in SYSTEM_SCHEMA[1][:2]:
                    for statement in migration:
                        db.execute(statement)
                db.execute(f"PRAGMA application_id={SYSTEM_SCHEMA[0]}")
                db.execute("PRAGMA user_version=2")
                db.execute(
                    "INSERT INTO marker_recovery VALUES ('old','digest','slot',4)"
                )
            with closing(Store(path, "system")) as upgraded:
                self.assertEqual(
                    upgraded.db.execute(
                        "SELECT before_value FROM marker_recovery"
                    ).fetchone()[0],
                    4,
                )
                self.assertFalse(
                    upgraded.run(history.history, "events", None, 10).items
                )
            with closing(
                pysqlite3.connect(path / "backups/before-v2/system.sqlite")
            ) as backup:
                self.assertEqual(backup.execute("PRAGMA user_version").fetchone()[0], 2)

    async def test_independent_mcp_client_and_audit(self):
        from mcp.shared.memory import create_connected_server_and_client_session

        async with create_connected_server_and_client_session(self.gateway) as client:
            catalog = {tool.name: tool for tool in (await client.list_tools()).tools}
            self.assertIn("system_get_snapshot", catalog)
            reply = await client.call_tool(
                "system_list_snapshots", {"category": "hardware"}
            )
            self.assertFalse(reply.isError)
            self.assertEqual(reply.structuredContent["data"]["items"], [])
            self.assertIsNone(reply.structuredContent["meta"]["observed_at"])
        audit = self.stores["core"].run(
            lambda db: list(
                db.execute(
                    "SELECT event,object_id FROM audit WHERE event LIKE 'system.read.%'"
                )
            )
        )
        self.assertEqual(
            [tuple(row) for row in audit], [("system.read.history", "hardware")]
        )

    async def test_windows_hung_source_preserves_already_read_rows(self):
        if sys.platform != "win32":
            self.skipTest("Windows subprocess deadline")
        from marvin.system.collect import collect

        src = SOURCES["hardware"][0]
        script = (
            "import time;print("
            + repr(
                json.dumps(
                    {
                        "kind": "os",
                        "name": "fixture",
                        "observed_at": datetime.now(UTC).isoformat(),
                    }
                )
            )
            + ",flush=True);time.sleep(120)"
        )
        with patch(
            "marvin.system.collect.command",
            return_value=([sys.executable, "-I", "-c", script], os.environ.copy()),
        ):
            report, rows = await asyncio.wait_for(collect(src, {}, timeout=2), 5)
        self.assertEqual(report.issues, ["timeout"])
        self.assertEqual([r.name for r in rows], ["fixture"])

    def test_evidence_requires_sustained_load_and_preserves_event_identity(self):
        at = datetime.now(UTC)
        cpu = Hardware(
            kind="cpu",
            name="total",
            source="resources",
            observed_at=at,
            metrics=[
                {"name": "cpu_min_interval_load", "value": 95, "unit": "percent"},
                {"name": "cpu_sample_duration", "value": 5, "unit": "seconds"},
            ],
        )
        self.assertIsNone(history.evidence(cpu))
        cpu.metrics[1].value = 30.1
        self.assertEqual(history.evidence(cpu).kind, "system.cpu_load")
        cpu.metrics[0].value = 89
        self.assertEqual(history.evidence(cpu).facts.minimum_percent, 89)
        event = Event(
            kind="event",
            name="provider",
            source="event",
            observed_at=at,
            event_time=at - timedelta(minutes=2),
            record_id=19,
            event_id=4,
            level=2,
        )
        first = history.evidence(event)
        event.observed_at += timedelta(minutes=1)
        self.assertEqual(first, history.evidence(event))
        self.assertGreater(first.expires_at, at)
        event.observed_at += timedelta(minutes=20)
        self.assertIsNone(history.evidence(event))
        event.level = 4
        self.assertIsNone(history.evidence(event))

    async def test_shared_outbox_receipt(self):
        from marvin.core.observations import Receipt

        at = datetime.now(UTC)
        row = Disk(
            kind="volume",
            name="test",
            device_id="test-volume",
            observed_at=at,
            source="volumes",
            metrics=[
                {"name": "free", "value": 5, "unit": "bytes"},
                {"name": "capacity", "value": 100, "unit": "bytes"},
            ],
        )
        db = self.stores["system"]

        def collect():
            return db.run(history.save, "d" * 32, "storage", [], [row], lambda: None)

        await asyncio.to_thread(collect)

        def status():
            return db.run(
                lambda cx: cx.execute(
                    "SELECT status FROM observation_outbox"
                ).fetchone()[0]
            )

        self.assertEqual(status(), "pending")
        acknowledgements = []

        def receive(owner, kind, event):
            acknowledgements.append((owner, kind.name, event))
            return Receipt(status="accepted", event_id="0" * 32)

        self.registry.observation_receiver = receive
        self.system.changed.set()
        async with asyncio.timeout(3):
            while status() == "pending":
                await asyncio.sleep(0.02)
        self.assertEqual(status(), "delivered")
        self.assertEqual(len(acknowledgements), 1)
        owner, kind, event = acknowledgements[0]
        self.assertEqual(
            (owner, kind, event.transition),
            ("system", "system.volume_space", "measurement"),
        )
        self.assertEqual(event.facts, {"free_bytes": 5, "capacity_bytes": 100, "drive_letter": None, "volume_role": "unknown"})
        self.assertGreater(event.position, 0)
        self.assertFalse(event.historical)

    async def test_edgpt_projects_journal_while_system_task_is_running(self):
        journal_dir = self.profile / "journals"
        journal_dir.mkdir()
        await self.registry.set_journal_folder(journal_dir)
        await self.registry.change("edgpt", True)
        edgpt = self.registry.modules["edgpt"]
        self.addAsyncCleanup(edgpt.stop)
        self.access.set_grant("edgpt_read", True)
        tools = [tool.name for tool in await self.gateway.list_tools()]
        self.assertEqual(len(tools), len(set(tools)))
        self.assertIn("edgpt_get_source_health", tools)
        self.assertIn("system_collect_snapshot", tools)

        entered, release = asyncio.Event(), asyncio.Event()

        async def sample(source, options):
            entered.set()
            await release.wait()
            return SourceReport(
                source=source.key,
                coverage=source.coverage,
                observed_at=datetime.now(UTC),
                rows=0,
                issues=[],
            ), []

        with patch("marvin.system.module.collect", sample):
            submitted = await self.gateway.call_tool(
                "system_collect_snapshot",
                {"category": "resources", "idempotency_key": "coexistence"},
            )
            task = submitted[1]["data"]["task_id"]
            try:
                await asyncio.wait_for(entered.wait(), 5)
                journal = [
                    {
                        "event": "Fileheader",
                        "gameversion": "4.4.0.3",
                        "build": "r330683/r0",
                        "part": 1,
                    },
                    {"event": "NewCommander", "FID": "F-TEST", "Name": "Pilot"},
                    {
                        "event": "LoadGame",
                        "FID": "F-TEST",
                        "Commander": "Pilot",
                        "Ship": "python",
                        "ShipID": 42,
                        "Credits": 1200,
                    },
                ]
                (journal_dir / "Journal.test.log").write_text(
                    "".join(
                        json.dumps({"timestamp": f"2026-08-05T00:00:0{i}Z", **event})
                        + "\n"
                        for i, event in enumerate(journal)
                    ),
                    encoding="utf-8",
                )
                async with asyncio.timeout(12):
                    while True:
                        sessions = edgpt.game.scopes()["sessions"]
                        if sessions:
                            data = edgpt.game.state(sessions[0]["scope"], "commander")
                            if any(
                                item["kind"] == "balance" and item["value"] == 1200
                                for item in data["items"]
                            ):
                                break
                        await asyncio.sleep(0.05)
                self.assertEqual(self.jobs.get(task)["state"], "running")
                health = await self.gateway.call_tool("edgpt_get_source_health", {})
                self.assertEqual(health[1]["meta"]["source"], "edgpt")
            finally:
                release.set()
            self.assertEqual((await self.finish(task))["state"], "succeeded")
        page = await self.gateway.call_tool(
            "system_get_snapshot", {"category": "resources", "snapshot_id": task}
        )
        self.assertEqual(page[1]["data"]["snapshot"]["snapshot_id"], task)

    async def test_inventory_same_page_in_panel_and_gateway(self):
        from marvin.core.ipc import SystemInspection
        from marvin.system.panel import inspect

        await self.system.monitor.stop()
        stamp = datetime.now(UTC)
        identifier = "c" * 32
        legacy = Hardware(kind="computer", name="Desktop", source="computer", observed_at=stamp)
        modules = [Hardware(kind="memory", name="Same part", source="dimm", observed_at=stamp,
                            dimm=dict(slot=slot, bank=None, form_factor="DIMM", memory_type="DDR5",
                                      speed_mt_s=5600, configured_mt_s=None, data_width_bits=64))
                   for slot in ("A2", "B2")]
        devices = [Hardware(kind="computer", name="USB Keyboard", source="pnp", observed_at=stamp,
                            pnp=dict(device_class="HIDClass", status="OK", problem_code=0,
                                     driver_provider="Test Company", driver_date=None, signed=False,
                                     driver_reason=None), version=f"1.{i}") for i in range(24)]
        self.system.store.run(history.save, identifier, "hardware", [], [legacy, *modules, *devices], lambda: None)
        cmd = SystemInspection(op="system_inspection", panel_token="0"*64, key="1"*32,
                               category="hardware", snapshot=identifier)

        async def read(query, offset=0):
            panel = await inspect(self.system, cmd.model_copy(update=dict(query=query, offset=offset)))
            reply = await self.gateway.call_tool("system_get_snapshot", dict(
                category="hardware", snapshot_id=identifier, name_contains=query, offset=offset, limit=15))
            data = reply[1]["data"]
            self.assertEqual(panel["items"], data["items"])
            self.assertEqual(panel["next_offset"], data["next_offset"])
            return data

        self.assertNotIn("dimm", (await read("Desktop"))["items"][0])
        self.assertFalse((await read("[board]"))["items"])  # Keyboard is not a board
        self.assertEqual([r["dimm"]["slot"] for r in (await read("[DIMM]"))["items"]], ["A2", "B2"])
        row, = (await read("b2"))["items"]
        self.assertIsNone(row["dimm"]["configured_mt_s"])
        self.assertEqual(datetime.fromisoformat(row["observed_at"]), stamp)
        for query in ("[pnp]", "hidclass", "test company"):
            first = await read(query)
            self.assertEqual(first["next_offset"], 15)
            second = await read(query, first["next_offset"])
            self.assertIsNone(second["next_offset"])
            rows = first["items"] + second["items"]
            self.assertEqual([r["version"] for r in rows], [d.version for d in devices])
            self.assertIs(rows[0]["pnp"]["signed"], False)
            self.assertEqual(rows[0]["pnp"]["problem_code"], 0)
        self.access.set_grant("system_network", False)
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            await inspect(self.system, cmd.model_copy(update={"category": "adapters"}))
        self.assertEqual(len((await read("[dimm]"))["items"]), 2)
        self.access.set_grant("system_inventory", False)
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            await inspect(self.system, cmd)

    def test_private_disk_join_preserves_evidence_and_legacy_read(self):
        identifier = "d" * 32
        disk = Disk(kind="disk", source="physical", name="SSD", device_id="secret-serial",
                    health="Healthy", observed_at=datetime.now(UTC),
                    physical=dict(manufacturer=None, media_type="SSD", bus_type="NVMe", firmware="1.2"))
        counters = Disk(kind="disk", source="reliability", name=disk.name, device_id=disk.device_id,
                        observed_at=disk.observed_at, metrics=[
                            dict(name="wear", unit="percent", value=None, reason="access_denied")])
        store = self.system.store
        store.run(history.save, identifier, "storage", [], [disk, counters], lambda: None)
        raw = store.run(lambda db: db.execute("SELECT payload FROM diagnostic_rows WHERE snapshot=?", (identifier,)).fetchall())
        self.assertNotIn(disk.device_id, str(raw))
        self.assertEqual(history.evidence(disk).subject_id, history.opaque("physical", disk.device_id))
        store.run(lambda db: db.execute("UPDATE diagnostic_rows SET payload=? WHERE snapshot=? AND ordinal=1",
                                        (counters.model_dump_json(), identifier)).rowcount)
        physical, readings = store.run(history.page, identifier, "storage", 0, 20, "").items
        self.assertEqual(physical.device_id, readings.device_id)
        self.assertNotIn(disk.device_id, readings.device_id)
        self.assertEqual(physical.physical.bus_type, "NVMe")
        self.assertEqual(readings.metrics[0].reason, "access_denied")

    def test_monitor_year_in_saved_snapshots(self):
        for year, expected in ((2024, 2024), (2025, None), (2245, None), (None, None)):
            raw = dict(source="monitor", kind="graphics", name="Odyssey G60SD",
                       observed_at="2024-12-31T23:59:59Z", monitor=dict(product_code="ABC", manufacture_year=year))
            row = history.ROW.validate_json(json.dumps(raw))
            self.assertEqual(row.monitor.manufacture_year, expected)
            self.assertEqual(row.monitor.product_code, "ABC")

    def test_inventory_sources_are_bounded_and_separate(self):
        from marvin.system.module import grant_for
        keys = [s.key for s in SOURCES["hardware"]]
        self.assertTrue({"os", "computer", "processor", "board", "bios", "dimm", "monitor", "pnp"} <= set(keys))
        self.assertEqual(len(keys), len(set(keys)))
        self.assertFalse(set(keys) & {"physical", "reliability", "adapter", "display"})
        self.assertEqual(grant_for("adapters"), "system_network")
        self.assertEqual([key for key, sources in SOURCES.items()
                          for src in sources if src.key == "reliability"], ["storage"])

    async def test_native_windows_sources(self):
        if sys.platform != "win32":
            self.skipTest("Windows APIs")
        import ctypes

        if os.getenv("MARVIN_REQUIRE_STANDARD_DIAGNOSTICS"):
            self.assertFalse(ctypes.windll.shell32.IsUserAnAdmin())
        required = {
            "hardware": {"os", "computer", "cpu"},
            "resources": {"cpu", "memory"},
            "processes": {"process"},
            "applications": {"application"},
            "services": {"service"},
            "adapters": {"adapter"},
            "connections": {"tcp"},
            "storage": {"volume"},
            "reachability": {"ping"},
            "scheduler": {"scheduled_task"},
        }
        for category in SOURCES:
            with self.subTest(category=category):
                started = time.monotonic()
                task = await self.system.submit(
                    category,
                    "native-" + category,
                    EventFilter() if category == "events" else None,
                )
                if category == "resources":
                    reply = await asyncio.wait_for(
                        self.gateway.call_tool(
                            "system_list_snapshots", {"category": "hardware"}
                        ),
                        4,
                    )
                    self.assertTrue(reply[1]["data"]["items"])
                finished = await self.finish(task, timeout=100)
                self.assertEqual(finished["state"], "succeeded", finished["error"])
                pg = self.stores["system"].run(history.page, task, category, 0, 20, "")
                reports = {s.source: (s.rows, s.issues) for s in pg.snapshot.sources}
                print(
                    "R3.1",
                    category,
                    reports,
                    "elapsed_s",
                    round(time.monotonic() - started, 2),
                    flush=True,
                )
                if category == "hardware":
                    self.assertEqual(set(reports), {s.key for s in SOURCES["hardware"]})
                    self.assertGreater(reports["pnp"][0], 0, reports)
                    self.assertTrue(any(reports[key][0] for key in ("board", "bios", "dimm")), reports)
                kinds = {r.kind for r in pg.items}
                while pg.next_offset is not None:
                    pg = self.stores["system"].run(
                        history.page, task, category, pg.next_offset, 20, ""
                    )
                    kinds.update(r.kind for r in pg.items)
                self.assertTrue(required.get(category, set()) <= kinds, reports)
                self.assertFalse(
                    any(
                        "invalid_source_data" in issues
                        for _, issues in reports.values()
                    )
                )

class InventoryProvider(unittest.TestCase):
    def test_windows_inventory_projection(self):
        """Exercise the shipped PowerShell with deterministic CIM records, including partial access."""
        import shutil
        import subprocess
        from marvin.system import collect as provider

        shell = (str(Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe")
                 if os.name == "nt" else shutil.which("pwsh"))
        if not shell:
            self.skipTest("PowerShell is not installed")
        fixture = r"""
function Get-CimInstance($ClassName, $Property, $Filter, $Namespace, $OperationTimeoutSec) {
    switch ($ClassName) {
        'Win32_BaseBoard' { [pscustomobject]@{Product='Board A'; Manufacturer='OEM'; Version='To Be Filled By O.E.M.'} }
        'Win32_BIOS' { [pscustomobject]@{Manufacturer='OEM'; SMBIOSBIOSVersion='B2'; ReleaseDate=[datetime]'2026-01-02'} }
        'Win32_PhysicalMemory' {
            [pscustomobject]@{DeviceLocator='A2'; BankLabel='BANK 0'; PartNumber='  Test DIMM '; Manufacturer='OEM'; Capacity=16GB; SMBIOSMemoryType=34; FormFactor=8; Speed=6000; ConfiguredClockSpeed=5200; DataWidth=64}
            [pscustomobject]@{DeviceLocator='B2'; PartNumber='Test DIMM'; Capacity=0; Speed=0; ConfiguredClockSpeed=0; DataWidth=65535}
        }
        'WmiMonitorID' {
            if ($Filter -ne 'Active = TRUE') { throw 'Active displays only' }
            [pscustomobject]@{UserFriendlyName=@(76,67,68,0,65); ManufacturerName=@(65,66,67); ProductCodeID=@(52,50); YearOfManufacture=2024}
            foreach ($year in 2245, ([datetime]::UtcNow.Year + 1), 0) {
                [pscustomobject]@{UserFriendlyName=@(76,67,68); ManufacturerName=@(65,66,67); ProductCodeID=@(52,50); YearOfManufacture=$year}
            }
        }
        'Win32_PnPEntity' {
            if ($Filter -notmatch 'Present = TRUE') { throw 'Present devices only' }
            [pscustomobject]@{Description='USB Audio';DeviceID='secret-1';PNPClass='Audio';ConfigManagerErrorCode=0;Status='OK'}
            [pscustomobject]@{Description='USB Audio';DeviceID='secret-2';PNPClass='Audio';ConfigManagerErrorCode=10;Status='Error'}
            [pscustomobject]@{Description='Secret network';DeviceID='secret-3';PNPClass='Net'}
        }
        'Win32_PnPSignedDriver' {
            if ($deny) { throw [UnauthorizedAccessException]::new() }
            [pscustomobject]@{DeviceID='SECRET-1';DriverVersion='3.2';DriverProviderName='Example';IsSigned=$false;DriverDate=[datetime]'2020-01-01'}
            [pscustomobject]@{DeviceID='secret-2';DriverVersion='2.0'}
            [pscustomobject]@{DeviceID='secret-2';DriverVersion='1.0'}
        }
    }
}
"""
        script = fixture + "\n$collect = {\n" + (provider.HERE / "windows.ps1").read_text(encoding="utf8") + r"""
}
foreach ($key in 'board','bios','dimm','monitor','pnp','denied') {
    $deny = $key -eq 'denied'
    $env:MARVIN_DIAGNOSTIC_SOURCE = if ($deny) { 'pnp' } else { $key }
    [Console]::WriteLine('@' + $key)
    & $collect
}
"""
        out = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", script],
                             capture_output=True, check=True, timeout=20).stdout.decode("utf8")
        self.assertNotIn("secret", out.lower())
        records = {}
        for line in out.splitlines():
            if line.startswith("@"):
                source = line[1:]
                records[source] = []
            else:
                data = json.loads(line)
                if "issue" not in data:
                    if source == "monitor":
                        self.assertIn(data["monitor"]["manufacture_year"], (2024, None))
                    records[source].append(provider.ROW.validate_python(dict(data, source=source)))
        self.assertIsNone(records["board"][0].version)
        self.assertEqual(str(records["bios"][0].bios_date), "2026-01-02")
        first, second = records["dimm"]
        self.assertEqual(first.name, second.name)
        self.assertEqual(first.metrics[0].value, 16 * 1024**3)
        self.assertEqual((first.dimm.memory_type, first.dimm.form_factor, first.dimm.configured_mt_s),
                         ("DDR5", "DIMM", 5200))
        self.assertEqual((first.dimm.slot, second.dimm.slot), ("A2", "B2"))
        self.assertIsNone(second.dimm.data_width_bits)
        self.assertIsNone(second.dimm.configured_mt_s)
        self.assertIsNone(second.dimm.speed_mt_s)
        self.assertEqual(first.dimm.speed_mt_s, 6000)
        self.assertEqual(second.metrics[0].reason, "not_reported")
        self.assertEqual([r.monitor.manufacture_year for r in records["monitor"]], [2024, None, None, None])
        self.assertEqual(records["monitor"][0].name, "LCD")
        self.assertEqual(records["monitor"][0].monitor.product_code, "42")
        valid, ambiguous = records["pnp"]
        self.assertEqual((valid.version, valid.pnp.driver_provider, valid.pnp.problem_code), ("3.2", "Example", 0))
        self.assertIs(valid.pnp.signed, False)
        self.assertIsNone(valid.pnp.driver_reason)
        self.assertIsNone(ambiguous.pnp.driver_provider)
        self.assertIsNone(ambiguous.pnp.driver_date)
        self.assertIsNone(ambiguous.pnp.signed)
        self.assertIsNone(ambiguous.version)
        self.assertEqual(ambiguous.pnp.driver_reason, "not_reported")
        self.assertEqual([r.pnp.driver_reason for r in records["denied"]], ["access_denied"] * 2)


class InitiativeTransitions(unittest.TestCase):
    def setUp(self):
        from marvin.system.transitions import Changes
        self.changes = Changes()
        self.at = datetime.now(UTC)

    def sample(self, category, rows, issues=(), epoch=1, elapsed=60):
        self.at += timedelta(seconds=elapsed)
        report = SimpleNamespace(issues=issues, observed_at=self.at)
        return self.changes.observe(category, [report], rows, epoch)

    def test_gateway_loss_recovery_and_resets(self):
        loop = SimpleNamespace(name="127.0.0.1", state="Success")

        def ping(ok=True, adapter=7, **args):
            row = SimpleNamespace(name="192.0.2.1", interface_index=adapter, state="Success" if ok else "TimedOut")
            if not ok:
                args.setdefault("issues", ["not_reported"])
            return self.sample("reachability", [loop, row], **args)
        for _ in range(4):
            self.assertFalse(ping(False))
        self.assertFalse(ping())
        for _ in range(2):
            self.assertFalse(ping(False))
        self.assertFalse(ping(False, issues=["timeout"]))
        self.assertFalse(ping())
        self.assertFalse(ping(False))
        self.assertFalse(ping(False, elapsed=900))
        self.assertFalse(ping())
        self.assertFalse(ping(False, adapter=8))
        self.assertFalse(ping())
        self.assertFalse(ping(False))
        self.assertFalse(ping(False))
        event, = ping(False)
        self.assertEqual((event.kind,event.transition,event.facts["reason"]), ("system.network_degraded","entered","gateway"))
        self.assertFalse(ping(False))
        self.assertFalse(ping())
        recovered, = ping()
        self.assertEqual((recovered.transition,recovered.subject_id), ("cleared",event.subject_id))
        losses = [self.sample("reachability",[loop],["not_reported"]) for _ in range(3)]
        self.assertEqual([len(x) for x in losses],[0,0,1])
        self.assertEqual(losses[-1][0].facts["reason"],"route")
        self.assertNotIn("192.0.2.1", event.canonical())

    def test_folder_growth_requires_matching_complete_fresh_roots(self):
        from unittest.mock import Mock
        from marvin.system.file_analytics import FileAnalytics
        files = Mock()
        analytics = FileAnalytics(files)
        snapshot = SimpleNamespace(selection="a"*32, epoch=1, completed=time.time(),
                                   directory=".", identifier="b"*32)
        request = dict(directory=".", origin="mcp")
        summary = dict(complete=True, partial=False, logical_bytes=0)
        page = dict(summary=summary, fresh=True, visibility="verified", coverage={"io_errors":0})
        analytics.snapshot_page = Mock(return_value=page)
        def compare():
            snapshot.completed += 1
            summary["logical_bytes"] += 2**30
            return analytics._growth(snapshot, {}, "id", request)
        self.assertFalse(compare())
        page["coverage"]["io_errors"] = 1
        self.assertFalse(compare())
        page["coverage"]["io_errors"] = 0
        self.assertFalse(compare())
        snapshot.epoch += 1
        self.assertFalse(compare())
        request["origin"] = "dot"
        self.assertFalse(compare())
        request["origin"] = "mcp"
        self.assertTrue(compare())
        files.store.run.assert_called_once()

    def test_cluster_counts_unique_recent_headers_only(self):
        def error(number, provider="Test", code=42):
            return SimpleNamespace(name=provider, record_id=number, level=2, event_id=code,
                                   event_time=self.at+timedelta(seconds=number))
        rows = [error(1),error(2)]
        self.assertFalse(self.sample("events", rows))
        self.assertFalse(self.sample("events", rows + [rows[1],error(3,"other"),error(4,code=4)]))
        rows.append(error(5))
        event, = self.sample("events", rows)
        self.assertEqual((event.kind, event.facts["count"]), ("system.log_error_cluster",3))
        self.assertFalse(self.sample("events", rows + [error(6)]))
        self.assertFalse(self.sample("events", rows, epoch=2))

    def test_disk_requires_healthy_baseline_and_confirmation(self):
        def sample(value):
            return self.sample("storage", [SimpleNamespace(kind="disk", source="physical", device_id="serial",
                                observed_at=self.at, health=value)])
        for value in ("Warning","Warning","Healthy","Warning","Healthy","Warning"):
            self.assertFalse(any(item.transition=="entered" for item in sample(value)))
        event, = sample("Unhealthy")
        self.assertEqual((event.kind,event.transition), ("system.disk_health_degraded","entered"))
        self.assertNotIn("serial", event.canonical())
        self.assertFalse(sample("Warning"))
        self.assertEqual(sample("Healthy")[0].transition,"cleared")
