"""Normal launcher -> real HTTP Gateway -> native QML paint receipt in a disposable profile."""

import os
import socket
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
from PySide6.QtCore import QCoreApplication
from test_bootstrap import eventually

from marvin.core import ipc
from marvin.core.storage import Store
from marvin.dot.service import Service
from marvin.mcp.access import LocalAccess


class DotRuntimeTest(unittest.TestCase):
    def test_boot_publish_confirm_display_disable(self):
        _app = QCoreApplication.instance() or QCoreApplication([])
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
        (profile / "appearance.json").write_text('{"animations":false}')
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        env = os.environ | {
            "QT_QPA_PLATFORM": "offscreen",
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
        eventually(lambda: ipc.request(profile, "status").get("ui_pid"), 30)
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
        eventually(
            lambda: (
                tool("marvin_get_message_status", message_id=mid)["data"]["delivery"]
                == "displayed"
            ),
            15,
        )
        ipc.request(profile, "module", name="dot", running=False)
        self.assertEqual(tool("dot_get_events")["code"], "permission_denied")
        self.assertNotIn(
            "dot_get_events", [t["name"] for t in rpc("tools/list", {})["tools"]]
        )
        self.assertIn(
            "system_prepare_probe_markers",
            [t["name"] for t in rpc("tools/list", {})["tools"]],
        )
