"""Reconnect a real Qt panel to a live Core scan, using only synthetic local files."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import multiprocessing
import os
import sys
from pathlib import Path
import threading
import time
from unittest.mock import Mock, patch

from PySide6.QtCore import QSettings, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parent))  # Installed isolated Python omits test siblings.

from control_center_capture import click, visual_item
from marvin.core.ipc import SystemInspection
from marvin.system import disk_scan
from marvin.system.panel import inspect
from marvin.ui.panel import RuntimePanel
from test_system_files import FileTests


def run():
    app = QApplication([])
    with ExitStack() as stack:
        fixture = FileTests()
        fixture.setUp()
        stack.callback(fixture.doCleanups)
        files = fixture.files
        module = files.module
        module.files = files
        jobs = files.jobs
        folder = fixture.root / "reports"
        folder.mkdir()
        scope = files.scope.select(str(folder))
        (folder / "reference.txt").write_text("reference")

        loop = asyncio.new_event_loop()
        stack.callback(loop.close)
        thread = stack.enter_context(ThreadPoolExecutor(max_workers=1))
        thread.submit(loop.run_forever)
        stack.callback(loop.call_soon_threadsafe, loop.stop)

        def core(coro):
            return asyncio.run_coroutine_threadsafe(coro, loop).result(timeout=10)

        core(jobs.start())
        stack.callback(lambda: core(jobs.stop()))
        previous = core(files.submit(".", "previous", scope))
        deadline = time.monotonic() + 6
        while jobs.get(previous)["state"] != "succeeded":
            assert time.monotonic() < deadline, jobs.get(previous)
            time.sleep(0.02)

        for i in range(140):
            (folder / f"{i}.txt").touch()
        # Hold the traversal at an actual progress notification until panel cancellation.
        native_scan = disk_scan.scan
        release = threading.Event()

        def slow(scope, selection, directory, authorize, progress, **options):
            def held(count):
                time.sleep(0.55)
                progress(count)
                while not release.wait(0.02):
                    authorize()
            return native_scan(scope, selection, directory, authorize, held, **options)

        stack.enter_context(patch.object(disk_scan, "scan", slow))
        stack.callback(release.set)
        stack.enter_context(patch.object(RuntimePanel, "tick", lambda self: None))
        channel, peer = multiprocessing.Pipe()
        stack.callback(peer.close)
        panel = RuntimePanel(channel, fixture.access, jobs.profile, Mock(), Mock(), "0"*64)
        stack.callback(panel.close)
        panels = [{"name":"system", "state":"running", "file_scopes":files.scope.list()}]
        drive = folder.anchor
        panel.display({"modules":panels})
        panel.update_metrics({"disks":[dict(path=drive, label="QA", type="NTFS", system=False,
                                             used=1024, free=2048, total=3072, percent=33)]})
        panel.sync_grants()
        cancels = []
        reads = []

        def request(op, args=None, callback=None, **options):
            if op == "system_inspection" and args["category"] == "files":
                reads.append(args["action"])
                command = SystemInspection(op=op, panel_token="0"*64, **args)
                result = core(inspect(module, command))
            elif op == "job_cancel":
                cancels.append(args["id"])
                result = jobs.cancel(args["id"])
            else:
                result = {}
            if callback:
                QTimer.singleShot(0, lambda: callback(result))

        panel.request = request
        w = panel.window
        w.setMaximumWidth(8192)
        w.setMaximumHeight(8192)
        w.resize(1920, 1080)
        w.go("modules", "system", 0)
        w.showNormal()

        def settle(predicate, detail):
            end = time.monotonic()+8
            while time.monotonic() < end:
                QTest.qWait(35)
                if predicate():
                    return
            raise AssertionError(detail)

        QTest.qWait(100)
        click(w, "tab-1")
        QTest.qWait(130)
        click(w, "fileScopeChoice")
        QTest.qWait(80)
        click(w, "fileScopeChoice-option-1")
        section = lambda: visual_item(w, "section-storage")
        def state():
            result = section().property("result")
            return result.toVariant() if hasattr(result, "toVariant") else result
        settle(lambda: section().property("snapshot") == previous, "previous report")
        click(w, "collect-files")
        settle(lambda: state().get("progress_entries") == 128, "running scan count")
        current = section().property("job")
        assert current != previous and current
        w.close()
        QTest.qWait(80)
        calls = len(reads)
        QTest.qWait(900)
        assert len(reads) == calls, "Hidden panel continued polling"
        panel.reveal()
        w.go("modules", "", 0)
        QTest.qWait(100)
        w.go("modules", "system", 0)
        settle(lambda: section().property("job") == current, "reattached scan")
        assert section().property("folder") == str(folder)
        assert visual_item(w, "fileScopeChoice").property("displayText") == str(folder)
        settings = QSettings(str(jobs.profile / "system-navigation.ini"), QSettings.Format.IniFormat)
        assert settings.value("scopeId") == scope and settings.value("selectedCategory") == "files"
        assert not set(settings.allKeys()) - {"scopeId", "selectedCategory"}
        assert state()["snapshot_id"] == previous and state()["progress_entries"] == 128
        assert not visual_item(w, "collect-files").isEnabled()
        assert len(jobs.recent()) == 2
        capture_dir = os.environ.get("MARVIN_95_CAPTURE_DIR")
        for profile in ("marvin", "covas"):
            panel.preference("assistant", profile)
            for width, height in ((1920,1080), (768,650)):
                w.resize(width,height)
                QTest.qWait(140)
                control = visual_item(w, "cancel-inspection")
                assert control.isEnabled()
                if capture_dir:
                    # Capture the active scan and last report together at real display size.
                    from PySide6.QtCore import QPointF
                    host = control.parentItem()
                    while host and host.metaObject().indexOfProperty("contentY") < 0:
                        host = host.parentItem()
                    assert host
                    point = control.mapToItem(host, QPointF(0,0))
                    host.setProperty("contentY", max(0, host.property("contentY") + point.y() - 150))
                    QTest.qWait(110)
                    out = Path(capture_dir)
                    out.mkdir(exist_ok=True, parents=True)
                    assert w.grabWindow().save(str(out / f"manual-{profile}-{width}.webp"))
        click(w, "cancel-inspection")
        settle(lambda: jobs.get(current)["state"] == "cancelled", "Core cancellation")
        settle(lambda: state().get("state") == "cancelled", "panel cancellation")
        assert cancels == [current] and state()["snapshot_id"] == previous
        assert [r["path"] for r in state()["items"]] == ["reference.txt"]
        files.scope.revoke(scope)
        panel.display({"modules":[dict(panels[0], file_scopes=files.scope.list())]})
        settle(lambda: section().property("scopeToken") != scope, "scope revoked")
        def forgotten():
            settings.sync()
            return not settings.value("scopeId")
        settle(forgotten, "Revoked scope still selected")


if __name__ == "__main__":
    run()
