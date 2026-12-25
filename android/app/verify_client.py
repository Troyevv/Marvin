"""Temporary headless Marvin Server with the emulator's 10.0.2.2 host alias."""
import asyncio
import base64
import hashlib
from ipaddress import IPv4Interface, IPv4Address
from pathlib import Path
import socket
import tempfile
import unittest

from marvin.core.link import STATUS
from marvin.server import private_link
from marvin.server.n8n.runtime import serve
import test_link
from verify_emulator import adb, find, tap

APP = "dev.marvin.app.debug"


def open_app():
    adb("shell", "am", "start", "-W", "-n", APP + "/dev.marvin.app.Home")


def enter_link(link):
    open_app()
    tap(find("text", "Ссылка с сервера", package=APP))
    adb("shell", "input", "text", link)
    adb("shell", "input", "keyevent", "KEYCODE_BACK")
    tap(find("text", "Подключить по ссылке", exact=True, package=APP))
    tap(find("text", "Позже", exact=True, package=APP))


class RealDevice(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = test_link.Devices.asyncSetUp
    route = test_link.Devices.route
    post = test_link.Devices.post
    attach = test_link.Devices.attach

    async def transfer(self, target):
        tools = [dict(name=STATUS, read=True, grant="read", schema={}, description="Read")]
        args, session = await self.attach(0, tools)
        sequence = 0

        async def send(op, **fields):
            nonlocal sequence
            while True:
                sequence += 1
                response = await self.post(0, "files", session, sequence, result=dict(op=op, **fields))
                result = response.raise_for_status().json()["transfer"]
                self.assertNotIn("error", result)
                if not result.get("retry"):
                    return result

        async def online():
            step = 3
            while True:
                response = await self.post(0, "poll", session, step, revision=args["expected_revision"],
                                           result={"file_transfer": 1})
                response.raise_for_status()
                step += 1

        task = asyncio.create_task(online())
        try:
            async with asyncio.timeout(60):
                while not self.app.gateway.devices.sessions[args["device_id"]].files:
                    await asyncio.sleep(.1)
                raw = b"Marvin file test " * 2048
                offer = await send("offer", name="marvin-transfer.txt", size=len(raw), target=target)
                ticket = offer["id"]
                await asyncio.to_thread(lambda: tap(find("text", "Принять", exact=True, package=APP)))
                self.assertEqual((await send("wait", id=ticket))["state"], "sending")
                await send("put", id=ticket, offset=0, data=base64.b64encode(raw).decode())
                await send("finish", id=ticket, offset=len(raw), digest=hashlib.sha256(raw).hexdigest())
                self.assertEqual((await send("wait", id=ticket))["state"], "saved")
                saved = await asyncio.to_thread(adb, "exec-out", "cat", "/sdcard/Download/marvin-transfer.txt")
                self.assertEqual(saved.encode(), raw)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def test_real_android(self):
        devices = self.app.gateway.devices
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        file, pin = private_link.identity(root, IPv4Address("10.0.2.2"))
        sock = self.enterContext(socket.socket())
        sock.bind(("127.0.0.1", 8769))
        # Host sees 127.0.0.1. The emulator addresses that same socket as 10.0.2.2.
        link = private_link.PrivateLink(devices, IPv4Interface("127.0.0.1/8"), pin, 8769)
        link.host = "10.0.2.2:8769"
        devices.private_link = link
        await self.enterAsyncContext(serve(link, sock, limit_concurrency=48, ssl_certfile=str(file)))
        ticket = link.offer("shared")
        url = f"marvin://pair/{link.host}#{pin}/{ticket.server}/{ticket.invitation}/{ticket.code}"
        await asyncio.to_thread(enter_link, url)
        row, = devices.enrolled()
        self.assertFalse(ticket.active)
        self.assertEqual(row.kind, "phone")

        async def read(tool, old=None):
            async with asyncio.timeout(90):
                while True:
                    session = devices.sessions.get(row.device_id)
                    if session and session is not old and session.active and session.receiver:
                        break
                    await asyncio.sleep(.2)
            result = await self.route("call_device_tool", device_id=row.device_id, tool_name=tool,
                                      expected_revision=session.revision, arguments={})
            self.assertFalse(result.isError, result.structuredContent)
            self.assertGreater(result.structuredContent["observed_at"], 0)
            return result.structuredContent

        status = await read("marvin_get_status")
        self.assertEqual(status["device_id"], row.device_id)
        self.assertEqual(status["status"], "ok")
        tools = (await read("marvin_get_capabilities"))["tools"]
        for name in ("android_get_battery", "android_get_storage", "android_get_system_load",
                     "android_get_network", "android_get_device_info"):
            self.assertIn(name, tools)
            await read(name)
        await self.transfer(row.device_id)
        old = devices.sessions[row.device_id]
        await asyncio.to_thread(adb, "shell", "am", "force-stop", APP)
        await asyncio.to_thread(open_app)
        status = await read("marvin_get_status", old)
        self.assertEqual(status["device_id"], row.device_id)
        self.assertEqual(len(devices.enrolled()), 1)
        await asyncio.to_thread(adb, "shell", "am", "force-stop", APP)


if __name__ == "__main__":
    unittest.main()
