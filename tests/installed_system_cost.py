"""Measure the installed runtime and Qt client on a disposable Windows host."""

import json
import math
import os
from pathlib import Path
import sys
import statistics
from uuid import uuid4
import time
import traceback
from unittest.mock import patch

import psutil
from PySide6.QtCore import QEventLoop, QPointF, QTimer, Qt
from PySide6.QtWidgets import QApplication
from marvin.core import ipc
from marvin.ui.panel import RuntimePanel

sys.path.append(str(Path(__file__).resolve().parent))
import installed_module_audit as audit
from control_center_capture import click, visual_item


def wait_ms(ms):
    loop = QEventLoop()
    timer = QTimer()
    timer.setTimerType(Qt.TimerType.PreciseTimer)
    timer.setSingleShot(True)
    timer.timeout.connect(loop.quit)
    # QTimer can wake a little ahead of the performance counter on Windows.
    # Complete the remaining interval on the same clock used by phase().
    end = time.perf_counter() + ms / 1000
    while (remaining := end - time.perf_counter()) > 0:
        timer.start(math.ceil(remaining * 1000))
        loop.exec()


def until(check, description, timeout=90):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if result := check():
            return result
        wait_ms(250)
    raise AssertionError(description)


class ProcessFamily:
    """Count native collector processes, including ones that exit between samples."""
    def __init__(self, processes):
        import win32api
        import win32con
        import win32job

        from uuid import uuid4
        self.handle = win32job.CreateJobObject(None, "Marvin-QA-" + uuid4().hex)
        for process in processes:
            rights = win32con.PROCESS_SET_QUOTA | win32con.PROCESS_TERMINATE | win32con.PROCESS_QUERY_INFORMATION
            handle = win32api.OpenProcess(rights, False, process.pid)
            try:
                win32job.AssignProcessToJobObject(self.handle, handle)
            finally:
                handle.Close()

    def counters(self):
        import ctypes
        from ctypes import wintypes

        class Accounting(ctypes.Structure):
            _fields_ = [(k, ctypes.c_int64) for k in ("user", "kernel", "period_user", "period_kernel")] + [
                (k, wintypes.DWORD) for k in ("faults", "processes", "active", "terminated")] + [
                (k, ctypes.c_uint64) for k in ("reads", "writes", "other", "read_bytes", "write_bytes", "other_bytes")]

        result = Accounting()
        query = ctypes.WinDLL("kernel32", use_last_error=True).QueryInformationJobObject
        if not query(wintypes.HANDLE(int(self.handle)), 8, ctypes.byref(result), ctypes.sizeof(result), None):
            raise ctypes.WinError(ctypes.get_last_error())
        return dict(cpu_seconds=(result.user + result.kernel)/10_000_000, read_bytes=result.read_bytes,
                    write_bytes=result.write_bytes, processes=result.processes)


def snapshot(processes, profile):
    cpu = reads = writes = rss = private = 0
    for process in processes:
        with process.oneshot():
            counter = process.cpu_times()
            io = process.io_counters()
            cpu += counter.user + counter.system
            memory = process.memory_info()
            rss += memory.rss
            private += getattr(memory, "private", memory.vms)
            reads += io.read_bytes
            writes += io.write_bytes
    sizes = {p.name: p.stat().st_size for p in profile.glob("*.sqlite*") if p.is_file()}
    return dict(cpu=cpu, rss=rss, private=private, reads=reads, writes=writes, database=sizes)


