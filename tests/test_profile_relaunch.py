"""Two complete runtime/UI lifetimes with a real client, proxy and saved profile."""

import json
import os
from pathlib import Path
import socket
import queue
import subprocess
import sys
import tempfile
import time
import unittest

from marvin.core.config import prepare_profile, remember_key, save, Settings, Route
from tunnel_loopback import endpoint, command_for


@unittest.skipUnless(
    os.environ.get("MARVIN_TEST_TUNNEL_CLIENT"), "requires official tunnel-client"
)
class ProfileRelaunchTests(unittest.TestCase):
    def test_saved_profile_reconnect_and_remote_call_on_relaunch(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        profile = base / "Marvin" / "dev"
        prepare_profile(profile)
        waits = []
        with endpoint(True, poll_waits=waits) as (_, proxy_port, inbox, outbox):
            config = Settings(
                tunnel_id=("tunnel_" + "1" * 32),
                client_path=str(
                    Path(os.environ["MARVIN_TEST_TUNNEL_CLIENT"]).resolve()
                ),
                route=Route(mode="http", host="127.0.0.1", port=proxy_port),
            )
            save(profile, config.model_copy(update={
                "client_path": str(base / "missing.exe"),
                "route": config.route.model_copy(update={"mode": "socks5"}),
            }))
            env = os.environ | {
                "LOCALAPPDATA": str(base),
                "MARVIN_RELAUNCH_DIR": str(base),
                "MARVIN_RELAUNCH_PORT": str(proxy_port),
                "QT_QPA_PLATFORM": "offscreen",
                "QT_QUICK_BACKEND": "software",
                "PYTHONUTF8": "1",
            }
            if os.name == "nt":
                remember_key(profile, config.tunnel_id, "local-test-only")
                env.pop("CONTROL_PLANE_API_KEY", None)
            else:
                env["CONTROL_PLANE_API_KEY"] = "local-test-only"
            for stage in ["write", "restore"]:
                work = base / stage
                work.mkdir()
                with socket.socket() as sock:
                    sock.bind(("127.0.0.1", 0))
                    port = sock.getsockname()[1]
                with (base / "runtime-test.log").open("ab") as log:
                    child = subprocess.Popen(
                        [
                            sys.executable,
                            str(
                                Path(__file__)
                                .with_name("profile_relaunch.py")
                                .resolve()
                            ),
                            "--dev", "--profile", str(profile),
                            "--port",
                            str(port),
                        ],
                        cwd=work,
                        env=env | {"MARVIN_RELAUNCH_STAGE": stage},
                        stdout=log,
                        stderr=log,
                    )
                    try:
                        end = time.monotonic() + 55
                        while (
                            time.monotonic() < end
                            and child.poll() is None
                            and not (base / ("ready-" + stage)).exists()
                        ):
                            time.sleep(0.06)
                        failure = base / ("failure-" + stage)
                        assert (base / ("ready-" + stage)).exists(), (
                            failure.read_text(encoding="utf8")
                            if failure.exists()
                            else "UI did not start"
                        )
                        denied = command_for(
                            "tools/call", dict(name="marvin_get_status", arguments={})
                        )
                        denied["request_id"] = "denied-" + stage
                        inbox.put(denied)
                        reply = outbox.get(timeout=32)
                        self.assertEqual(reply["request_id"], denied["request_id"])
                        self.assertIn("result", reply["resp_json"], reply)
                        refused = reply["resp_json"]["result"]
                        self.assertTrue(refused["isError"])
                        error = refused["structuredContent"]
                        self.assertEqual(error["code"], "permission_denied")
                        marker = base / ("granted-" + stage)
                        end = time.monotonic() + 32
                        while (
                            not marker.exists()
                            and time.monotonic() < end
                            and not failure.exists()
                        ):
                            time.sleep(0.04)
                        self.assertTrue(
                            marker.exists(),
                            failure.read_text(encoding="utf8")
                            if failure.exists()
                            else "No QML evidence for denial",
                        )
                        self.assertEqual(marker.read_text(), error["request_id"])
                        command = command_for(
                            "tools/call", dict(name="probe_get_state", arguments={})
                        )
                        command["request_id"] = "read-profile-" + stage
                        inbox.put(command)
                        try:
                            reply = outbox.get(timeout=32)
                        except queue.Empty:
                            details = (
                                failure.read_text(encoding="utf8")
                                if failure.exists()
                                else (base / ("ready-" + stage)).read_text()
                            )
                            self.fail(f"No response to {stage} request: {details}")
                        self.assertEqual(reply["request_id"], command["request_id"])
                        result = reply["resp_json"]["result"]
                        self.assertFalse(
                            result["isError"],
                            failure.read_text(encoding="utf8") if failure.exists()
                            else f"{stage}: {result.get('structuredContent', {}).get('code')}",
                        )
                        until = time.monotonic() + 25
                        while not (base / ("unrelated-" + stage)).exists():
                            self.assertLess(time.monotonic(), until, "Unrelated read did not reach the panel")
                            time.sleep(0.05)
                        check = command_for("tools/call", dict(name="marvin_get_status", arguments={}))
                        check["request_id"] = "setup-read-" + stage
                        inbox.put(check)
                        delivered = outbox.get(timeout=32)
                        self.assertEqual(delivered["request_id"], check["request_id"])
                        self.assertFalse(delivered["resp_json"]["result"]["isError"])
                        child.wait(timeout=55)
                        self.assertFalse(
                            failure.exists(),
                            failure.read_text(encoding="utf8")
                            if failure.exists()
                            else "",
                        )
                        self.assertEqual(child.returncode, 0)
                        self.assertTrue((base / ("done-" + stage)).exists())
                    finally:
                        if child.poll() is None:
                            child.kill()
                            child.wait()
                self.assertEqual(
                    json.loads(
                        (profile / "appearance.json").read_text(encoding="utf8")
                    ),
                    json.loads((base / "expected.json").read_text()),
                )
                import pysqlite3
                from contextlib import closing

                with closing(pysqlite3.connect(profile / "core.sqlite")) as db:
                    self.assertEqual(
                        db.execute("SELECT count(*) FROM messages").fetchone()[0], 0
                    )
                version = json.loads((base / ("ready-" + stage)).read_text())["client_version"]
                if version.startswith(("0.0.21", "0.0.13")):
                    first = "1000" if version.startswith("0.0.21") else "30000"
                    self.assertEqual(waits[:2], [[first], ["30000"]])
                persisted = Settings.model_validate_json(
                    (profile / "settings.json").read_bytes()
                )
                self.assertEqual(
                    persisted, config.model_copy(update={"connect_at_start": True})
                )


class ShutdownTests(unittest.TestCase):
    def test_external_shutdown_while_appearance_debounced_and_ipc_busy(self):
        from marvin.core import ipc
        from PySide6.QtCore import QCoreApplication

        app = QCoreApplication.instance() or QCoreApplication([])
        base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        profile = base / "Marvin" / "dev"
        prepare_profile(profile)
        appearance = profile / "appearance.json"
        appearance.write_text('{"width":402}', encoding="utf8")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        env = os.environ | {
            "LOCALAPPDATA": str(base),
            "MARVIN_RELAUNCH_DIR": str(base),
            "MARVIN_RELAUNCH_STAGE": "pending",
            "QT_QPA_PLATFORM": "offscreen",
            "QT_QUICK_BACKEND": "software",
            "PYTHONUTF8": "1",
        }
        with (base / "runtime.log").open("wb") as log:
            child = subprocess.Popen(
                [
                    sys.executable,
                    str(Path(__file__).with_name("profile_relaunch.py").resolve()),
                    "--dev", "--profile", str(profile),
                    "--port",
                    str(port),
                ],
                cwd=base,
                env=env,
                stdout=log,
                stderr=log,
            )
            try:
                end = time.monotonic() + 35
                while (
                    not (base / "ready-pending").exists()
                    and time.monotonic() < end
                    and child.poll() is None
                ):
                    time.sleep(0.025)
                self.assertTrue((base / "ready-pending").exists(), "UI failed to start")
                ipc.request(profile, "shutdown")
                self.assertEqual(child.wait(timeout=30), 0)
                self.assertEqual(json.loads(appearance.read_bytes())["width"], 611)
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait()
