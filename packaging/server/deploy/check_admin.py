"""Only in the disposable Debian CI guest. Exercise the signed installer and real systemd."""
import asyncio
from contextlib import asynccontextmanager
import os
from pathlib import Path
import pty
import re
import secrets
import select
import socket
import ssl
import sys
import time

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

CONFIG = Path("/etc/marvin-server")
ORIGIN = "https://admin.marvin.localhost:18445"
PAGE = "/v1/owner/shell"
RUN = "marvin_server_run_command"


def wizard(password):
    prompts = [("Сверили ключ", "yes")] if password else []
    prompts.append(("Настроить службы", "yes"))
    if password:
        prompts.extend([("Новый секрет владельца", password), ("Повторите секрет", password)])
    prompts.extend([("Открытый ключ браузера", ""), ("Разрешить обычные команды", "no")])
    pid, fd = pty.fork()
    if not pid:
        os.execv("/bin/bash", ["bash", "qa-update", "admin"])
    buffer = b""
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        if not select.select([fd], [], [], 5)[0]:
            continue
        try:
            chunk = os.read(fd, 4096)
        except OSError:
            break
        if not chunk:
            break
        buffer += chunk
        if prompts and prompts[0][0].encode() in buffer and buffer.endswith(b"> "):
            os.write(fd, (prompts.pop(0)[1] + "\n").encode())
            buffer = b""
    else:
        raise TimeoutError
    os.close(fd)
    # No external credentials in CI. The wizard must report partial readiness.
    assert os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == 2 and not prompts, buffer[-750:]
    assert b'"identity": "unchanged"' in buffer and b'"https": "running"' in buffer


@asynccontextmanager
async def session(route):
    headers = {"X-Marvin-Origin": (CONFIG / route).read_text()}
    async with (httpx.AsyncClient(headers=headers, trust_env=False) as http,
                streamable_http_client("http://127.0.0.1:8766/mcp", http_client=http) as (rx, tx, _),
                ClientSession(rx, tx) as client):
        await client.initialize()
        yield client


async def test(password):
    resolve = socket.getaddrinfo
    socket.getaddrinfo = lambda host, *a, **kw: resolve(
        "127.0.0.1" if host in ("admin.marvin.localhost", b"admin.marvin.localhost") else host, *a, **kw)
    trust = ssl.create_default_context(cafile=str(CONFIG / "admin-ca.crt"))
    async with (asyncio.timeout(720 if sys.argv[1] == "manage" else 60), session("marvin-route") as admin,
                httpx.AsyncClient(base_url=ORIGIN, headers={"Origin": ORIGIN}, verify=trust, trust_env=False) as web):
        async def change(choice):
            page = await web.get(PAGE)
            challenge = re.search('name="challenge" value="([^"]+)"', page.text)[1]
            data = dict(choice=choice, minutes="15", challenge=challenge)
            assert (await web.post(PAGE, data=data)).status_code == 303

        async def catalogue():
            reply = await admin.call_tool("marvin_list_device_tools", {"device_id": device})
            assert not reply.isError
            return reply.structuredContent

        async def run():
            page = await catalogue()
            assert RUN in page["tools"] and "marvin_server_get_shell_operation" in page["tools"]
            assert "marvin_list_devices" in {t.name for t in (await admin.list_tools()).tools}
            args = dict(command="id -un", cwd="/", timeout_seconds=15, idempotency_key=secrets.token_hex(16))
            reply = await admin.call_tool("marvin_call_device_tool", dict(
                device_id=device, tool_name=RUN, expected_revision=page["catalogue_revision"], arguments=args))
            assert not reply.isError, reply.structuredContent
            receipt = reply.structuredContent["data"]
            while True:
                result = await admin.call_tool("marvin_server_get_shell_operation",
                                               {"operation_id": receipt["operation_id"]})
                data = result.structuredContent["data"]
                if data["state"] not in {"approved", "running"}:
                    break
                await asyncio.sleep(.2)
            assert data["exit_code"] == 0 and data["stdout"].strip() == "marvin-shell", data
            print("Unified Gateway, systemd id -un = marvin-shell OK", sys.argv[1])

        device = (await admin.call_tool("marvin_server_get_info", {})).structuredContent["device_id"]
        args = dict(command="true", cwd="/", timeout_seconds=15, idempotency_key=secrets.token_hex(16))
        if sys.argv[1] == "manage":
            assert (await web.post(PAGE, data={"secret": password})).status_code == 303
            mobile = f"https://{sys.argv[2]}:18446"
            cert = ssl.create_default_context(cafile=str(CONFIG / "mobile-ca.crt"))
            async with httpx.AsyncClient(base_url=mobile, headers={"Origin": mobile}, verify=cert, trust_env=False) as phone:
                assert (await phone.post(PAGE, data={"secret": password})).status_code == 303
                assert "Доверенные устройства" in (await phone.get(PAGE)).text
                print("Private HTTPS owner login OK")
            await change("admin")
            name = "marvin_server_administer"
            tools = await catalogue()
            assert name in tools["tools"]
            request = dict(steps=[dict(action="ensure", component="n8n")], idempotency_key="vm-ensure")
            reply = await admin.call_tool("marvin_call_device_tool", dict(
                device_id=device, tool_name=name, expected_revision=tools["catalogue_revision"], arguments=request))
            assert not reply.isError, reply.structuredContent
            oid = reply.structuredContent["data"]["operation_id"]
            while True:
                result = await admin.call_tool("marvin_server_get_shell_operation", {"operation_id": oid})
                data = result.structuredContent["data"]
                if data["state"] not in ("approved", "running"):
                    break
                await asyncio.sleep(1)
            assert data["exit_code"] == 0 and "ready" in data["stdout"], data
            print("Gateway managed n8n installation OK")
            await change("revoke_admin")
            assert name not in (await catalogue())["tools"]
            await run()
            return
        if sys.argv[1] == "grant":
            assert RUN not in (await catalogue())["tools"]
            assert (await web.post(PAGE, data={"secret": password})).status_code == 303
            await change("once")
            await run()
            assert (await admin.call_tool(RUN, args)).isError
            await change("close")
            await change("open")
            await run()
            await change("close")
            assert (await admin.call_tool(RUN, args)).isError
            await change("always")
            await run()
        else:
            # Fresh MCP client, after service restart, without owner login.
            await run()
            if sys.argv[1] == "degraded":
                assert (await web.post(PAGE, data={"secret": password})).status_code == 303
                await change("close")
                assert RUN not in (await catalogue())["tools"]
                assert (await admin.call_tool(RUN, args)).isError
                print("Permanent permission revoked. Ordinary Gateway still available.")


if __name__ == "__main__":
    if len(sys.argv) > 1:
        asyncio.run(test(Path("/root/admin-test").read_text()))
    else:
        secret = secrets.token_hex(24)
        Path("/root/admin-test").write_text(secret)
        wizard(secret)
        wizard(None)
