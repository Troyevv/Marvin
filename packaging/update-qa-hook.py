"""Loaded only by the disposable packages built by windows-update-test.ps1."""
from functools import partial
import json
import os
import sys
import time
from pathlib import Path


def release_analysis(panel, data, action, lab, evidence):
    """Drive only the installed panel's existing local analysis commands."""
    folder = (lab / "permitted-analysis").resolve()
    command = lab / "panel-action"
    task = getattr(panel, "_qa_analysis", None)
    if task is None:
        previous = (json.loads((evidence / "analyze-release-files.json").read_text(encoding="utf-8"))
                    if action == "inspect-release-files" else None)
        task = panel._qa_analysis = dict(action=action, ticket="", request_id=None,
                                        selected=False, latest=None, previous=previous)
        panel.grantPolicy("system_file_metadata", "session")
        if action == "analyze-release-files":
            panel.grantPolicy("jobs", "session")

        def finish(payload):
            receipt = dict(runtime_pid=data["pid"], scope_path=str(folder), **payload)
            (evidence / (action + ".json")).write_text(json.dumps(receipt), encoding="utf-8")
            panel.inspectionReady.disconnect(ready)
            panel._qa_analysis = None
            command.unlink()

        def ready(ticket, page):
            if ticket != task["ticket"]:
                return
            task["ticket"] = ""
            if action == "inspect-release-files":
                if task["latest"] is None:
                    if page.get("error"):
                        finish(dict(error=page["error"]))
                    else:
                        task["latest"] = page
                else:
                    finish(dict(latest=task["latest"], previous=page))
            elif page.get("error"):
                finish(dict(error=page["error"]))
            else:
                task["request_id"] = page.get("request_id") or task["request_id"]
                if page.get("state") in {"completed", "failed", "cancelled", "expired", "unverified", "resource_limit"}:
                    finish(dict(report=page))

        task["finish"] = finish
        panel.inspectionReady.connect(ready)
    assert task["action"] == action
    if task["ticket"]:
        return
    system = next(item for item in data["modules"] if item["name"] == "system")
    scope = next((item for item in system.get("file_scopes", []) if Path(item["path"]) == folder), None)
    if scope is None:
        if action == "inspect-release-files":
            task["finish"](dict(error="analysis_scope_not_restored"))
        elif not task["selected"]:
            task["selected"] = True
            panel.request("file_folder", {"path": str(folder)}, trusted=True)
        return
    fields = dict(scope_id=scope["id"], directory=".", view="children", action="read")
    if action == "inspect-release-files":
        old = task["previous"]["report"]
        if scope["id"] != old["scope_id"]:
            task["finish"](dict(error="analysis_scope_identity_changed"))
            return
        if task["latest"] is not None:
            fields["request_id"] = old["request_id"]
    elif task["request_id"]:
        fields["request_id"] = task["request_id"]
    else:
        fields.update(action="analyze", refresh=True)
    task["ticket"] = panel.inspectPage("file_analysis", fields)


def timed(phase, operation, *args, **kwargs):
    """Record only QA phase names and times, never operation arguments or results."""
    start = time.monotonic()
    ok = False
    try:
        result = operation(*args, **kwargs)
        ok = True
        return result
    finally:
        end = time.monotonic()
        record = dict(phase=phase, end=time.time(), seconds=round(end - start, 3), ok=ok)
        output = Path(os.environ["MARVIN_QA_EVIDENCE"]) / f"timing-{os.getpid()}.jsonl"
        with output.open("a", encoding="utf-8") as stream:
            print(json.dumps(record), file=stream)


