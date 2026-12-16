"""First-run, staged connection, provenance and Codex consent regressions."""
import asyncio
import base64
import hashlib
import io
import json
import tarfile
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from marvin.codex import installation
from marvin.codex.setup import Setup, TEST_PROMPT
from marvin.core.component import Components
from marvin.core.config import Route, Settings, key_path, load, repair_settings, save
from marvin.core.onboarding import ConnectionCommit, Onboarding, recover_connection
from marvin.core.tunnel import Tunnel
from marvin.runtime import Management
from marvin.ui.panel import RuntimePanel


class ProfileTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_new_paused_local_and_existing_profiles(self):
        self.assertEqual(Onboarding(self.root).progress.mode, "existing")
        wizard = Onboarding(self.root, first_open=True)
        self.assertEqual(wizard.progress.mode, "new")
        with patch.dict("os.environ", {"MARVIN_UPDATE_PROBE": "update-fixture"}):
            self.assertFalse(Onboarding(self.root, first_open=True).view()["auto_open"])
        for step, mode in [("key", "paused"), ("ready", "local"), ("ready", "connected")]:
            wizard.save(step, mode)
            self.assertEqual(Onboarding(self.root, first_open=True).progress, wizard.progress)
        self.assertTrue(wizard.progress.last_chat_check)
        wizard.path.unlink()
        (self.root / "edgpt.sqlite").touch()
        self.assertEqual(Onboarding(self.root, first_open=True).progress.mode, "existing")
        self.assertFalse(wizard.path.exists())
        (self.root / "edgpt.sqlite").unlink()
        save(self.root, Settings(tunnel_id="tunnel_saved", connect_at_start=False))
        self.assertEqual(Onboarding(self.root, first_open=True).progress.mode, "existing")

    def test_unknown_fields_survive_and_damaged_progress_can_be_restarted(self):
        file = self.root / "onboarding.json"
        file.write_text('{"version":1,"mode":"active","future":true}')
        wizard = Onboarding(self.root)
        wizard.save("plugin", "paused")
        self.assertTrue(json.loads(file.read_bytes())["future"])
        file.write_bytes(b"corrupt fixture")
        wizard = Onboarding(self.root)
        with self.assertRaises(ValueError):
            wizard.save("key", "active")
        wizard.restart()
        self.assertEqual(next(self.root.glob("onboarding.previous-*.json")).read_bytes(), b"corrupt fixture")
        self.assertEqual(Onboarding(self.root).progress.mode, "active")

    def test_roll_forward_after_interrupted_key_or_settings_write(self):
        old = Settings(tunnel_id="tunnel_before", connect_at_start=False)
        new = Settings(tunnel_id="tunnel_after", connect_at_start=True)
        save(self.root, old)
        blob = b"opaque fixture for journal recovery"
        entry = ConnectionCommit(settings=new, sealed_key=base64.b64encode(blob).decode())
        journal = self.root / "connection-commit.json"
        journal.write_text(entry.model_dump_json())
        with patch("marvin.core.onboarding.save", side_effect=OSError):
            with self.assertRaises(OSError):
                entry.publish(self.root)
        self.assertTrue(journal.exists())
        recover_connection(self.root)
        self.assertEqual(load(self.root), new)
        self.assertEqual(key_path(self.root, new.tunnel_id).read_bytes(), blob)
        self.assertFalse(journal.exists())
        journal.write_text(entry.model_dump_json())
        recover_connection(self.root)
        self.assertEqual(json.loads((self.root / "settings.previous.json").read_bytes())["tunnel_id"], old.tunnel_id)

    def test_probe_handshake_leaves_panel_snapshot_alone(self):
        panel = Mock(snapshot={"onboarding": {"mode": "paused", "revision": 1}})
        before = panel.snapshot
        RuntimePanel.display(panel, {"nonce": "pending-native-commit"})
        self.assertIs(panel.snapshot, before)
        panel.changed.emit.assert_not_called()

    def test_update_waits_for_onboarding_writes(self):
        host = SimpleNamespace(
            profile=self.root, active=asyncio.Lock(), transitions={}, active_requests=0,
            trial=Mock(), components=SimpleNamespace(worker=None), requests=None,
            registry=SimpleNamespace(modules={"codex": SimpleNamespace(setup=SimpleNamespace(job=Mock()))}),
            windows=SimpleNamespace(current=None), jobs=Mock(),
        )
        host.jobs.core.run.return_value = ""
        host.trial.done.return_value = False
        self.assertIn("подключения", Management.update_blocker(host))
        host.trial.done.return_value = True
        journal = self.root / "connection-commit.json"
        journal.touch()
        self.assertIn("перезапуск", Management.update_blocker(host))
        journal.unlink()
        job = host.registry.modules["codex"].setup.job
        job.done.return_value = False
        self.assertIn("Codex", Management.update_blocker(host))
        job.done.return_value = True
        self.assertEqual(Management.update_blocker(host), "")

    def test_optional_machine_component_waits_for_explicit_install(self):
        manager = Components(self.root)
        manager.explicit_install = True
        with patch("marvin.core.component.installed", side_effect=[False, False, True]), patch("marvin.core.component.install") as install:
            manager.prepare(False)
            self.assertEqual(manager.status()["state"], "optional")
            install.assert_not_called()
            manager.prepare(True)
            install.assert_called_once()
            self.assertEqual(manager.status()["state"], "ready")

    def test_configuration_recovery_requires_consent(self):
        old = Settings(tunnel_id="tunnel_previous")
        save(self.root, old)
        save(self.root, Settings())
        file = self.root / "settings.json"
        file.write_text("damaged")
        revoke = Mock()
        with self.assertRaises(ValueError):
            repair_settings(self.root, lambda _message: False, revoke)
        revoke.assert_not_called()
        self.assertEqual(file.read_text(), "damaged")
        repair_settings(self.root, lambda _message: True, revoke)
        revoke.assert_called_once()
        self.assertEqual(load(self.root), old)
        self.assertEqual(next(self.root.glob("settings.damaged-*.json")).read_text(), "damaged")

    def test_only_matching_fresh_read_from_current_transport(self):
        client = Tunnel(self.root, 18760, "")
        client.transport_tag = "first"
        client.request_received("first", "older", "marvin_get_status")
        client.begin_check()
        client.request_finished("first", "older", "succeeded")
        for tag, tool in [(None, "marvin_get_status"), ("wrong", "marvin_get_status"), ("first", "different")]:
            client.request_received(tag, "unrelated", tool)
            client.request_finished(tag, "unrelated", "succeeded")
        self.assertIsNone(client.check_result)
        client.request_received("first", "denied", "marvin_get_status")
        client.request_finished("first", "denied", "permission_denied")
        self.assertEqual(client.check_result, "permission_denied")
        client.request_received("first", "ok", "marvin_get_status")
        client.request_finished("wrong", "ok", "succeeded")
        self.assertEqual(client.check_result, "permission_denied")
        client.request_finished("first", "ok", "succeeded")
        self.assertEqual(client.check_result, "succeeded")
        client.stop()
        self.assertFalse(client.check_armed)
        self.assertIsNone(client.check_result)

    def test_installer_checks_archive_members_and_cancellation(self):
        file = self.root / "release.tar.gz"
        payload = b"synthetic package test"
        with tarfile.open(file, "w:gz") as bundle:
            for name in ["bin/codex.exe", "../foreign"]:
                member = tarfile.TarInfo(name)
                member.size = len(payload)
                bundle.addfile(member, io.BytesIO(payload))
        folder = self.root / "candidate"
        cancel = threading.Event()
        with self.assertRaises(ValueError):
            installation.unpack(file, folder, cancel)
        with patch.object(installation, "ARCHIVE", installation.digest(file)):
            with patch.object(installation, "FILES", {"bin/codex.exe": "bad"}):
                with self.assertRaises(ValueError):
                    installation.unpack(file, folder, cancel)
            with patch.object(installation, "FILES", {"bin/codex.exe": hashlib.sha256(payload).hexdigest()}):
                installation.unpack(file, self.root / "second", cancel)
                cancel.set()
                with self.assertRaises(InterruptedError):
                    installation.unpack(file, self.root / "third", cancel)
        self.assertFalse((self.root / "foreign").exists())


