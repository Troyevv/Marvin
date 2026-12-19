"""Exercise the actual local listener, including the check-to-sleep boundary."""

import asyncio
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QEventLoop, QThread, QTimer
from PySide6.QtNetwork import QLocalServer, QLocalSocket

from marvin.core import ipc


class ListenerTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    async def asyncSetUp(self):
        self.profile = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.handled = []

        async def handle(command):
            self.handled.append(command.op)
            return {"op": command.op}

        self.server = ipc.Server(self.profile, handle)

    async def stop(self):
        await self.server.close()
        self.assertFalse(self.server.thread.is_alive())
        self.assertFalse((self.profile / "instance.json").exists())

    async def test_dot_reply_failure_is_correlated_bounded_and_private(self):
        from unittest.mock import Mock

        sock = Mock()
        sock.write.side_effect = len
        sock.bytesToWrite.return_value = 0
        key = "a" * 32
        large = ipc.Reply(version=1, id=key, result={"private": "x" * ipc.REPLY_LIMIT})
        with self.assertRaisesRegex(ValueError, "ipc_size"):
            ipc.send(sock, large)
        sock.write.assert_not_called()
        with patch.object(ipc, "DOT_REPLY_LIMIT", ipc.REPLY_LIMIT), self.assertLogs("marvin.core.ipc") as logs:
            for _ in range(2):
                self.server.send_dot_reply(sock, large)
                frame = sock.write.call_args.args[0]
                self.assertEqual(int.from_bytes(frame[:4], "big"), len(frame) - 4)
                self.assertEqual(ipc.Reply.model_validate_json(frame[4:]),
                                 ipc.Reply(version=1, id=key, error="ipc_size"))
        self.assertEqual([r.getMessage() for r in logs.records], ["dot_panel stage=encode code=ipc_size"])
        self.server.send_dot_reply(sock, large)
        self.assertEqual(ipc.Reply.model_validate_json(sock.write.call_args.args[0][4:]), large)

    async def test_idle_listener_dispatches_events_and_serves_outside_loop(self):
        dispatched = threading.Event()
        depths = []
        waits = []
        closed = []

        class Listener(QLocalServer):
            def listen(self, name):
                result = super().listen(name)

                def idle():
                    depths.append(QThread.currentThread().loopLevel())
                    dispatched.set()

                QTimer.singleShot(0, self, idle)
                return result

            def waitForNewConnection(self, timeout):
                waits.append(timeout)
                return super().waitForNewConnection(timeout)

            def nextPendingConnection(self):
                sock = super().nextPendingConnection()
                if sock is not None:
                    depths.append(QThread.currentThread().loopLevel())
                    sock.destroyed.connect(lambda: closed.append(True))
                return sock

        with patch.object(ipc, "QLocalServer", Listener):
            self.server.start()
            try:
                self.assertTrue(await asyncio.to_thread(dispatched.wait, 2), "idle Qt event starved")
                # Each client waits in Qt, so keep its GIL separate from the server.
                await asyncio.gather(*(asyncio.to_thread(
                    subprocess.run, [sys.executable, __file__, str(self.profile)],
                    check=True, timeout=20,
                ) for _ in range(3)))
            finally:
                await self.stop()
        self.assertEqual(self.handled, ["status"] * 3)
        self.assertEqual(depths, [1] + [0] * 6)
        self.assertEqual(waits, [])
        self.assertEqual(len(closed), 6)

    async def test_close_between_stop_check_and_exec(self):
        entering, proceed, watchdog = threading.Event(), threading.Event(), threading.Event()

        class PausedLoop(QEventLoop):
            def exec(self):
                entering.set()
                if not proceed.wait(5):
                    raise AssertionError("missing close")

                def rescue():
                    watchdog.set()
                    self.quit()

                QTimer.singleShot(2000, self, rescue)
                return super().exec()

        with patch.object(ipc, "QEventLoop", PausedLoop, create=True):
            self.server.start()
            try:
                self.assertTrue(await asyncio.to_thread(entering.wait, 2), "no event wait")
            finally:
                # close() signals the worker before its first await. Only then
                # allow exec() to start, where a direct quit() would be lost.
                asyncio.get_running_loop().call_soon(proceed.set)
                await self.stop()
        self.assertFalse(watchdog.is_set(), "lost stop notification")


if __name__ == "__main__":
    app = QCoreApplication([])
    profile = Path(sys.argv[1])
    sock = QLocalSocket()
    endpoint = ipc.Endpoint.model_validate_json((profile / "instance.json").read_bytes())
    sock.connectToServer(endpoint.name)
    if not sock.waitForConnected(1500):
        raise ConnectionError("client could not connect")
    ipc.receive(sock, ipc.Hello, 3)
    sock.abort()
    if ipc.request(profile, "status") != {"op": "status"}:
        raise AssertionError("failed to reconnect after abort")
