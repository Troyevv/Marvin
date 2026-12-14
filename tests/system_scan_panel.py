"""Real QML lifecycle against session analytics, using disposable synthetic files.

Windows uses the actual native scanner/visibility guard. Non-Windows uses the
explicit service fixture. Optional screenshots also render clearly marked
synthetic presentation states; they are UI evidence, never a disk benchmark.
"""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import inspect as python_inspect
import json
import multiprocessing
import subprocess
import tempfile
import os
from pathlib import Path
import sys
import time
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtCore import QPointF, QSettings, QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parent))

from control_center_capture import click, visual_item
from marvin.core import ipc
from marvin.runtime import Management
from marvin.core.ipc import FileAnalysisView, LocalFileAction
from marvin.system.file_analytics import KIND
from marvin.system.panel import analysis_view, file_action
from marvin.ui.panel import RuntimePanel
from test_system_files import FileTests


def value(item, name):
    data = item.property(name)
    return data.toVariant() if hasattr(data, "toVariant") else data


def presentation(state):
    """Synthetic contract page for actual QML visual review only."""
    gib = 1024**3
    sizes = [184.6, 137.2, 45.9, 28.4, 16.8, 11.1, 4.5]
    names = ["Users", "Program Files", "Windows", "ProgramData", "Program Files (x86)", "Games", "Recovery"]
    counts = [185312, 216480, 172694, 88104, 28764, 5187, 752]
    factor = .412 if state in {"running", "cancelled"} else 1
    rows = [dict(node_id=i+1, parent_id=0, file_id=str(i+100), path=name, directory=True,
                 complete=state == "completed", partial=state == "partial", temporary_candidate=False,
                 logical_bytes=int(size*gib*factor), allocated_bytes=int(size*gib*.94*factor),
                 file_count=int(counts[i]*factor), directory_count=(i+1)*813, category="other",
                 modified_ns=None, created_ns=None, error=0)
            for i, (name, size) in enumerate(zip(names, sizes))]
    partial = state == "partial"
    public_state = "completed" if partial else state
    data = dict(schema_version=3, request_id="a"*32, snapshot_id="b"*32, scope_id="c"*32,
                directory=".", state=public_state, reason=None, created_at=time.time()-42,
                completed_at=time.time()-10 if public_state == "completed" else None,
                fresh=True, visibility="partial" if partial else "verified", revision=17,
                items=rows, next_offset=None, total_matches=7,
                summary=dict(logical_bytes=int(479.3*gib*factor), allocated_bytes=int(451.2*gib*factor),
                    file_count=int(697296*factor), directory_count=int(71265*factor), partial=partial,
                    complete=public_state=="completed",
                    category_bytes={key:int(amount*gib*factor) for key,amount in {
                        "applications":186.9,"archives":124.6,"video":61.3,"images":34.6,
                        "documents":28.9,"audio":12.4,"temporary":5.6,"other":25}.items()}),
                progress=dict(files=int(697296*factor), directories=int(71265*factor), directories_done=int(71265*factor),
                    directories_pending=0 if public_state=="completed" else 671, entries=int(768561*factor),
                    total_entries=None, active_workers=4 if state=="running" else 0, mode="requested"),
                coverage=dict(inaccessible_directories=3 if partial else 0, inaccessible_files=0,
                    policy_excluded=0,reparse_excluded=0,changed_entries=0,io_errors=0,visibility_excluded=0),
                timings=dict(elapsed_seconds=42.0), memory={},
                volume_space=dict(capacity=int(931.5*gib),used=int(533.4*gib),free=int(398.1*gib),observed_at=time.time()))
    if state in {"empty", "deferred", "expired"}:
        data.update(summary=None,items=[],snapshot_id=None,progress=None)
    if state == "empty":
        data["request_id"] = ""
    if state == "deferred":
        data["reason"] = "user_active"
    return data