def attach():
    import httpx
    from marvin.updates import feed, service
    from marvin.ui import panel
    from marvin.ui.panel import RuntimePanel

    lab = Path(os.environ["MARVIN_QA_RELEASES"]) / "control"
    evidence = Path(os.environ["MARVIN_QA_EVIDENCE"])
    # A secondary CI logon can remain in Windows' "user not present" state.
    # After the real panel defers, the driver simulates the user returning.
    shell_busy = getattr(panel, "defer_update_panel", None)
    if shell_busy is not None:
        panel.defer_update_panel = lambda: not (lab / "desktop-available").exists() and shell_busy()
    class Body(httpx.SyncByteStream):
        def __init__(self, path):
            self.path = path
        def __iter__(self):
            with self.path.open("rb") as stream:
                while chunk := stream.read(262144):
                    if stream.tell() % (4 * 1024**2) == 0:
                        time.sleep(.08)
                    yield chunk
    def fixture(request):
        if (lab / "offline").exists():
            raise httpx.ConnectError("offline recovery test", request=request)
        if request.url.host == "api.github.com":
            version = (lab / "offer").read_text()
            files = (lab.parent / version).iterdir()
            return httpx.Response(200, json=[dict(draft=False, prerelease="-preview." in version, tag_name=version,
                                                   assets=[dict(name=p.name) for p in files])])
        tag, name = request.url.path.split("/")[-2:]
        return httpx.Response(200, stream=Body(lab.parent / tag / name))
    # Keep nested operations separate from the enclosing prepare duration.
    for name in ("prepare_profile", "previous_package", "size", "validate_package", "cleanup_retired"):
        setattr(service.tx, name, partial(timed, name, getattr(service.tx, name)))
    service.download = partial(timed, "download", service.download)
    prepare = service.tx.prepare

    def timed_prepare(release, port):
        return timed("prepare:" + release.version, prepare, release, port)

    service.tx.prepare = timed_prepare
    service.client = lambda: httpx.Client(transport=httpx.MockTransport(fixture))
    def visible(item, name):
        if item.objectName() == name and item.isVisible():
            return item
        for child in item.childItems():
            found = visible(child, name)
            if found is not None:
                return found

    original = RuntimePanel.display
    def display(self, data):
        original(self, data)
        update = data.get("updates", {})
        phase = update.get("phase")
        command = lab / "panel-action"
        if not command.exists():
            return
        action = command.read_text()
        if action == "open-pr":
            if not self.window.isVisible():
                self.reveal()
                return
            self.window.go("settings", "", 4)
            button = visible(self.window.contentItem(), "openPrTesting")
            if button is not None and button.isEnabled() and not self.action:
                command.unlink()
                button.click()
            return
        if action == "finish-local":
            button = visible(self.window.contentItem(), "finishSetupLocal")
            if self.window.property("page") == "onboarding" and button is not None and button.isEnabled():
                command.unlink()
                button.click()
            return
        if action == "pause-imported":
            if not self.action:
                self.window.go("onboarding", "", 0)
                command.unlink()
                self.setupStep("account", "pause")
            return
        if action == "verify-dot-leases":
            if self.action:
                return
            phase = getattr(self, "_qa_dot_phase", "enable")
            module = next(m for m in data["modules"] if m["name"] == "dot")
            if phase == "enable":
                self._qa_dot_phase = "opening"
                self.module("dot", True)
            elif phase == "opening" and module["state"] == "running":
                self._qa_dot_phase = "reading"
                def inspected(snapshot):
                    receipt = {"manual": snapshot["subscribed"],
                               "briefing": snapshot["briefing_subscription"]["subscribed"],
                               "initiative": snapshot["initiative"]["subscription"]["subscribed"]}
                    (evidence / (action + ".json")).write_text(json.dumps(receipt), encoding="utf-8")
                    self._qa_dot_phase = "closing"
                    self.module("dot", False)
                self.request("dot_panel", {"action": "read"}, inspected, key="qa-dot-read", trusted=True)
            elif phase == "closing" and module["state"] == "stopped":
                self._qa_dot_phase = "enable"
                command.unlink()
            return
        if action in {"analyze-release-files", "inspect-release-files"}:
            release_analysis(self, data, action, lab, evidence)
            return
        if action in {"postpone-restart","restart-package"} and phase == "ready":
            if not self.window.isVisible():
                self.reveal()  # Explicit user action from the tray after choosing Later.
                return
            if action == "postpone-restart":
                if not self.window.isActive():
                    self.reveal()
                    return
                button = visible(self.window.contentItem(), "deferUpdateRestart")
            else:
                button = visible(self.window.contentItem(), "acceptUpdateRestart")
                if not button:
                    self.window.go("settings", "", 4)
                    button = visible(self.window.contentItem(), "restartPreparedUpdate")
            if button is not None and button.isEnabled():
                button.click()
                command.unlink()
            return
        if action.startswith(("news-", "rollback-")):
            theme = action.split("-")[1]
            if getattr(self, "_qa_news_action", "") != action:
                self._qa_news_action = action
                self.preference("assistant", theme)
                self.window.resize(1440, 900)
                # The installed application itself must return from the accepted update.
                # No taskbar activation, window.show() or new process in this test.
                return
            receipt = update.get("whatsNew") or {}
            button = visible(self.window.contentItem(), "continueAfterUpdate")
            if not self.window.isVisible() or not button or receipt.get("pending"):
                return
            if action.startswith("news-") and not receipt.get("rows"):
                return
            summary = update.get("result")
            if not summary or not visible(self.window.contentItem(), "updateResult"):
                return
            receipt = dict(receipt, result=summary)
            (evidence / (action + ".json")).write_text(json.dumps(receipt), encoding="utf-8")
            button.click()
            command.unlink()
            return
        if action == "confirm" and getattr(self, "_qa_confirming", False):
            return
        self.window.go("settings", "", 4)
        if action == "autostart":
            command.unlink()
            self.updateAction("autostart", "on")
        elif action in {"preview", "stable"}:
            command.unlink()
            self.updateAction("channel", action.title())
        elif action == "check":
            command.unlink()
            self.updateAction("check", "")
        elif action == "confirm" and update.get("phase") == "available":
            button = visible(self.window.contentItem(), "confirmMarvinUpdate")
            if button is not None:
                self._qa_confirming = True
                (evidence / "offer.json").write_text(json.dumps(update, ensure_ascii=False), encoding="utf-8")
                self.preference("startHidden", True)
                button.click()
                command.unlink()
    RuntimePanel.display = display


