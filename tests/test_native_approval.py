"""Disposable Windows runner: drive the real native dialog, IPC and MCP endpoint."""

import base64
import json
import multiprocessing
import os
import socket
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import httpx
from PySide6.QtCore import QCoreApplication, QObject, QTimer
from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import QApplication
from control_center_capture import click, visual_item

from marvin import runtime
from marvin.core import ipc
from marvin.core.markers import MarkerRegistry
from marvin.ui.panel import RuntimePanel, file_decision_view


class LocalConsentRoutingTest(unittest.TestCase):
    def test_file_read_and_knowledge_archive_have_independent_local_decisions(self):
        from marvin.mcp.access import LocalAccess
        from marvin.mcp.window import PanelRequest

        access = LocalAccess()
        grants = {"edgpt_knowledge", "system_file_read"}
        access.module("desktop", False)
        access.configure(grants)
        class ConsentPanel(RuntimePanel):
            """Use the real consent and policy methods with a test channel and no window."""
            def __init__(self):
                QObject.__init__(self)
                self.access = access
                self.capture_request = None
                self.dialog = {}
                self.presented = ""
                self.channel = Mock()
                self.fixture = Mock()
                self.reply_capture = Mock()

            def set_dialog(self, data):
                self.dialog = data

        panel = ConsentPanel()
        def request(grant, identifier, payload):
            return PanelRequest(version=1, id=identifier, grant=grant, epoch=access.require(grant),
                                deadline=time.monotonic() + 60, payload=payload)

        archive = request("edgpt_knowledge", "a" * 32, {"title": "Station", "revision": "2", "entry_id": "id"})
        read = request("system_file_read", "b" * 32, {"file": "note.txt", "byte_range": "0 + 1"})
        def dispatch(req):
            panel.channel.recv_bytes.return_value = req.model_dump_json().encode()
            panel.dispatch_capture()

        dispatch(archive)
        self.assertEqual(panel.dialog["archive"], archive.payload)
        dispatch(read)
        panel.reply_capture.assert_called_once_with(read, error="busy")
        self.assertEqual(panel.capture_request, archive)
        panel.presented = read.id
        panel.resolveCapture(True)
        panel.reply_capture.assert_called_with(archive, error="permission_denied")

        dispatch(read)
        self.assertEqual(panel.dialog["file"], read.payload["file"])
        self.assertNotIn("archive", panel.dialog)
        panel.presented = read.id
        panel.resolveCapture(True)
        panel.reply_capture.assert_called_with(read)

        dispatch(archive)
        panel.presented = archive.id
        access.configure({"system_file_read"})
        panel.resolveCapture(True)
        panel.reply_capture.assert_called_with(archive, error="permission_denied")
        self.assertFalse(panel.fixture.method_calls)


class FileDecisionViewTest(unittest.TestCase):
    def test_native_identifiers_keep_all_digits_in_the_qml_view(self):
        plan = {
            "directories": [{"device": 2**64 - 1, "inode": 2**100}],
            "steps": [{"bytes": 42, "before": {"changed_ns": 2**63 + 75}}],
            "reversible": True,
        }
        view = file_decision_view(plan)
        self.assertEqual(
            view["directories"], [{"device": str(2**64 - 1), "inode": str(2**100)}]
        )
        self.assertEqual(
            view["steps"][0], {"bytes": 42, "before": {"changed_ns": str(2**63 + 75)}}
        )
        self.assertIs(view["reversible"], True)
        self.assertEqual(plan["directories"][0]["device"], 2**64 - 1)


    def test_action_center_and_dot_panel_preserve_ntfs_identifiers(self):
        inode = 2**64 - 1
        operation = {"plan": {"action": "file_changes", "directories": [{"inode": inode}]}}
        page = {"pending": 1, "items": [operation]}
        panel = Mock(window=None, tray=None, problem="")
        RuntimePanel.display(panel, {"modules": [], "action_center": page, "pending_operation": operation})
        RuntimePanel.dotAction(panel, "read", "", {})
        display = panel.request.call_args.args[2]
        display({"initiative": {"operations": page, "pending_operations": page}})

        initiative = panel.dot_data["initiative"]
        for item in (panel.snapshot["pending_operation"], panel.snapshot["action_center"]["items"][0],
                     initiative["operations"]["items"][0], initiative["pending_operations"]["items"][0]):
            self.assertEqual(item["plan"]["directories"][0]["inode"], str(inode))
        self.assertEqual(operation["plan"]["directories"][0]["inode"], inode)