def measure_frame(profile, scope, folder, previous):
    """Separate Qt client, as in production. Report only timings and opaque IDs."""
    from marvin.mcp.access import LocalAccess

    app = QApplication([])
    access = LocalAccess()
    access.configure({"jobs", "system_file_metadata", "system_inventory"})
    with ExitStack() as stack:
        stack.enter_context(patch.object(RuntimePanel, "tick", lambda self: None))
        channel, peer = multiprocessing.Pipe()
        stack.callback(peer.close)
        panel = RuntimePanel(channel, access, Path(profile), Mock(), Mock(), "0"*64)
        stack.callback(panel.close)
        panel.preference("animations", False)
        panel.display({"modules": [dict(name="system", title="Система", icon="cpu", state="running",
                                        description="Test", file_scopes=[dict(id=scope, path=folder, default=True)])],
                       "pid": 1})
        panel.sync_grants()
        w = panel.window
        w.resize(1920, 1080)
        w.go("modules", "system", 0)
        w.showNormal()
        QTest.qWait(100)
        click(w, "tab-1")

        def frame(refreshed):
            deadline = time.perf_counter() + 8
            while time.perf_counter() < deadline:
                QTest.qWait(15)
                time.sleep(.005)
                result = value(visual_item(w, "fileAnalysisAnalytics"), "result")
                if result.get("error"):
                    raise AssertionError(result["error"])
                if (result.get("state") == "completed" and result.get("items")
                        and (result.get("request_id") != previous) == refreshed):
                    assert result["summary"]["file_count"] == 67
                    return result
            raise AssertionError(("missing IPC frame", result.get("state"), result.get("reason")))

        frame(False)
        started = time.perf_counter()
        click(w, "analysis-start")
        current = frame(True)
        assert not w.grabWindow().isNull()
        painted = time.perf_counter()
        print(json.dumps(dict(started=started, painted=painted, request_id=current["request_id"],
                              snapshot_id=current["snapshot_id"], timings=current["timings"],
                              coverage=current["coverage"], memory=current["memory"])), flush=True)