def operate(channel, access, profile, focus, shutdown, token, opened=None, media_dirty=None, flight_feed=None):
    app = QApplication([])
    panel = RuntimePanel(channel, access, profile, focus, shutdown, token, opened, media_dirty, flight_feed)
    w = panel.window
    out = Path(os.environ["MARVIN_AUDIT_OUTPUT"])
    proof = {"measurement_scope": "installed runtime + Qt on a disposable profile",
             "physical_user_acceptance": False, "io_definition": "process-family IO counters, not physical device traffic"}
    folder = Path.cwd().resolve()  # Real source tree on the runner. No owner profile.

    def system():
        return next(
            (m for m in panel.snapshot.get("modules", []) if m["name"] == "system"), {}
        )

    def variant(item, key):
        value = item.property(key)
        return value.toVariant() if hasattr(value, "toVariant") else value

    try:
        until(lambda: system().get("state") == "running", "startup")
        processes = [psutil.Process(panel.snapshot["pid"]), psutil.Process()]

        family = ProcessFamily(processes)

        def phase(name, action):
            family_before = family.counters()
            before = snapshot(processes, profile)
            peak = {key: before[key] for key in ("rss", "private")}
            sampler = QTimer()
            def sample():
                current = snapshot(processes, profile)
                for key in peak:
                    peak[key] = max(peak[key], current[key])
            sampler.timeout.connect(sample)
            sampler.start(25)
            start = time.perf_counter()
            try:
                result = action()
                elapsed = time.perf_counter() - start
                sample()
                after = snapshot(processes, profile)
            finally:
                sampler.stop()
            proof[name] = dict(
                seconds=elapsed,
                cpu_seconds=after["cpu"] - before["cpu"],
                rss_before=before["rss"],
                rss_after=after["rss"], rss_sampled_peak=peak["rss"], private_sampled_peak=peak["private"],
                sample_period_ms=25, cpu_machine_percent=100 * (after["cpu"] - before["cpu"]) / max(elapsed * (os.cpu_count() or 1), .001),
                read_bytes=after["reads"] - before["reads"],
                write_bytes=after["writes"] - before["writes"],
                db_before=before["database"],
                db_after=after["database"],
            )
            proof[name]["process_family"] = {key: value - family_before[key] for key, value in family.counters().items()}
            (out / "measurements.json").write_text(json.dumps(proof, indent=2))
            return result

        w.hide()
        panel.module("system", False)
        until(lambda: system().get("state") == "stopped", "System did not stop")
        phase("hidden_system_off", lambda: wait_ms(30000))
        panel.module("system", True)
        until(lambda: system().get("state") == "running", "System did not restart")
        for grant in (
            "jobs",
            "system_inventory",
            "system_network",
            "system_event_metadata",
            "system_file_metadata",
            "system_app_inventory",
        ):
            panel.grantPolicy(grant, "session")
        wait_ms(5000)
        phase("hidden_monitor", lambda: wait_ms(70000))

        from marvin.system.native_directory_scan import require_ordinary_token
        require_ordinary_token()

        def analyze_tree():
            ipc.request(profile, "file_folder", path=str(folder), panel_token=token)
            scopes = until(lambda: system().get("file_scopes"), "Granted scope missing")
            scope = next(item["id"] for item in scopes if Path(item["path"]) == folder)
            key = uuid4().hex
            response = ipc.request(profile, "file_analysis", action="analyze", refresh=True,
                                   scope_id=scope, directory=".", view="children", key=key, panel_token=token)
            if response.get("error"):
                raise AssertionError(response["error"])
            identifier = response["request_id"]

            def read():
                result = ipc.request(profile, "file_analysis", scope_id=scope, request_id=identifier,
                                     directory=".", view="children", key=key, panel_token=token)
                if result.get("error") or result.get("state") in {"failed", "cancelled", "expired", "resource_limit", "unverified"}:
                    raise AssertionError(result.get("error") or (result.get("state"), result.get("reason")))
                return result if result.get("state") == "completed" and result.get("summary") else None

            report = until(read, "On-demand RAM analysis did not complete", 150)
            assert report["summary"]["file_count"] and report["summary"]["directory_count"] > 1
            assert report["summary"]["logical_bytes"] and report["items"]
            assert report["progress"]["total_entries"] is None
            proof["analysis"] = dict(timings=report["timings"], memory=report["memory"], coverage=report["coverage"],
                                      files=report["summary"]["file_count"], directories=report["summary"]["directory_count"],
                                      logical_bytes=report["summary"]["logical_bytes"],
                                      allocated_unique_bytes=report["summary"]["allocated_unique_bytes"],
                                      ui_acceptance="separate approved file-analysis UI gate")
            return report, scope, identifier, key

        report, scope, identifier, key = phase("on_demand_analysis", analyze_tree)

        def query_tree():
            branch = next(row["path"] for row in report["items"] if row["directory"])
            queries = []
            for _ in range(25):
                started = time.perf_counter()
                detail = ipc.request(profile, "file_analysis", scope_id=scope, request_id=identifier,
                                     directory=branch, view="children", key=key, panel_token=token)
                queries.append(time.perf_counter() - started)
                assert detail.get("snapshot_id") == report["snapshot_id"] and detail.get("summary")
            proof["analysis"].update(drilldown_median_ms=1000 * statistics.median(queries),
                                     drilldown_p95_ms=1000 * sorted(queries)[23])

        phase("snapshot_drilldown", query_tree)
        w.showNormal()
        w.setMaximumWidth(4096)
        w.setMaximumHeight(2160)
        w.resize(1920, 1080)
        w.go("modules", "system", 0)
        wait_ms(350)
        click(w, "tab-2")
        life = visual_item(w, "lifecyclePage")
        until(lambda: variant(life, "page").get("items"), "Empty process page")
        phase("open_processes", lambda: wait_ms(35000))
        click(w, "tab-1")
        detail = visual_item(w, "moduleDetail")
        detail.setProperty("selectedDisk", folder.anchor)
        # Visit the normal pages without creating a diagnostics job, even on an empty profile.
        proof["automatic"] = {}
        for theme in ("marvin", "covas"):
            panel.preference("assistant", theme)
            for tab, sub, category in ((0,0,"hardware"), (0,1,"resources"), (0,2,"gpu"), (0,3,"temperatures"),
                    (1,1,"storage"), (2,0,"processes"), (3,0,"startup"), (4,0,"services"), (4,1,"scheduler"),
                    (5,0,"applications"), (6,0,"adapters"), (6,1,"connections"), (6,2,"reachability"), (7,0,"events")):
                detail.setProperty("tab", tab)
                detail.setProperty("categoryIndex", sub)
                wait_ms(200)
                if category in {"applications", "processes"}:
                    view = visual_item(w, "lifecyclePage")
                    until(lambda: variant(view, "page").get("items"), category)
                else:
                    view = visual_item(w,"observations-"+category)
                    inspection = visual_item(w,"section-"+category)
                    if category == "resources":
                        until(lambda: panel.hardware.get("ramTotal"), category)
                    else:
                        try:
                            until(lambda: variant(inspection,"result").get("snapshot",{}).get("completed_at"), category, 150)
                        except AssertionError:
                            state = variant(inspection, "result")
                            assert w.grabWindow().save(str(out/f"failure-{category}.png"))
                            raise AssertionError((category, state.get("state"), state.get("error"), inspection.property("ticket")))
                        result = variant(inspection,"result")
                        proof["automatic"][category] = [len(result["items"]), result["snapshot"]["status"]]
                        if category in {"hardware", "services", "scheduler", "adapters", "storage", "connections", "reachability"}:
                            assert result["items"], category
                        if category == "connections" and theme == "marvin":
                            revision = result["snapshot_id"]
                            until(lambda: variant(inspection,"result").get("snapshot_id") not in {None, revision}, "live connections")
                def capture(label):
                    for width,height,suffix in ((1920,1080,""), (470,350,"-compact")):
                        w.resize(width,height)
                        wait_ms(250)
                        scroll = visual_item(w, "pageScroll")
                        pos = scroll.property("contentY") + view.mapToScene(QPointF()).y() - scroll.mapToScene(QPointF()).y() - 10
                        scroll.setProperty("contentY",max(0,min(pos,scroll.property("contentHeight")-scroll.height())))
                        wait_ms(250)
                        assert w.grabWindow().save(str(out/f"{theme}-{label}{suffix}.png"))
                    w.resize(1920,1080)

                capture(category)
                if category == "hardware":
                    wait_ms(300)
                    for seconds, duration in ((0, "00:00:00"), (3599.9, "00:59:59"), (93784, "1 д 02:03:04")):
                        assert inspection.measurement(dict(name="uptime", value=seconds, unit="seconds")) == "Время работы · " + duration
                    counts = {src["source"]: src["rows"] for src in result["snapshot"]["sources"]}
                    proof["inventory_rows"] = counts
                    for source in ("board", "dimm", "monitor", "pnp"):
                        click(w, "hardware-filter-" + source)
                        until(lambda: inspection.property("group") == source and not inspection.property("ticket"),
                              "Hardware filter " + source, 15)
                        selected = variant(inspection, "result")
                        assert "snapshot" in selected and len(selected["items"]) == min(15, counts[source]), source
                        assert all(r["source"] == source for r in selected["items"]), source
                        capture(source)
                        wait_ms(300)
        (out / "verified.json").write_text(json.dumps(proof, indent=2))
    except Exception:
        (out / "failure.txt").write_text(traceback.format_exc(), encoding="utf-8")
    finally:
        panel.quitRuntime()
        wait_ms(750)
        panel.close()
        assert app


