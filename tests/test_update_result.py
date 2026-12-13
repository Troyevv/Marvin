import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from marvin.updates import transaction as tx
from marvin.updates.result import dot_state, present
from marvin.updates.service import Updates


class UpdateResult(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.op = dict(previous="v1.0.0", target="v1.1.0", channel="Stable", time=1780151100,
                       phase="commit", outcome="installed", running=["system"], stores=["core"], id="a"*32)
        self.args = dict(current="v1.1.0", core=True, ui=True, profile=True, stores=["core"],
                         modules=[dict(name="system", state="running"), dict(name="dot", state="stopped")],
                         tunnel=dict(configured=False), subscriptions=[])

    def test_only_confirmed_ready(self):
        self.assertEqual(present(self.op, **self.args)["status"], "ready")
        for changed, expected in [
            (dict(current="v1.0.0"), "error"), (dict(core=False), "waiting"), (dict(ui=False), "waiting"),
            (dict(profile=False), "partial"), (dict(stores=[]), "partial"),
            (dict(modules=[dict(name="system", state="starting")]), "waiting"),
            (dict(modules=[dict(name="system", state="degraded")]), "partial"),
            (dict(modules=[dict(name="dot", state="stopped")]), "partial"),
            (dict(modules=[dict(name="system", state="stopped", paused=True)]), "ready"),
            (dict(tunnel=dict(configured=True, phase="connecting")), "waiting"),
            (dict(tunnel=dict(configured=True, phase="degraded", process="running")), "partial"),
            (dict(tunnel=dict(configured=True, phase="connected")), "ready"),
            (dict(tunnel=dict(configured=True, phase="connected", mcp_probe="error/local")), "partial"),
            (dict(tunnel=dict(configured=True, phase="connected", client_readiness="not_ready")), "waiting"),
        ]:
            with self.subTest(changed=changed):
                self.assertEqual(present(self.op, **(self.args | changed))["status"], expected)

    def test_dot_lease_precedes_apparent_registration(self):
        self.assertEqual(dot_state(dict(state="permission_error"))[0], "off")
        self.assertEqual(dot_state(dict(state="permission_error", approved=True))[0], "error")
        self.assertEqual(dot_state(dict(state="registered", subscribed=True))[0], "ok")
        self.assertEqual(dot_state(dict(state="delivery_error", subscribed=True))[0], "error")
        self.assertEqual(dot_state(dict(state="verifying"))[0], "waiting")
        self.args["modules"][1]["state"] = "running"
        for state in ("expired", "registered", "restore_required", "permission_error"):
            self.args["subscriptions"] = [dict(state="idle"), dict(state=state, lease_expires_at=1, subscribed=True),
                                          dict(state="registered", subscribed=True)]
            result = present(self.op, **self.args)
            self.assertEqual(result["status"], "partial")
            self.assertIn("Dot · Сводки: Подписка истекла", result["diagnostic"])
            self.args["subscriptions"][1] = dict(state="registered", subscribed=True)
            self.assertEqual(present(self.op, **self.args)["status"], "ready")

    def test_report_is_an_allowlist(self):
        secret = "C:/Users/Alice/https://user:token@host/?key=secret"
        self.op.update(channel=secret, code=secret, previous=secret, phase=secret, id=secret)
        self.args["modules"].append(dict(name=secret, error=secret, state="degraded"))
        report = present(self.op, **self.args)["diagnostic"]
        for marker in ("Alice", "token", "https:", "secret", "Users"):
            self.assertNotIn(marker, report)

    def test_journal_phases_and_rollback_are_not_success(self):
        for phase in ("waiting", "copy", "apply", "migrate", "switch", "probe", "commit"):
            outcome = "unknown" if phase == "commit" else "deferred" if phase in ("waiting", "copy") else "restored"
            op = tx.operation(Path("a"*32), dict(old=dict(version="v1.0.0"), new=dict(version="v1.1.0", channel="Stable"),
                                                 failure_code="WinError 5"), phase, outcome)
            result = present(op, **(self.args | dict(current="v1.0.0")))
            self.assertEqual(result["status"], "error")
            for marker in ("("+phase+")", "WinError 5", "Stable", "v1.0.0 → v1.1.0", "UTC", "Дальше:", "a"*32):
                self.assertIn(marker, result["diagnostic"])

    async def test_old_worker_and_recovery_keep_one_receipt(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.multiple(tx, WORK=root, CURRENT=root, JOURNAL=root / "journal", installed=lambda: False))
        service = Updates(Mock(), 8765)
        service.enabled = True
        service.view["current"] = self.args["current"]
        service.path = root / "preferences.json"
        txn = root / self.op["id"]
        txn.mkdir()
        tx.write(root / "last.json", dict(id=txn.name))
        tx.write(root / "installed.json", dict(version="v1.1.0", sha256="ok"))
        tx.write(txn / "news.json", dict(previous="v1.0.0", channel="Stable", sha256="ok"))
        tx.write(root / "result.json", dict(message="Обновление установлено", failed=""))
        await service.restore_news()
        self.assertEqual(service.operation["outcome"], "installed")
        service.action("news_seen", txn.name)
        await service.restore_news()
        self.assertFalse(service.view["whatsNew"]["pending"])
        tx.write(root / "installed.json", dict(version="v1.0.0", sha256="old"))
        self.assertIsNone(service.read_operation())
        service.view["current"] = "v1.0.0"
        self.op.update(id="b"*32, outcome="restored", phase="probe")
        tx.write(root / "result.json", dict(operation=self.op, failed="bad"))
        await service.restore_news()
        self.assertTrue(service.view["whatsNew"]["pending"])
        self.assertEqual(service.view["whatsNew"]["rows"], [])
        self.assertEqual(service.operation["outcome"], "restored")
        tx.JOURNAL.touch()
        self.assertIsNone(service.read_operation())

    async def test_insufficient_space_before_install(self):
        async def fail():
            raise OSError(28, "C:/Users/Alice/secret")
        service = Updates(Mock(), 8765)
        service.view.update(phase="preflight", target="v1.1.0")
        with self.assertLogs("marvin.updates.service"):
            await service.guard(fail())
        report = service.view["diagnostic"]
        self.assertIn("errno 28", report)
        self.assertIn("Установка не началась", report)
        self.assertNotIn("Alice", report)
