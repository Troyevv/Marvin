"""Owner-authorized external routes. Distinguish polling from observed responses."""
import asyncio
from datetime import datetime, timezone
import json
import re
import socket
import ssl
import subprocess
import time

import httpx
import install as core
from common import approved, read, require, run, save, secret, managed


def health(service="marvin-tunnel"):
    return json.loads(run("curl", "--max-time", "3", "-fsS", "--unix-socket",
                          f"/run/{service}/health.sock", "http://localhost/health?details=true"))


def polling(snapshot):
    require(snapshot.get("schema_version") == 1, "Неизвестный формат диагностики туннеля")
    component = snapshot["components"]["control-plane"]
    detail = component.get("details", {})
    code = detail.get("last_http_status") or detail.get("http_status")
    if code == 401:
        return "runtime_key_rejected"
    if code in (403, 451):
        return "access_or_region_denied"
    if code == 429:
        return "rate_limited"
    if not detail.get("last_success") or detail.get("consecutive_failures") or component["status"] != "ok":
        return "limited"
    age = datetime.now(timezone.utc) - datetime.fromisoformat(detail["last_success"])
    return "running" if 0 <= age.total_seconds() < 90 else "limited"


def instance():
    invocation = core.query("-p", "InvocationID", core.SERVER)
    require(re.fullmatch("[a-f0-9]{32}", invocation), "Нет активного Core")
    logs = run("journalctl", "--no-pager", "-q", "-o", "cat", "_SYSTEMD_INVOCATION_ID=" + invocation)
    for line in logs.splitlines():
        if line.startswith('{"device_id":'):
            data = json.loads(line)
            if data.get("port") == 8766:
                return data
    raise ValueError("Нет записи запуска Core")


def echo_evidence():
    # Keep SQLite access under the service UID. Return only the latest validated
    # completion sequence, never a request, workflow output or database dump.
    return int(run("runuser", "-u", "marvin", "--", core.PYTHON, "-IB", "-c", """
from contextlib import closing
import pysqlite3 as sql
with closing(sql.connect("file:/var/lib/marvin-server/state/core.sqlite?mode=ro", uri=True)) as db:
    print(db.execute("SELECT coalesce(max(id), 0) FROM audit WHERE event='workflow.ok' "
                     "AND object_id GLOB 'echo_report:[0-9]*:*'").fetchone()[0])
"""))


def tunnel(config, interactive):
    enabled = core.query("-p", "UnitFileState", core.TUNNEL) == "enabled"
    if not enabled:
        require(interactive, "Вход закрыт до решения владельца")
        if "tunnel_id" in config.get("answers", {}):
            tid = config["answers"]["tunnel_id"]
            require(re.fullmatch("tunnel_[a-zA-Z0-9_-]{1,128}", tid), "Нужен выделенный tunnel ID")
            path = config.get("files", {}).get("runtime_key")
            key = secret(path) if path else config["answers"]["runtime_key"]
            require(re.fullmatch(r"[!-~]{16,4096}", key) and key.encode() != core.private(core.ROUTE)[0],
                    "Нужен отдельный runtime-ключ")
            from administration import separate
            separate(tid, key, "admin-")
            managed(core.CONFIG / "control-plane", key)
            managed(core.CONFIG / "tunnel.env", f"CONTROL_PLANE_TUNNEL_ID={tid}\n")
        core.access_files(time.time_ns())
        require(approved("Открыть внешний MCP через этот выделенный туннель с текущими правами?"),
                "Внешний вход закрыт")
    try:
        with socket.create_connection(("api.openai.com", 443), timeout=8) as tcp:
            with ssl.create_default_context().wrap_socket(tcp, server_hostname="api.openai.com"):
                pass
    except socket.gaierror:
        raise ValueError("Не разрешается DNS api.openai.com") from None
    except ssl.SSLError:
        raise ValueError("Не подтверждён TLS api.openai.com") from None
    try:
        core.ctl("start", core.TUNNEL)
        state = "limited"
        for _ in range(24):
            try:
                snapshot = health()
                state = polling(snapshot)
                if state != "limited":
                    break
            except subprocess.SubprocessError:
                pass
            time.sleep(2)
        require(state == "running", "Нет успешного polling (" + state + ")")
        if not enabled:
            core.ctl("enable", core.TUNNEL)
    except BaseException:
        if not enabled:
            core.ctl("disable", "--now", core.TUNNEL)
        raise
    local = instance()
    receipt = read("delivery")
    check_echo = bool(read("registered"))
    if check_echo and read("echo-delivery") != local["instance_id"]:
        receipt = None
    if interactive and receipt != local["instance_id"]:
        baseline = snapshot["components"]["response-delivery"]["details"].get("accepted", 0)
        sequence = echo_evidence() if check_echo else None
        print("В ChatGPT вызовите marvin_server_get_info через выбранный сервер", local["device_id"])
        if check_echo:
            print("В этом подключении выполните опубликованный echo_report один раз с меткой mvp. "
                  "После получения label=mvp и count=1 подтвердите результат идентификатором экземпляра.")
        observed = input("Вставьте возвращённый instance_id либо Enter для продолжения позже > ").strip()
        if observed and observed == local["instance_id"]:
            current = health()
            if (current["runtime"]["instance_id"] == snapshot["runtime"]["instance_id"] and
                    current["components"]["response-delivery"]["details"].get("accepted", 0) > baseline
                    and (not check_echo or echo_evidence() > sequence)):
                receipt = observed
                if check_echo:
                    save("echo-delivery", receipt)
                save("delivery", receipt)
    return dict(polling=state, tunnel="running" if receipt == local["instance_id"] else "awaiting_owner")


async def connected():
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    headers = {"X-Marvin-Origin": core.private(core.ROUTE)[0].decode()}
    async with (asyncio.timeout(10), httpx.AsyncClient(headers=headers, trust_env=False) as http,
                streamable_http_client("http://127.0.0.1:8766/mcp", http_client=http) as (rx, tx, _),
                ClientSession(rx, tx) as session):
        await session.initialize()
        result = await session.call_tool("marvin_list_devices", {})
        data = result.structuredContent or {}
        return any(device.get("available") and device["device_id"] != data["device_id"]
                   for device in data.get("devices", []))


def desktop(interactive):
    run("/usr/sbin/sshd", "-t")
    core.ctl("enable", "--now", "ssh.service")
    if interactive and approved("Открыть мастер подключения или отзыва Desktop?"):
        core.initial_setup(desktop=True)
    from marvin.server.pairing import CLIENTS, devices, configure_ssh
    active = False
    if CLIENTS.exists() and devices():
        configure_ssh()
        active = asyncio.run(connected())
    return dict(desktop="running", desktop_connected="running" if active else "awaiting_owner")