def operate_panel(channel, access, profile, focus, shutdown, token, opened=None):
    app = QApplication([])
    panel = RuntimePanel(channel, access, profile, focus, shutdown, token, opened)

    def text_tree(item):
        if not item.isVisible():
            return []
        value = item.property("text")
        result = [value] if isinstance(value, str) else []
        for child in item.childItems():
            result.extend(text_tree(child))
        return result

    grant_stage = "navigate"
    last_grant_state = None
    last_file_state = None

    def shows_path(labels, expected):
        for label in labels:
            candidate = Path(label)
            try:
                if candidate.is_absolute() and candidate.samefile(expected):
                    return True
            except (OSError, ValueError):
                continue
        return False

    def tick():
        nonlocal grant_stage, last_grant_state, last_file_state
        if grant_stage != "done":
            scope = next((g["scope"] for g in panel.flags if g["name"] == "operations"), None)
            state = (grant_stage, bool(panel.snapshot), bool(panel.busy), scope, bool(panel.problem))
            if state != last_grant_state:
                print("Fixture operations (stage,snapshot,busy,scope,problem):", state, flush=True)
                last_grant_state = state
        if not panel.snapshot or panel.busy:
            return
        if not any(g["name"] == "operations" and g["enabled"] for g in panel.flags):
            # Navigation, popup layout and the access snapshot settle on separate Qt turns.
            if grant_stage == "navigate":
                panel.window.showNormal()
                panel.window.resize(1200, 820)
                panel.window.go("settings", "", 1)
                grant_stage = "open"
            elif grant_stage == "open":
                click(panel.window, "grant-operations")
                grant_stage = "select"
            elif grant_stage == "select":
                option = visual_item(panel.window, "grant-operations-option-1")
                canceled = QSignalSpy(option.canceled)
                click(panel.window, "grant-operations-option-1")
                # Losing the mouse grab cancels the press without activating
                # the choice. Never repeat a completed policy edit.
                if canceled.count():
                    print("Fixture operations selection canceled", flush=True)
                    return
                grant_stage = "await-grant"
            return
        if grant_stage == "await-grant":
            panel.window.showMinimized()
            grant_stage = "done"
        selection = profile / "file-fixture"
        if selection.is_file():
            for grant in ["system_file_changes", "system_file_read"]:
                if not any(g["name"] == grant and g["enabled"] for g in panel.flags):
                    panel.grantPolicy(grant, "session")
                    return
            folder = selection.read_text(encoding="utf-8")
            if not (profile / "scope-ready").exists():
                panel.request(
                    "file_folder",
                    {"path": folder},
                    lambda _: (profile / "scope-ready").touch(),
                    key="fixture-folder",
                    trusted=True,
                )
                return
            labels = (
                text_tree(panel.consent.contentItem())
                if panel.consent.isVisible()
                else []
            )
            text = "\n".join(labels)
            state = (
                panel.dialog.get("kind"),
                panel.consent.isVisible(),
                panel.presented == panel.consent_id(),
                "Создать текст" in labels,
                shows_path(labels, folder),
                "approved.txt" in text,
            )
            if state != last_file_state:
                print(
                    "Fixture decision (kind,visible,painted,create,folder,file):",
                    state,
                    flush=True,
                )
                last_file_state = state
            if (
                panel.dialog.get("kind") == "capture"
                and panel.presented == panel.dialog["requestId"]
            ):
                if (
                    shows_path(labels, Path(folder) / "approved.txt")
                    and "Ответ на текущий запрос MCP" in text
                ):
                    if "2 + 3" in text:
                        click(panel.consent, "approveDecision")
                    elif "1 + 4" in text:
                        click(panel.consent, "declineDecision")
                return
            if (
                panel.dialog.get("kind") == "plan"
                and panel.presented == panel.dialog["digest"]
            ):
                if state[3:] == (True, True, True):
                    click(panel.consent, "approveDecision")
                return
        if (
            panel.dialog.get("kind") == "plan"
            and panel.presented == panel.dialog["digest"]
        ):
            text = "\n".join(text_tree(panel.consent.contentItem()))
            names = ["declineDecision", "approveDecision"]
            buttons = [
                visual_item(panel.consent, name).property("text") for name in names
            ]
            slots = {step["slot"] for step in panel.dialog["plan"]["steps"]}
            rendered = {slot for slot in ("A", "B") if "MarvinR13Probe" + slot in text}
            if rendered != slots:
                return
            with (profile / "test-dialogs.jsonl").open("a", encoding="utf-8") as log:
                log.write(json.dumps([text, buttons]) + "\n")
            click(panel.consent, names[1] if "B" in slots else names[0])

    timer = QTimer(panel)
    timer.timeout.connect(tick)
    timer.start(50)
    try:
        app.exec()
    finally:
        panel.close()