class TrialTests(unittest.IsolatedAsyncioTestCase):
    async def test_verified_child_is_supervised_without_relaunch(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            old = Settings(tunnel_id="tunnel_existing")
            save(root, old)
            tunnel = Mock()
            tunnel.status.return_value = {"error": None, "channel": "connected", "process": "running"}
            host = Management(root, Mock(started=True, accepting=True, should_exit=False), Mock(), tunnel, SimpleNamespace(modules={}), None)
            host.requests = Mock()
            checking, release = asyncio.Event(), asyncio.Event()

            async def probe(port):
                checking.set()
                await release.wait()
                return True

            host.setup = SimpleNamespace(probe=probe)
            candidate = SimpleNamespace(op="check_connection", previous_id=old.tunnel_id, sealed_key="",
                                        settings=Settings(tunnel_id=old.tunnel_id, connect_at_start=True,
                                                          route=Route(mode="socks5")))
            await host.handle(candidate)
            try:
                await asyncio.wait_for(checking.wait(), 5)
                self.assertTrue(tunnel.testing)
                self.assertEqual(load(root), old)
                with self.assertRaisesRegex(ValueError, "уже выполняется"):
                    await host.handle(candidate)
                release.set()
                await host.trial
                self.assertEqual(host.trial_status, {"state": "succeeded"})
                self.assertFalse(tunnel.testing)
                self.assertEqual(load(root), candidate.settings)
                self.assertIsNotNone(host.connecting)
                self.assertFalse(host.connecting.done())
                tunnel.start.assert_called_once()
                tunnel.stop.assert_called_once()  # only the previous connection
                self.assertEqual(host.observed["channel"], "connected")
                host.requests.reset.assert_not_called()
                host.windows.access.revoke_policy.assert_not_called()
            finally:
                release.set()
                await host.cancel_trial()
                await host.disconnect()

    async def test_rejected_transport_never_launches_previous_client_or_route(self):
        old = Settings(tunnel_id="tunnel_existing", client_path="client23.exe",
                       route=Route(mode="socks5"), connect_at_start=True)
        for change in (dict(client_path="client13.exe"), dict(route=Route(mode="http"))):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                save(root, old)
                tunnel = Mock()
                tunnel.status.return_value = {"error": "HTTP 401"}
                host = Management(root, Mock(), Mock(), tunnel, SimpleNamespace(modules={}), None)
                selected = old.model_copy(update=change)
                await host.handle(SimpleNamespace(op="check_connection", previous_id=old.tunnel_id,
                                                  settings=selected, sealed_key=""))
                await host.trial
                self.assertEqual(host.trial_status["state"], "error")
                self.assertIn("HTTP 401", host.trial_status["message"])
                self.assertEqual(host.trial_status["route"], selected.route.model_dump())
                self.assertEqual(host.trial_status["client_path"], selected.client_path)
                self.assertEqual(load(root), old)
                self.assertIsNone(host.connecting)
                self.assertTrue(tunnel.user_disconnected)
                tunnel.start.assert_called_once_with(selected, host.trial_cancel, b"")

    async def test_failed_rotation_keeps_key_settings_and_old_authority(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            old = Settings(tunnel_id="tunnel_existing", connect_at_start=True)
            save(root, old)
            key_path(root, old.tunnel_id).write_bytes(b"prior blob")
            tunnel = Mock()
            tunnel.status.return_value = {"error": "HTTP 401"}
            management = SimpleNamespace(profile=root, settings=old, tunnel=tunnel, trial_cancel=threading.Event(),
                                         windows=Mock(), disconnect=AsyncMock(), connect=Mock(), setup=Mock())
            candidate = SimpleNamespace(settings=old, sealed_key=base64.b64encode(b"rejected blob").decode())
            await Management.check_connection(management, candidate)
            self.assertEqual(management.trial_status, {"state": "error", "message": "HTTP 401"})
            management.windows.access.revoke_policy.assert_not_called()
            management.connect.assert_called_once()
            self.assertFalse(tunnel.testing)
            self.assertEqual(load(root), old)
            self.assertEqual(key_path(root, old.tunnel_id).read_bytes(), b"prior blob")
            self.assertFalse((root / "connection-commit.json").exists())


class CodexSetupTests(unittest.IsolatedAsyncioTestCase):
    async def test_login_matches_identity_and_keeps_credentials_with_official_client(self):
        client = AsyncMock()
        client.identity.side_effect = [("none", None), ("chatgpt", "account")]
        client.rpc.return_value = {"loginId": "current", "authUrl": "https://auth.openai.com/authorize?state=fixture"}
        client.events = asyncio.Queue()
        manager = AsyncMock()
        manager.__aenter__.return_value = client
        setup = Setup(SimpleNamespace(new_client=lambda: manager))
        task = asyncio.create_task(setup.login())
        await asyncio.sleep(0)
        self.assertTrue(setup.view()["login_pending"])
        self.assertNotIn("authorize?", str(setup.view()))
        for identifier in ("previous", "current"):
            await client.events.put({"method": "account/login/completed", "params": {"loginId": identifier, "success": True}})
        await task
        self.assertFalse(setup.view()["login_pending"])
        client.rpc.assert_awaited_once_with("account/login/start", {"type": "chatgpt"})

    async def test_project_requires_scope_consent_and_a_separate_send(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        project = root / "project"
        project.mkdir()
        file = project / "example.md"
        file.write_text("test data")
        module = SimpleNamespace(store=SimpleNamespace(path=root / "profile/codex.sqlite"), submit=AsyncMock())
        setup = Setup(module)
        setup.store = AsyncMock()
        await setup.select(str(project))
        files = SimpleNamespace(scope=SimpleNamespace(current=lambda: (project, "v1"), selection="v1"),
                                check=Mock(return_value=1), read=AsyncMock(return_value={"data": "dGVzdCBkYXRh"}))
        outside = root / "outside.md"
        outside.touch()
        with self.assertRaises(ValueError):
            await setup.read_preview(files, str(outside))
        await setup.read_preview(files, str(file))
        self.assertEqual(setup.view()["preview"], "test data")
        module.submit.assert_not_called()
        identifier = setup.view()["preview_id"]
        files.scope.selection = "revoked"
        with self.assertRaises(ValueError):
            await setup.submit("key", identifier)
        self.assertFalse(setup.view()["preview"])
        module.submit.assert_not_called()
        await setup.select(str(project), remove=True)
        self.assertEqual(setup.project, "")
        module.submit.return_value = {"task_id": "test-task"}
        await setup.submit("first")
        await setup.submit("retry")
        self.assertEqual([c.args for c in module.submit.await_args_list], [("first", TEST_PROMPT)] * 2)
