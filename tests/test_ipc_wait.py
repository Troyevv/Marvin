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

    async def client(self, op="status", **fields):
        cancel = ipc.Cancellation()
        token = ipc.panel_call.set(cancel)
        try:
            return await asyncio.to_thread(ipc.request, self.profile, op, **fields)
        finally:
            ipc.panel_call.reset(token)

    async def test_disconnect_does_not_repeat_or_transfer_a_late_effect(self):
        entered, release = asyncio.Event(), asyncio.Event()

        async def handler(command):
            self.handled.append(command.op)
            if command.op == "disconnect":
                entered.set()
                await release.wait()
            return {"op": command.op}

        self.server.handler = handler
        self.server.start()
        cancel = ipc.Cancellation()
        marker = ipc.panel_call.set(cancel)
        try:
            work = asyncio.create_task(asyncio.to_thread(ipc.request, self.profile, "disconnect"))
            await asyncio.wait_for(entered.wait(), 3)
            cancel.cancel()
            with self.assertRaisesRegex(ConnectionError, "ipc_cancelled"):
                await asyncio.wait_for(work, 1)
            self.assertEqual(await self.client(), {"op": "status"})
            release.set()
            self.assertEqual(await self.client(), {"op": "status"})
            self.assertEqual(self.handled, ["disconnect", "status", "status"])
        finally:
            release.set()
            ipc.panel_call.reset(marker)
            await self.stop()

    async def test_abandoned_work_stays_bounded_and_drains_during_shutdown(self):
        admitted = asyncio.Queue()
        release = asyncio.Event()
        effects = []

        async def handler(command):
            admitted.put_nowait(command.op)
            await release.wait()
            effects.append(command.op)
            return {}

        self.server.handler = handler
        self.server.start()
        try:
            for _ in range(12):
                cancel = ipc.Cancellation()
                marker = ipc.panel_call.set(cancel)
                try:
                    task = asyncio.create_task(asyncio.to_thread(ipc.request, self.profile, "disconnect"))
                finally:
                    ipc.panel_call.reset(marker)
                self.assertEqual(await asyncio.wait_for(admitted.get(), 3), "disconnect")
                cancel.cancel()
                with self.assertRaisesRegex(ConnectionError, "ipc_cancelled"):
                    await asyncio.wait_for(task, 1)
            # A disconnected client cannot free capacity for another delayed effect.
            async with asyncio.timeout(3):
                while True:
                    try:
                        await self.client()
                    except ConnectionError:
                        await asyncio.sleep(.01)
                    except ValueError as exc:
                        self.assertEqual(str(exc), "runtime_busy")
                        break
                    else:
                        self.fail("overload accepted")
            self.assertTrue(admitted.empty())
            shutdown = asyncio.create_task(self.stop())
            await self.pump(lambda: not self.server.thread.is_alive())
            self.assertFalse(shutdown.done())
        finally:
            release.set()
            if self.server.thread.is_alive():
                await self.stop()
        await asyncio.wait_for(shutdown, 2)
        self.assertEqual(effects, ["disconnect"] * 12)

    async def test_hello_deadline_without_a_single_byte(self):
        endpoint = self.server.endpoint
        (self.profile / "instance.json").write_bytes(endpoint.model_dump_json().encode())
        server = QLocalServer()
        server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self.assertTrue(server.listen(endpoint.name))
        self.addCleanup(server.close)
        loop = asyncio.get_running_loop()
        start = loop.time()
        task = asyncio.create_task(self.client())
        await self.pump(server.hasPendingConnections)
        sock = server.nextPendingConnection()
        try:
            with self.assertRaisesRegex(ConnectionError, "ipc_timeout"):
                await asyncio.wait_for(task, 5)
            self.assertGreaterEqual(loop.time()-start, 2.95)
        finally:
            sock.abort()
            sock.deleteLater()

    async def test_silent_clients_cannot_block_accept_or_survive_close(self):
        self.server.start()
        silent = QLocalSocket()
        try:
            silent.connectToServer(self.server.endpoint.name)
            await self.pump(lambda: silent.bytesAvailable() > 0)
            self.assertEqual(await asyncio.wait_for(self.client(), 1), {"op": "status"})
        finally:
            await self.stop()
            silent.abort()

    async def pump(self, check):
        async with asyncio.timeout(5):
            while not check():
                self.app.processEvents()
                await asyncio.sleep(.001)

    async def test_worker_frame_limits_proof_correlation_and_disconnect(self):
        endpoint = self.server.endpoint
        (self.profile / "instance.json").write_bytes(endpoint.model_dump_json().encode())
        server = QLocalServer()
        server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self.assertTrue(server.listen(endpoint.name))
        self.addCleanup(server.close)
        for case in ("version", "proof", "id", "size", "eof", "partial", "dot", "reopen"):
            with self.subTest(case=case):
                args = dict(action="read", panel_token="a"*64) if case == "dot" else {}
                task = asyncio.create_task(self.client("dot_panel" if args else "status", **args))
                await self.pump(server.hasPendingConnections)
                sock = server.nextPendingConnection()
                try:
                    nonce = "d"*32
                    hello = ipc.Hello(version=1, nonce=nonce, proof=ipc.proof(endpoint, "server", nonce))
                    if case == "proof":
                        hello.proof = "0"*64
                    if case == "version":
                        hello.version = 2
                    frame = ipc.encode(hello)
                    sock.write(frame[:3])
                    await asyncio.sleep(.005)
                    self.assertFalse(task.done())
                    sock.write(frame[3:])
                    if case not in {"version", "proof"}:
                        requests = []
                        def receive():
                            item = ipc.read_frame(sock, ipc.Request, ipc.LIMIT)
                            if item is not None:
                                requests.append(item)
                            return bool(requests)
                        await self.pump(receive)
                        item, = requests
                        self.assertEqual(item.proof, ipc.proof(endpoint, "client", nonce))
                        answer = ipc.Reply(version=1, id=item.id, result={"data": ""})
                        if case == "dot":
                            self.assertEqual(item.command.panel_token, args["panel_token"])
                            answer.result["data"] = "x" * (ipc.DOT_REPLY_LIMIT-len(ipc.encode(answer))+4)
                        if case == "id":
                            answer.id = "0"*32
                        frame = ipc.encode(answer, ipc.DOT_REPLY_LIMIT)
                        if case == "size":
                            sock.write((ipc.REPLY_LIMIT+1).to_bytes(4, "big"))
                        elif case == "eof":
                            sock.write(frame[:7])
                            sock.disconnectFromServer()
                        else:
                            sock.write(frame[:7])
                            await asyncio.sleep(.005)
                            self.assertFalse(task.done())
                            sock.write(frame[7:])
                    await self.pump(task.done)
                    if case in {"partial", "dot", "reopen"}:
                        self.assertEqual(task.result(), answer.result)
                    else:
                        with self.assertRaisesRegex((ValueError, ConnectionError), {
                            "version": "version", "proof": "instance_changed", "id": "ipc_correlation",
                            "size": "ipc_size", "eof": "ipc_timeout"}[case]):
                            task.result()
                finally:
                    sock.abort()
                    sock.deleteLater()

    async def test_media_view_can_pass_cover_but_commands_stay_exclusive(self):
        from marvin.runtime import Management
        from types import SimpleNamespace
        reading, release = asyncio.Event(), asyncio.Event()
        order = []

        async def dispatch(cmd):
            order.append(cmd.action)
            if cmd.action == "cover":
                reading.set()
                await release.wait()

        manager = SimpleNamespace(probe_nonce=None, closing=False, maintenance=False,
                                  active=asyncio.Lock(), readers=set(), dispatch=dispatch)
        def run(action):
            cmd = ipc.MediaRequest(op="media",action=action,panel_token="b"*64)
            return asyncio.create_task(Management.handle(manager,cmd))

        cover = run("cover")
        try:
            await asyncio.wait_for(reading.wait(),1)
            await asyncio.wait_for(run("view"),1)
            skip = run("next")
            await asyncio.sleep(0)
            self.assertEqual(order,["cover","view"])
        finally:
            release.set()
            await cover
        await skip
        self.assertEqual(order,["cover","view","next"])
        self.assertFalse(manager.readers)

    async def test_writer_barrier_and_admission_recheck(self):
        from marvin.runtime import Management
        from types import SimpleNamespace
        release, reading = asyncio.Event(), asyncio.Event()
        order = []

        async def dispatch(cmd):
            order.append(cmd.op)
            if cmd.op == "audit":
                reading.set()
                await release.wait()
            if cmd.op == "disconnect":
                manager.closing = True
            return {"op": cmd.op}

        manager = SimpleNamespace(probe_nonce=None, closing=False, maintenance=False,
                                  active=asyncio.Lock(), readers=set(), status_lock=asyncio.Lock(),
                                  dispatch=dispatch)
        def run(cmd):
            return asyncio.create_task(Management.handle(manager, cmd))
        first = run(ipc.AuditPage(op="audit"))
        await reading.wait()
        self.assertEqual(await asyncio.wait_for(run(ipc.Basic(op="status")), .3), {"op": "status"})
        writer = run(ipc.Basic(op="open_ui"))
        stop = run(ipc.Basic(op="disconnect"))
        late = run(ipc.Basic(op="status"))
        await asyncio.sleep(0)
        self.assertEqual(order, ["audit", "status"])
        release.set()
        await asyncio.gather(first, writer, stop)
        with self.assertRaisesRegex(ValueError, "runtime_stopping"):
            await late
        self.assertEqual(order, ["audit", "status", "open_ui", "disconnect"])
        self.assertFalse(manager.readers)
        self.assertFalse(manager.active.locked())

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