def run():
    app = QApplication([])
    with ExitStack() as stack:
        if os.name == "nt" and os.getenv("MARVIN_TEST_NTFS_ROOT"):
            stack.enter_context(patch.object(tempfile, "tempdir", os.environ["MARVIN_TEST_NTFS_ROOT"]))
        fixture = FileTests()
        fixture.setUp()
        files = fixture.files
        module = files.module
        module.files = files
        jobs = files.jobs
        fixture.access.configure(fixture.grants | {"system_inventory"})
        folder = fixture.root / "reports"
        folder.mkdir()
        stack.enter_context(fixture.temporary_provider(folder))
        if os.name != "nt":
            # QLocalSocket creates a filesystem entry under TMPDIR on Unix.
            stack.enter_context(patch.dict(os.environ, {"TMPDIR": str(fixture.root)}))
        scope = files.scope.select(str(folder))
        projects = folder / "Projects"
        projects.mkdir()
        archive = projects / "Archive"
        archive.mkdir()
        (archive / "archive.zip").write_bytes(b"archive"*200)
        for i in range(64):
            (projects / f"resource-{i:03}.bin").write_bytes(b"fixture"*(i+1))
        (folder / "reference.txt").write_text("reference")
        old_temp = folder / "expired.tmp"
        old_temp.write_bytes(b"temporary"*10)
        os.utime(old_temp, (time.time()-9*86400,)*2)

        loop = asyncio.new_event_loop()
        stack.callback(loop.close)
        thread = stack.enter_context(ThreadPoolExecutor(max_workers=1))
        thread.submit(loop.run_forever)
        stack.callback(loop.call_soon_threadsafe, loop.stop)

        def core(coro):
            return asyncio.run_coroutine_threadsafe(coro, loop).result(timeout=12)

        def cleanup_fixture():
            while fixture._cleanups:
                function, args, kwargs = fixture._cleanups.pop()
                result = function(*args, **kwargs)
                if python_inspect.isawaitable(result):
                    core(result)
        stack.callback(cleanup_fixture)
        core(jobs.start())
        stack.callback(lambda: core(jobs.stop()))
        # Use the production IPC handshake, command validation, dispatcher,
        # panel worker and Qt signals for the timed interval. Only this command
        # is admitted by the disposable fixture.
        async def open_ipc():
            host = SimpleNamespace(is_alive=lambda: True, panel_token="0" * 64)
            registry = SimpleNamespace(modules={"system": module})
            management = Management(jobs.profile, None, host, None, registry, jobs)

            async def dispatch(command):
                if not isinstance(command, FileAnalysisView):
                    raise ValueError("permission_denied")
                return await management.handle(command)

            server = ipc.Server(jobs.profile, dispatch)
            server.start()
            return server

        server = core(open_ipc())
        stack.callback(lambda: core(server.close()))
        previous = core(files.submit(".", "previous", scope))
        deadline = time.monotonic()+8
        while jobs.get(previous)["state"] != "succeeded":
            assert time.monotonic() < deadline, jobs.get(previous)
            time.sleep(.02)

        stack.enter_context(patch.object(RuntimePanel, "tick", lambda self: None))
        channel, peer = multiprocessing.Pipe()
        stack.callback(peer.close)
        panel = RuntimePanel(channel, fixture.access, jobs.profile, Mock(), Mock(), "0"*64)
        stack.callback(panel.close)
        panel.preference("animations", False)
        panels = [dict(name="system",title="Система",icon="cpu",state="running",
                       description="Оборудование, ресурсы и состояние Windows",file_scopes=files.scope.list())]
        panel.display({"modules":panels, "pid":1})
        panel.sync_grants()
        reads, plans = [], []
        visual_state = None
        observations = []
        review = Mock()
        panel.reviewPlan = review

        def request(op, args=None, callback=None, **options):
            try:
                if op == "file_analysis":
                    reads.append(dict(args))
                    command = FileAnalysisView(op=op, panel_token="0"*64, **args)
                    result = presentation(visual_state) if visual_state else core(analysis_view(module, command))
                    observations.append((result.get("state"), result.get("reason")))
                elif op == "local_file_action":
                    plans.append(dict(args))
                    result = core(file_action(module, LocalFileAction(op=op,panel_token="0"*64,**args)))
                else:
                    result = {}
            except ValueError as error:
                result = {"error":str(error)}
            if callback:
                QTimer.singleShot(0, lambda: callback(result))
        panel.request = request
        w = panel.window
        w.setMaximumWidth(8192)
        w.setMaximumHeight(8192)
        w.resize(1920,1080)
        w.go("modules","system",0)
        w.showNormal()

        def settle(predicate, detail, timeout=8):
            end = time.monotonic()+timeout
            while time.monotonic() < end:
                QTest.qWait(25)
                if predicate():
                    return
            raise AssertionError((detail, observations[-8:], state().get("error"), bool(value(page(), "ticket"))))

        def page():
            return visual_item(w, "fileAnalysisAnalytics")

        def state():
            return value(page(),"result")

        QTest.qWait(100)
        click(w,"tab-1")
        settle(lambda: value(page(),"requestId")==previous and bool(state().get("summary")), "completed RAM view")
        click(w,"fileScopeChoice")
        QTest.qWait(40)
        click(w,"fileScopeChoice-option-1")
        settle(lambda: value(page(),"selection")==scope, "selected approved scope")
        assert "Доступ к показанным объектам проверен" in visual_item(w, "analysis-history").property("text")
        interval = visual_item(w, "analysis-snapshot-time").property("text")
        assert "Обход" in interval and " — " in interval, interval
        snapshot = state()["snapshot_id"]
        assert state()["summary"]["file_count"] == 67, state()

        # Native children and global directory rank share one snapshot.
        rows = state()["items"]
        index = next(i for i,r in enumerate(rows) if r["path"]=="Projects")
        click(w,f"analysis-row-{index}")
        click(w,"analysis-open-selected")
        settle(lambda: value(page(),"directory")=="Projects" and not value(page(),"ticket"), "directory drilldown")
        assert state()["snapshot_id"] == snapshot and state()["summary"]["file_count"] == 65
        click(w,"analysis-up")
        settle(lambda: value(page(),"directory")=="." and not value(page(),"ticket"), "parent")
        click(w,"analysis-mode-largest")
        settle(lambda: bool(value(page(),"largestDirectories")) and not value(page(),"ticket"), "directory ranking")
        assert "Projects\\Archive" in [r["path"] for r in state()["items"]]
        click(w,"analysis-mode-contents")
        click(w,"analysis-tab-1")
        settle(lambda: value(page(),"tab")==1 and not value(page(),"ticket"), "files tab")
        assert state()["next_offset"] == 50
        click(w,"analysis-next")
        settle(lambda: value(page(),"offset")==50 and not value(page(),"ticket"), "bounded second page")
        assert reads[-1]["revision"] > 0 and reads[-1]["offset"] == 50
        assert len(state().get("items", [])) == 17, state()
        click(w,"analysis-prev")
        click(w,"analysis-tab-2")
        settle(lambda: value(page(),"tab")==2 and not value(page(),"ticket"), "cleanup candidates")
        assert [r["path"] for r in state()["items"]] == ["expired.tmp"], state()
        click(w,"analysis-cleanup-selected")
        settle(lambda: bool(review.call_args), "candidate approval plan")
        assert plans[-1]["scan"] == previous and plans[-1]["path"] == "expired.tmp"
        assert old_temp.exists()
        assert fixture.ops.get(review.call_args.args[0]).state == "awaiting_approval"
        click(w,"analysis-tab-0")
        settle(lambda: value(page(),"tab")==0 and not value(page(),"ticket"), "tree view")

        from marvin.mcp.gateway import Gateway
        from marvin.system import file_tools

        gateway = Gateway("analysis", probe=module.probe)
        file_tools.register(gateway, files)
        with subprocess.Popen([sys.executable, __file__, "--measure", str(jobs.profile), scope, str(folder), previous],
                              stdout=subprocess.PIPE, text=True) as client:
            current_page = json.loads(client.stdout.readline())
            started, painted = current_page["started"], current_page["painted"]
            snapshot = files.analysis.snapshots[current_page["snapshot_id"]]
            if os.name == "nt" and os.getenv("MARVIN_TEST_NTFS_ROOT"):
                assert snapshot.native.historical and len(files.analysis.snapshots) == 1
                gateway_start = time.perf_counter()
                reply = core(gateway.call_tool("system_get_file_analysis",
                             dict(scope_id=scope, request_id=current_page["request_id"],
                                  view="files", name_contains="archive.zip")))
                assert isinstance(reply, tuple), reply
                wire = json.dumps(reply[1])
                finished = time.perf_counter()
                data = json.loads(wire)["data"]
                assert data["snapshot_id"] == current_page["snapshot_id"]
                assert data["summary"]["file_count"] == 67
                assert [(r["path"], r["logical_bytes"]) for r in data["items"]] == [
                    (r"Projects\Archive\archive.zip", 1400)]
                metrics = dict(fixture="NTFS VHDX / 67 files / 3 directories", renderer="QML offscreen",
                               transport="QLocalSocket + Management, in-process Gateway", external_ready=True,
                               click_to_frame_ms=1000 * (painted - started),
                               click_to_serialized_page_ms=1000 * (finished - started),
                               gateway_page_ms=1000 * (finished - gateway_start),
                               timings=current_page["timings"], coverage=current_page["coverage"],
                               memory=current_page["memory"])
                if os.getenv("MARVIN_95_CAPTURE_DIR"):
                    output = Path(os.environ["MARVIN_95_CAPTURE_DIR"])
                    output.mkdir(exist_ok=True, parents=True)
                    (output / "mit-product.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")
            assert client.wait(timeout=8) == 0

        # Hold admission, not a fabricated scan/progress. A queued refresh must
        # reconnect and cancel without losing its durable Core request.
        admission = jobs.admission_checks[KIND]
        jobs.admission_checks[KIND] = lambda *_: False
        stack.callback(jobs.admission_checks.__setitem__, KIND, admission)
        click(w,"analysis-start")
        settle(lambda: state().get("state")=="queued", "queued refresh")
        current = value(page(),"requestId")
        assert current and current != previous and state()["snapshot_id"] is None
        w.close()
        QTest.qWait(80)
        before = len(reads)
        QTest.qWait(900)
        assert len(reads)==before, "hidden panel continued polling"
        assert jobs.get(current)["state"]=="queued"
        panel.reveal()
        w.go("modules","",0)
        QTest.qWait(70)
        w.go("modules","system",0)
        settle(lambda: value(page(),"requestId")==current and state().get("state")=="queued", "reattached request")
        assert value(page(),"folder")==str(folder)
        settings = QSettings(str(jobs.profile/"system-navigation.ini"), QSettings.Format.IniFormat)
        assert settings.value("scopeId")==scope and settings.value("selectedCategory")=="files"
        assert not set(settings.allKeys())-{"scopeId","selectedCategory"}
        click(w,"analysis-cancel")
        settle(lambda: state().get("state")=="cancelled", "cancelled request")
        assert jobs.get(current)["state"]=="cancelled"
        assert [r["action"] for r in reads].count("cancel")==1

        capture_dir = os.environ.get("MARVIN_95_CAPTURE_DIR")
        if capture_dir:
            out = Path(capture_dir)
            out.mkdir(parents=True,exist_ok=True)
            panels[0].update(description="Визуальная проверка · данные синтетические",
                             file_scopes=[dict(id=scope,path="C:\\",default=True)])
            panel.display({"modules":panels,"pid":1})
            # module_rows intentionally restores the shipped description. Mark
            # this separate presentation fixture in the actual QML heading.
            panel.snapshot["modules"][0]["description"] = "Визуальная проверка · данные синтетические"
            panel.changed.emit()

            def scroll_to(name, margin=15):
                item = visual_item(w,name)
                host = visual_item(w,"pageScroll")
                point = item.mapToItem(host,QPointF(0,0))
                maximum = max(0,host.property("contentHeight")-host.height())
                host.setProperty("contentY",min(maximum,max(0,host.property("contentY")+point.y()-margin)))

            def capture(theme, label, width=1920, height=1080, anchor=None):
                panel.preference("assistant",theme)
                w.resize(width,height)
                QTest.qWait(80)
                visual_item(w,"pageScroll").setProperty("contentY",0)
                if anchor:
                    scroll_to(anchor,50 if anchor=="analysis-table" else 15)
                QTest.qWait(100)
                assert w.grabWindow().save(str(out/f"{theme}-{label}-{width}.png"))
                frame = visual_item(w,"fileAnalysisAnalytics")
                assert frame.width() <= visual_item(w,"pageScroll").width()+1

            for mode in ("completed","running","partial","deferred","empty","expired","cancelled"):
                visual_state = mode
                page().reset()
                settle(lambda: state().get("state")==("completed" if mode=="partial" else mode), "presentation "+mode)
                for theme in ("marvin","covas"):
                    capture(theme,mode)
                if mode=="completed":
                    for theme in ("marvin","covas"):
                        capture(theme,"minimum",470,350,"fileAnalysisAnalytics")
                        capture(theme,"minimum-table",470,350,"analysis-table")
                    w.resize(1920,1080)
            fixture.access.set_grant("system_file_metadata",False)
            panel.sync_grants()
            QTest.qWait(60)
            for theme in ("marvin","covas"):
                capture(theme,"denied",anchor="fileAnalysisAnalytics")
            fixture.access.set_grant("system_file_metadata",True)
            panel.sync_grants()
            visual_state = None
            panels[0].update(description="Оборудование, ресурсы и состояние Windows",file_scopes=files.scope.list())
            panel.display({"modules":panels,"pid":1})

        files.scope.revoke(scope)
        panel.display({"modules":[dict(panels[0],file_scopes=files.scope.list())],"pid":1})
        settle(lambda: value(page(),"selection")!=scope, "revoked scope")
        def selection_forgotten():
            settings.sync()
            return settings.value("scopeId") != scope
        settle(selection_forgotten, "revoked scope removed from navigation settings")
        print("File analysis QML: scope, drilldown, ranks, bounded pages, exact candidate plan, reconnect, hidden polling and cancel passed.")


if __name__ == "__main__":
    if sys.argv[1:2] == ["--measure"]:
        measure_frame(*sys.argv[2:])
    else:
        run()
