"""Normal launcher -> real HTTP Gateway -> native QML paint receipt in a disposable profile."""

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pysqlite3
from PySide6.QtCore import QCoreApplication
from test_bootstrap import eventually

from marvin.core import ipc
from marvin.core.storage import Outbox, Store
from marvin.dot.service import Service
from marvin.mcp.access import LocalAccess


class DotRuntimeTest(unittest.TestCase):
    def setUp(self):
        self.application = QCoreApplication.instance() or QCoreApplication([])

    def launch(self, profile, platform="offscreen", **preferences):
        (profile / "appearance.json").write_text(json.dumps(dict(animations=False, **preferences)))
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        env = os.environ | {
            "QT_QPA_PLATFORM": platform,
            "QT_QUICK_BACKEND": "software",
            "ELITE_JOURNAL_DIR": str(profile),
        }
        log = self.enterContext(open(profile / "runtime-output", "w+b"))
        proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "marvin",
                "--profile",
                str(profile),
                "--port",
                str(port),
            ],
            cwd=profile,
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
        )

        def stop():
            try:
                if proc.poll() is None:
                    ipc.request(profile, "shutdown")
                proc.wait(15)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(5)

        self.addCleanup(stop)
        def panel_started():
            pid = ipc.request(profile, "status").get("ui_pid")
            if not pid or platform != "windows":
                return pid
            # A spawned process can still be importing Qt. Charge this to the
            # launch budget, not to the subsequent paint acknowledgement.
            import pywintypes
            import win32gui
            import win32process

            visible = []

            def visit(hwnd, _):
                try:
                    if (win32gui.IsWindowVisible(hwnd)
                            and win32process.GetWindowThreadProcessId(hwnd)[1] == pid
                            and "Центр управления" in win32gui.GetWindowText(hwnd)):
                        visible.append(hwnd)
                except pywintypes.error:
                    pass  # A window disappeared during enumeration.
                return True

            win32gui.EnumWindows(visit, None)
            return visible

        eventually(panel_started, 30)
        client = self.enterContext(
            httpx.Client(
                base_url=f"http://127.0.0.1:{port}",
                trust_env=False,
                headers={"Accept": "application/json, text/event-stream"},
                timeout=10,
            )
        )

        def rpc(method, params):
            r = client.post(
                "/mcp",
                json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
            )
            r.raise_for_status()
            return r.json()["result"]

        def tool(name, **args):
            return rpc("tools/call", {"name": name, "arguments": args})[
                "structuredContent"
            ]

        return rpc, tool

    def test_boot_publish_confirm_display_disable(self):
        profile = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with (
            closing(Store(profile, "core")) as core,
            closing(Store(profile, "dot")) as store,
        ):
            core.run(
                lambda db: db.execute("INSERT INTO module_policy VALUES ('dot',1)")
            )
            dot = Service(store, core)
            dot.configure({"allowed": ["system"], "quiet_start": 0, "quiet_end": 0})
            eid = dot.test_event()
        access = LocalAccess(profile)
        access.module("dot", True)
        for grant in ["dot_read", "dot_publish", "dot_notify", "dot_briefing_read"]:
            access.set_policy(grant, "always")
        rpc, tool = self.launch(profile)
        self.assertIn(
            "dot_get_events", [t["name"] for t in rpc("tools/list", {})["tools"]]
        )
        page = tool("dot_get_events", category="system")
        self.assertIn(eid, [e["event_id"] for e in page["events"]])
        moment = datetime.now(UTC)
        receipt = tool(
            "dot_publish_briefing",
            report={
                "version": 1,
                "briefing_id": "native",
                "generated_at": moment.isoformat(),
                "valid_until": (moment + timedelta(hours=1)).isoformat(),
                "timezone": "UTC",
                "cards": [
                    {
                        "category": "system",
                        "title": "Локальная проверка",
                        "text": eid,
                        "provenance": "local_test",
                        "observed_at": moment.isoformat(),
                        "event_ids": [eid],
                    }
                ],
            },
        )
        self.assertEqual(receipt["briefing_id"], "native")
        edition = tool("dot_get_latest_briefing")
        self.assertEqual(edition["report"]["briefing_id"], receipt["briefing_id"])
        self.assertEqual(edition["report"]["cards"][0]["event_ids"], [eid])
        self.assertEqual(len(edition["revision"]), 64)
        msg = tool(
            "marvin_show_message",
            message_id="paint",
            title="Приёмка",
            source="тест",
            content_markdown=eid,
            notification={
                "category": "system",
                "expires_at": (moment + timedelta(minutes=2)).isoformat(),
            },
        )
        mid = msg["data"]["message_id"]
        def displayed():
            reply = tool("marvin_get_message_status", message_id=mid)
            self.assertIn("data", reply, f"marvin_get_message_status code={reply.get('code')}")
            return reply["data"]["delivery"] == "displayed"

        eventually(displayed, 15)
        ipc.request(profile, "module", name="dot", running=False)
        self.assertEqual(tool("dot_get_events")["code"], "permission_denied")
        self.assertNotIn(
            "dot_get_events", [t["name"] for t in rpc("tools/list", {})["tools"]]
        )
        self.assertIn(
            "system_prepare_probe_markers",
            [t["name"] for t in rpc("tools/list", {})["tools"]],
        )

    def test_steam_failed_paint_write_does_not_repeat_or_block_following_alert(self):
        profile = Path(self.enterContext(tempfile.TemporaryDirectory()))
        steam = "local:steam:" + "a" * 64
        following = "local:alert-" + "b" * 32
        with closing(Store(profile, "core")) as core:
            for mid in (steam, following):
                Outbox(core).accept(mid, json.dumps(dict(
                    origin="local_rule", source="Steam" if mid == steam else "System",
                    title="Уведомление", content_markdown="Проверка", priority="info",
                    expires_at=time.time() + 600,
                )), lambda: None)
            # Fail only the first notification's durable paint. The second must
            # reach the real Qt window while the first is still queued in SQLite.
            core.run(lambda db: db.execute("""
                CREATE TRIGGER hold_receipt BEFORE UPDATE OF delivery ON messages
                WHEN OLD.id GLOB 'local:steam:*' AND NEW.delivery='displayed'
                BEGIN SELECT RAISE(ABORT, 'receipt unavailable'); END
            """))
        self.launch(profile, duration=3, typingEnabled=False)
        with closing(Store(profile, "core")) as core:
            box = Outbox(core)
            eventually(lambda: box.status(following).delivery in ("displayed", "expired"), 20)
            self.assertEqual(box.status(steam).delivery, "queued")
            core.run(lambda db: db.execute("DROP TRIGGER hold_receipt"))
            eventually(lambda: box.status(steam).delivery == "expired", 20)
            self.assertEqual(dict(core.db.execute(
                "SELECT object_id,count(*) FROM audit WHERE event='dot.displayed' GROUP BY object_id"
            )), {steam: 1, following: 1})

    def test_disabled_dot_still_displays_one_local_memory_alert(self):
        profile = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with closing(Store(profile, "core")) as core, closing(Store(profile, "dot")) as store:
            core.run(lambda db: db.execute("INSERT INTO module_policy VALUES ('dot',0)"))
            Service(store, core).configure({
                "monitoring": True,
                "rule": {"threshold": 1, "duration": 0, "hysteresis": 1, "cooldown": 30},
            })
        rpc, tool = self.launch(profile, "windows" if os.name == "nt" else "offscreen")
        self.assertNotIn("dot_get_events", [t["name"] for t in rpc("tools/list", {})["tools"]])
        self.assertEqual(tool("dot_get_events")["code"], "permission_denied")
        # The protected panel stores its paint acknowledgement durably. Observe
        # that receipt without granting a remote client access to the history.
        uri = (profile / "core.sqlite").resolve().as_uri() + "?mode=ro"
        with closing(pysqlite3.connect(uri, uri=True)) as reader:
            def receipts():
                return reader.execute("""
                    SELECT m.delivery, (SELECT count(*) FROM audit a
                        WHERE a.event='dot.displayed' AND a.object_id=m.id)
                    FROM messages m WHERE m.id LIKE 'local:alert-%'
                    AND json_extract(m.payload,'$.origin')='local_rule'
                """).fetchall()

            try:
                eventually(lambda: receipts() == [("displayed", 1)], 15)
            except AssertionError as exc:
                self.fail(f"Expected one painted local alert, got (delivery, acknowledgements) {receipts()}: {exc}")