def run_test_runtime(profile, port):
    if os.name == "nt":
        # The suite uses offscreen for headless tests. This scenario drives real
        # Windows consent windows and requires a presentable Qt Windows surface.
        os.environ["QT_QPA_PLATFORM"] = "windows"
        os.environ["QT_QUICK_BACKEND"] = "software"
    with (
        patch.object(runtime, "run_panel", operate_panel),
        patch.object(
            sys, "argv", ["marvin", "--profile", str(profile), "--port", str(port)]
        ),
    ):
        runtime.main()


@unittest.skipUnless(
    os.name == "nt" and os.getenv("MARVIN_TEST_MACHINE_MARKER") == "1",
    "disposable Windows runner",
)
class NativeApprovalTest(unittest.TestCase):
    def test_mcp_dialog_queue_registry_and_rollback(self):
        app = QCoreApplication.instance() or QCoreApplication([])
        self.assertIsNotNone(app)
        backend = MarkerRegistry()
        self.assertIsNone(backend.read("user", "B"))
        profile = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        proc = multiprocessing.get_context("spawn").Process(
            target=run_test_runtime, args=(profile, port)
        )
        proc.start()

        def shutdown():
            if proc.is_alive():
                try:
                    ipc.request(profile, "shutdown")
                finally:
                    proc.join(12)
                    if proc.is_alive():
                        proc.terminate()
                        proc.join(3)

        self.addCleanup(shutdown)
        client = self.enterContext(httpx.Client(trust_env=False, timeout=35))

        def call(name, args):
            response = client.post(
                f"http://127.0.0.1:{port}/mcp",
                headers={"Accept": "application/json, text/event-stream"},
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": name, "arguments": args},
                },
            )
            return response.json()["result"]

        def wait(fn):
            end = time.monotonic() + 30
            while time.monotonic() < end:
                self.assertTrue(proc.is_alive())
                try:
                    value = fn()
                    if value:
                        return value
                except httpx.ConnectError:
                    pass
                time.sleep(0.1)
            self.fail("Timed out waiting for the native approval flow")

        last_code = None

        def ready():
            nonlocal last_code
            reply = call("operations_list", {})
            if not reply["isError"]:
                return True
            code = (reply.get("structuredContent") or {}).get("code", "unknown")
            if code != last_code:
                print("Fixture operations_list error:", code, flush=True)
                last_code = code
            return False

        wait(ready)

        def execute(name, args, expected="succeeded"):
            reply = call(name, args)
            self.assertFalse(reply["isError"], reply)
            oid = reply["structuredContent"]["data"]["plan"]["operation_id"]

            previous = None

            def done():
                nonlocal previous
                op = call("operations_get", {"operation_id": oid})["structuredContent"][
                    "data"
                ]
                if op["state"] != previous:
                    print("Fixture operation", name, op["state"], flush=True)
                    previous = op["state"]
                self.assertIn(
                    op["state"],
                    ("awaiting_approval", "approved", "running", expected),
                )
                return op["state"] == expected

            wait(done)
            return oid

        oid = execute(
            "system_prepare_probe_markers",
            {
                "scope": "user",
                "slots": ["A", "B"],
                "value": 1,
                "idempotency_key": "dialog",
            },
        )
        self.assertEqual(backend.read("user", "B"), 1)
        self.assertEqual(backend.read("user", "A"), 1)
        progress = ipc.request(profile, "status")["operation_activity"][0]
        self.assertEqual(
            (progress["state"], progress["verified"], progress["total"]),
            ("succeeded", 2, 2),
        )
        execute(
            "operations_prepare_rollback",
            {"operation_id": oid, "idempotency_key": "undo"},
        )
        self.assertIsNone(backend.read("user", "B"))
        execute(
            "system_prepare_probe_markers",
            {"scope": "user", "slots": ["A"], "value": 1, "idempotency_key": "deny"},
            expected="cancelled",
        )
        self.assertIsNone(backend.read("user", "A"))
        dialogs = [
            json.loads(line)
            for line in (profile / "test-dialogs.jsonl")
            .read_text(encoding="utf-8")
            .splitlines()
        ]
        self.assertEqual(len(dialogs), 3)
        self.assertIn("MarvinR13ProbeA", dialogs[0][0])
        self.assertIn("MarvinR13ProbeB", dialogs[0][0])
        self.assertIn("После", dialogs[0][0])
        for text, buttons in dialogs:
            self.assertEqual(set(buttons), {"Подтвердить этот план", "Отклонить"})
            for field in ("Риск", "До", "Повышение прав", "Откат", "HKCU"):
                self.assertIn(field, text)

        from marvin.core.config import prepare_profile
        from marvin.core.ordinary import ordinary_access

        # An admin-created 0700 temp directory can be owned by Administrators.
        # Model a user-writable selection separately from an admin-only file.
        folder = Path(self.enterContext(tempfile.TemporaryDirectory(dir=Path.home()))).resolve()
        prepare_profile(folder)
        with ordinary_access():
            (folder / "probe").touch()
            (folder / "probe").unlink()
        import win32security as sec
        private = folder / "admin-only.txt"
        private.write_bytes(b"synthetic")
        acl = sec.ACL()
        admins = sec.CreateWellKnownSid(sec.WinBuiltinAdministratorsSid, None)
        acl.AddAccessAllowedAceEx(sec.ACL_REVISION, 0, 0x1F01FF, admins)
        sec.SetNamedSecurityInfo(str(private), sec.SE_FILE_OBJECT,
                                 sec.DACL_SECURITY_INFORMATION | sec.PROTECTED_DACL_SECURITY_INFORMATION,
                                 None, None, acl, None)
        self.assertEqual(private.read_bytes(), b"synthetic")
        with ordinary_access(), self.assertRaises(PermissionError):
            private.read_bytes()
        (profile / "file-fixture").write_text(str(folder), encoding="utf-8")
        wait(lambda: (profile / "scope-ready").is_file())
        denied = call("system_read_file", {"path": private.name, "offset": 0, "length": 3})
        self.assertTrue(denied["isError"])
        execute(
            "system_prepare_file_changes",
            {
                "idempotency_key": "native-file",
                "changes": [
                    {"method": "create_text", "path": "approved.txt", "text": "abcdef"}
                ],
            },
        )
        reply = call(
            "system_read_file", {"path": "approved.txt", "offset": 2, "length": 3}
        )
        self.assertEqual(
            base64.b64decode(reply["structuredContent"]["data"]["data"]), b"cde"
        )
        denied = call(
            "system_read_file", {"path": "approved.txt", "offset": 1, "length": 4}
        )
        self.assertTrue(denied["isError"])