# A Start Menu recovery launch can receive Explorer's environment. Keep the
# fixture paths inside the disposable QA package across that independent launch.
config = Path(__file__).with_name("marvin-qa-paths.json")
if __name__ != "__main__" and config.is_file():
    paths = json.loads(config.read_bytes())
    os.environ["MARVIN_QA_RELEASES"] = paths["release"]
    os.environ["MARVIN_QA_EVIDENCE"] = paths["evidence"]

# CPython processes site .pth before setting the arguments to -m. Arm only
# when the packaged interpreter is inside a disposable QA installation.
if os.environ.get("MARVIN_QA_RELEASES") and "marvinapp" in str(sys.executable).lower():
    attach()


def drive_acceptance(namespace):
    """Only in the disposable bundle. Supply local candidates instead of GitHub."""

    lab = Path(os.environ["MARVIN_QA_RELEASES"]) / "control"
    session, artifacts = namespace["session"], namespace["artifacts"]
    panel_type = namespace["Acceptance"]
    mode = (lab / "pr-mode").read_text()
    artifacts.catalog = lambda root: []
    display = panel_type.display

    def observe(panel, text):
        display(panel, text)
        if panel.ended:
            return
        if not panel.loading and not panel.running and not getattr(panel, "_qa_started", False):
            panel._qa_started = True
            session.tx.write(lab / "supervisor.json", dict(pid=os.getpid()))
            if mode == "busy":
                # Hold the real Qt thread until the external driver observes deferral.
                for _ in range(900):
                    if (lab / "release-window").exists():
                        # closeAllWindows only visits QWidget instances.
                        # Close the actual QML ApplicationWindow on its GUI thread.
                        window, = (w for w in namespace["QApplication"].topLevelWindows()
                                   if w.title().startswith("Marvin · Приёмка PR"))
                        assert window.close()
                        return
                    time.sleep(.1)
                raise TimeoutError("busy acceptance")
    panel_type.display = observe


def instrument_worker(namespace):
    """Test-only synchronization at the real NTFS rename and rollback boundaries."""
    lab = Path(os.environ["MARVIN_QA_RELEASES"]) / "control"
    original_record = namespace["record"]
    def record(phase, **fields):
        state = original_record(phase, **fields)
        with (Path(os.environ["MARVIN_QA_EVIDENCE"]) / "phases.jsonl").open("a") as stream:
            print(json.dumps(dict(utc=time.time(), phase=phase, id=state["id"], worker=os.getpid())), file=stream)
        return state
    namespace["record"] = record
    original_move = namespace["move"]
    original_rollback = namespace["rollback"]

    def barrier(name):
        (lab / name).touch()
        for _ in range(1800):
            if (lab / (name + "-continue")).exists():
                return
            time.sleep(.1)
        raise TimeoutError(name)

    def move(source, destination, **options):
        original_move(source, destination, **options)
        if source == namespace["PROFILE"] and destination.name == "profile" and not (lab / "profile-gap-continue").exists():
            barrier("profile-gap")

    def rollback(txn, state):
        if (lab / "offline").exists() and not (lab / "automatic-rollback-continue").exists():
            barrier("automatic-rollback")
        return timed("rollback:" + state["new"]["version"], original_rollback, txn, state)

    for name in ("duplicate_profile", "apply", "validate_package", "finish_commit"):
        namespace[name] = partial(timed, "worker:" + name, namespace[name])
    namespace.update(move=move, rollback=rollback)


if __name__ == "__main__":
    # Only the lab packages receive instrumentation. The ordinary release never
    # imports the fixture or accepts a barrier controlled by an environment flag.
    path = Path(sys.argv[1])
    source = path.read_text(encoding="utf-8")
    entry = 'if __name__ == "__main__":'
    assert source.count(entry) == 1
    # Time only the coordinator copy in the disposable package. Do not patch
    # shutil globally or count the recursive calls as separate operations.
    copy = 'shutil.copytree(CURRENT, txn / "runner",'
    assert source.count(copy) == source.count('def prepare(release, port):') == 1
    source = source.replace(copy, 'timed("copy_runner", shutil.copytree, CURRENT, txn / "runner",')
    source = source.replace('def remove_preparation(other):', 'def remove_preparation(other):\n    from marvin_update_qa import timed')
    source = source.replace('shutil.rmtree(other)', 'timed("remove_old", shutil.rmtree, other)')
    source = source.replace('def prepare(release, port):', 'def prepare(release, port):\n    from marvin_update_qa import timed')
    path.write_text(source.replace(entry, entry + "\n    from marvin_update_qa import instrument_worker\n    instrument_worker(globals())"),
                    encoding="utf-8")
    window = path.parents[1] / "pr_testing/window.py"
    if window.is_file():
        source = window.read_text(encoding="utf-8")
        assert source.count(entry) == 1
        window.write_text(source.replace(entry, entry + "\n    from marvin_update_qa import drive_acceptance\n    drive_acceptance(globals())"),
                          encoding="utf-8")