def verify_measurements(directory):
    # An empty output directory or an early return must fail even when the
    # child shell exits successfully. Require the last UI verification too.
    measured = json.loads((directory / "measurements.json").read_text())
    verified = json.loads((directory / "verified.json").read_text())
    for phase, minimum in (("hidden_system_off", 30), ("hidden_monitor", 70), ("open_processes", 35)):
        row = measured[phase]
        if not (row == verified[phase] and row["seconds"] >= minimum and row["rss_sampled_peak"] > 0):
            raise AssertionError(f"Incomplete installed measurement: {phase}")
        print(phase, row["seconds"], row["cpu_machine_percent"], row["rss_sampled_peak"], flush=True)
    if "temperatures" not in verified["automatic"]:
        raise AssertionError("Missing installed temperature page")


if __name__ == "__main__":
    if sys.argv[-1] == "--ordinary":
        from marvin.system.native_directory_scan import require_ordinary_token
        from marvin.updates.transaction import installed
        from marvin.system.file_scope import FileScope
        require_ordinary_token()
        assert installed(), "Expected the ordinary user's installed runtime"
        # Surface inaccessible install ancestors before Registry reduces the
        # exception to a degraded module and the UI waits for startup.
        FileScope(Path(sys.argv[1]))
        sys.argv.pop()
        with patch.object(audit, "operate", operate):
            audit.main()
    else:
        import subprocess
        from installed_sensor_component import exercise

        out = Path(sys.argv[1]).resolve()
        out.mkdir(parents=True, exist_ok=True)
        script = Path(__file__).with_name("installed_system_account.ps1")
        result = subprocess.run(["pwsh", "-NoProfile", "-NonInteractive", "-File", str(script),
                                 "-OutputDirectory", str(out / "monitor")])
        # Exercise the signed package independently, retaining either failure.
        exercise(out)
        result.check_returncode()
        verify_measurements(out / "monitor")