@unittest.skipUnless(os.name == "nt" and os.getenv("MARVIN_TEST_MACHINE_MARKER") == "1"
                     and os.getenv("GITHUB_ACTIONS") == "true" and sys.prefix == sys.base_prefix,
                     "packaged Windows CI")
class ElevatedCommandTest(unittest.TestCase):
    def test_packaged_command_worker(self):
        """The hosted runner is already elevated. It cannot attest an interactive UAC click."""
        from contextlib import closing
        from uuid import uuid4
        import psutil
        import pywintypes
        import win32security as sec
        from win32com.shell import shell
        from marvin.core.command_plan import CommandPlan, CommandStep
        from marvin.system import command_uac as uac

        uac.require_admin()
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        def plan(command, timeout=15, admin=True, interpreter="powershell"):
            return CommandPlan(operation_id=uuid4().hex, profile="a"*64, expires=int(time.time())+120,
                               elevation=admin, risk="admin_command" if admin else "user_command",
                               steps=(CommandStep(shell=interpreter, command=command,
                                                  cwd=str(root if admin else Path(sys.executable).parent),
                                                  timeout=timeout),))

        probe = ("[Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent())"
                 ".IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)")
        with patch.object(shell, "ShellExecuteEx", side_effect=pywintypes.error(1223, "runas", "cancelled")):
            cancelled = uac._exchange(plan(probe), lambda: None, "admin")
            self.assertEqual(cancelled.status, "uac_cancelled")
        cmd = uac._exchange(plan("echo elevated", interpreter="cmd"), lambda: None, "admin")
        self.assertEqual((cmd.status, cmd.exit_code, cmd.stdout.strip()), ("exited", 0, "elevated"), cmd)
        output = uac._exchange(plan(probe + "; [Console]::Error.Write('тест'); exit 7"), lambda: None, "admin")
        self.assertEqual((output.status, output.exit_code), ("exited", 7), output)
        self.assertIn("True", output.stdout)
        self.assertIn("тест", output.stderr)
        timeout = uac._exchange(plan("Start-Sleep 30", timeout=1), lambda: None, "admin")
        self.assertEqual(timeout.status, "timeout", timeout)

        children = []
        def cancel():
            if children:
                raise ValueError("cancelled")
            pid = root / "child.pid"
            if pid.exists() and pid.stat().st_size:
                children.append(psutil.Process(int(pid.read_text(encoding="utf-8-sig"))))
                raise ValueError("cancelled")

        stopped = uac._exchange(plan("$p = Start-Process ping.exe '-n 30 127.0.0.1' -PassThru -NoNewWindow; "
                                     "[IO.File]::WriteAllText((Join-Path $pwd child.pid), [string]$p.Id); "
                                     "Start-Sleep 30"), cancel, "admin")
        self.assertEqual(stopped.status, "cancelled", stopped)
        self.assertEqual(len(children), 1)
        self.assertFalse(psutil.wait_procs(children, timeout=3)[1])
        with closing(uac._token()) as token:
            split = sec.GetTokenInformation(token, sec.TokenElevationType) == 2
        # Inspect the actual child, independently of the worker handshake. On
        # non-split hosts a medium SAFER token can still report TokenElevation.
        start = uac._ordinary
        observed = []

        def observe(exe, args):
            process = start(exe, args)
            with closing(sec.OpenProcessToken(process, 8)) as token:
                info = sec.GetTokenInformation
                sid, _ = info(token, sec.TokenIntegrityLevel)
                observed.append((info(token, sec.TokenElevation), info(token, sec.TokenElevationType),
                                 sid.GetSubAuthority(sid.GetSubAuthorityCount() - 1)))
            return process

        with patch.object(uac, "_ordinary", observe):
            ordinary = uac.dispatch(plan(probe, admin=False), lambda: None)
        print("Command linked limited token available:", split, "worker (elevated, type, integrity):",
              observed, "outcome:", ordinary.status, flush=True)
        self.assertEqual(len(observed), 1)
        elevated, kind, level = observed[0]
        self.assertLessEqual(level, 0x2000)
        if split:
            self.assertEqual(kind, sec.TokenElevationTypeLimited)
            self.assertFalse(elevated)
        if elevated:
            self.assertEqual(ordinary.status, "permission_denied", ordinary)
            self.assertIsNone(ordinary.exit_code)
        else:
            self.assertEqual((ordinary.status, ordinary.exit_code), ("exited", 0), ordinary)
            self.assertIn("False", ordinary.stdout)
        if not split:
            blocked = uac.dispatch(plan(probe), lambda: None)
            self.assertEqual(blocked.status, "permission_denied", blocked)
