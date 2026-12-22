"""Install the existing owner-gated #184 services without provisioning workflows or VPN."""
import base64
import getpass
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import time

from cryptography.hazmat.primitives.asymmetric import ec

import connections
import install as core
import private_https as tls
from common import (administration, approved, managed, read, require, run, save, verify_managed)
from marvin.server.n8n.owner import derive

OWNER = "https://admin.marvin.localhost:18445"
REVIEW = "https://review.marvin.localhost:18444"
TUNNEL = "marvin-admin-tunnel.service"
LOCAL = ("marvin-shell.socket", "marvin-root.socket", "marvin-review.service")
UNITS = (*LOCAL, TUNNEL, "marvin-shell@.service", "marvin-root@.service")
CONFIG = core.CONFIG
ROUTE = CONFIG / "admin-route"
CA = "admin-ca.crt"
PINS = CONFIG / "approvers"


def identity():
    # The profile is writable by marvin. Do not follow its paths as root.
    profile = run("runuser", "-u", "marvin", "--", core.PYTHON, "-IB", "-c", """
from pathlib import Path
from hashlib import sha256
from marvin.server.runtime import read_device
p = Path('/var/lib/marvin-server/state')
print(read_device(p / 'core.sqlite'))
for name in ('access-policy.json', 'access-policy.modules.json'):
    if (p / name).exists():
        print(sha256((p / name).read_bytes()).hexdigest())
""")
    files = [core.ROUTE, Path("/etc/ssh/marvin-desktops.json"), Path("/etc/ssh/marvin-desktops.keys")]
    return profile, {path: core.digest(path) for path in files if path.exists()}


def separate(tid, key, prefix=""):
    other = CONFIG / (prefix + "tunnel.env")
    if other.exists():
        require(core.private(other)[0].decode().strip() != "CONTROL_PLANE_TUNNEL_ID=" + tid,
                "Для Linux Shell нужен отдельный tunnel ID")
    for path in (CONFIG / (prefix + "control-plane"), ROUTE, core.ROUTE):
        if path.exists():
            require(not secrets.compare_digest(key.encode(), core.private(path)[0].strip()),
                    "Используйте разные ключи туннелей и маршрутов")


def units():
    roots = core.unit_paths()
    for name in UNITS:
        suffix = name.split(".")[-1]
        for root in roots:
            require(root == core.UNITS or not os.path.lexists(root / name), "Другой источник " + name)
            for folder in (name + ".d", "marvin-." + suffix + ".d", suffix + ".d"):
                require(not any((root / folder).glob("*.conf")), "Найден drop-in для " + name)
            if "@" in name:
                require(not any(root.glob(name.replace("@.", "@?*.") + "*")), "Чужой экземпляр " + name)
        managed(core.UNITS / name, (core.CURRENT / "admin" / name).read_text(), 0o644)
    core.ctl("daemon-reload")


def stop(*, remove=False, purge=False):
    users = read("admin-accounts")
    if not users:
        return
    for name in UNITS:
        if (core.UNITS / name).exists():
            verify_managed(core.UNITS / name, 0o644)
    for name in (TUNNEL, *LOCAL):
        if (core.UNITS / name).exists():
            core.ctl("disable", "--now", name)
    if remove:
        for name in UNITS:
            (core.UNITS / name).unlink(missing_ok=True)
        (core.BASE / CA).unlink(missing_ok=True)
        if purge:
            for name, uid in users.items():
                require(core.account(name, False).pw_uid == uid, "Сменился UID " + name)
                run("userdel", name)


def running_tunnel():
    return (read("admin-local") and core.query("-p", "UnitFileState", TUNNEL) == "enabled"
            and core.query("-p", "ActiveState", TUNNEL) == "active")


def resume_tunnel():
    # Only for a planned Core pause within the same release. A new owner
    # session is still required. Never restore access after recovery/update.
    for path in (ROUTE, CONFIG / "admin-control-plane", CONFIG / "admin-tunnel.env"):
        verify_managed(path)
    verify_managed(core.UNITS / TUNNEL, 0o644)
    if core.query("-p", "UnitFileState", TUNNEL) == "enabled":
        core.ctl("start", TUNNEL)


def settings(password):
    if not ROUTE.exists():
        require(not read("admin-local"), "Утрачен ключ административного маршрута")
        managed(ROUTE, secrets.token_hex(32))
    verify_managed(ROUTE)
    key = core.private(ROUTE)[0]
    require(re.fullmatch(b"[a-f0-9]{64}", key) and key != core.private(core.ROUTE)[0],
            "Проверьте разделение маршрутов")
    if not read("admin-configured"):
        require(not os.path.lexists(core.DATA / "admin"), "Обнаружена прежняя настройка Linux Shell")
    values = {"admin-route": key, "owner.crt": core.private(CONFIG / "admin.crt")[0],
              "owner.key": core.private(CONFIG / "admin.key")[0],
              "browser.json": json.dumps(dict(bind="127.0.0.1", origin=OWNER, review_origin=REVIEW)).encode()}
    if not read("admin-configured"):
        require(password and len(password) >= 12, "Нужен секрет владельца от 12 символов")
        salt = secrets.token_bytes(16)
        values["owner-verifier"] = salt + derive(password, salt)
    # A service-controlled directory must never be written through as root.
    run("runuser", "-u", "marvin", "--", core.PYTHON, "-IB", "-c", """
import base64, json, os, stat, sys, tempfile
from pathlib import Path
os.umask(0o077)
folder = Path('/var/lib/marvin-server/admin')
files = {k: base64.b64decode(v) for k,v in json.load(sys.stdin).items()}
if not os.path.lexists(folder) and 'owner-verifier' in files:
    with tempfile.TemporaryDirectory(dir=folder.parent) as tmp:
        for name, value in files.items():
            (Path(tmp) / name).write_bytes(value)
        os.rename(tmp, folder)
if folder.lstat().st_mode != stat.S_IFDIR | 0o700 or folder.stat().st_uid != os.getuid():
    raise PermissionError
for name in set(files) | {'owner-verifier'}:
    path = folder / name
    s = path.lstat()
    if s.st_mode != stat.S_IFREG | 0o600 or s.st_nlink != 1 or s.st_uid != os.getuid():
        raise PermissionError
    if name == 'owner-verifier':
        if s.st_size != 48:
            raise PermissionError
    elif path.read_bytes() != files[name]:
        raise PermissionError
""", data=json.dumps({k: base64.b64encode(v).decode() for k,v in values.items()}).encode())
    save("admin-configured", True)


def check_https():
    tls.check("admin.marvin.localhost", 18445, "/v1/owner/shell", {200}, CA)
    tls.check("review.marvin.localhost", 18444, "/", {200}, CA)


def provision(password):
    require(Path("/sys/fs/cgroup/cgroup.controllers").is_file(), "Нужен cgroup v2")
    users = read("admin-accounts", {})
    for name in ("marvin-shell", "marvin-admin-tunnel", "marvin-review"):
        uid = core.account(name, name not in users).pw_uid
        require(users.get(name, uid) == uid, "Сменился UID " + name)
        users[name] = uid
        save("admin-accounts", users)
    units()
    tls.certificates(("admin", "review"), authority=CA, marker="admin-pki", title="Marvin local administration")
    for filename in (CA, "admin.crt", "admin.key", "review.crt", "review.key"):
        verify_managed(CONFIG / filename)
    managed(core.BASE / CA, (CONFIG / CA).read_text(), 0o644)
    managed(CONFIG / "review.json", json.dumps(dict(bind="127.0.0.1", origin=REVIEW, owner=OWNER)))
    core.directory(PINS, 0, 0o700, True)
    settings(password)
    core.ctl("enable", "--now", *LOCAL)
    if not read("admin-local"):
        env = CONFIG / "administration.env"
        if env.exists():
            verify_managed(env)
        previous = env.read_text() if env.exists() else ""
        # A manually started ordinary tunnel may intentionally be disabled
        # on boot. Keep both its runtime state and its enablement unchanged.
        active = core.query("-p", "ActiveState", core.TUNNEL) == "active"
        credentials = core.access_files(time.time_ns()) if active else None
        if active:
            core.ctl("stop", core.TUNNEL)
        core.ctl("stop", core.SERVER)
        try:
            administration(admin=True)
            core.ctl("start", core.SERVER)
            check_https()
        except BaseException:
            core.ctl("stop", core.SERVER)
            managed(env, previous)
            core.ctl("reset-failed", core.SERVER)
            core.ctl("start", core.SERVER)
            raise
        finally:
            if active:
                require(credentials == core.access_files(time.time_ns()), "Изменились реквизиты обычного MCP")
                core.ctl("start", core.TUNNEL)
        save("admin-local", True)
    for attempt in range(20):
        try:
            check_https()
            break
        except subprocess.CalledProcessError:
            if attempt == 19:
                raise
            time.sleep(0.5)


def fingerprint(point):
    require(re.fullmatch("04[a-f0-9]{128}", point), "Нужен открытый ключ P-256")
    ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), bytes.fromhex(point))
    return hashlib.sha256(point.encode()).hexdigest()


def enrolled():
    for path in PINS.iterdir():
        if re.fullmatch("[a-f0-9]{64}", path.name):
            require(fingerprint(core.private(path)[0].decode()) == path.name, "Проверьте ключ браузера")
            return True
    return False


def connect():
    env, token = CONFIG / "admin-tunnel.env", CONFIG / "admin-control-plane"
    if not env.exists() or approved("Заменить реквизиты административного подключения?"):
        tid = input("ID отдельного закрытого туннеля Linux Shell > ").strip()
        require(re.fullmatch(r"tunnel_[a-zA-Z0-9_-]{1,128}", tid), "Нужен tunnel ID")
        key = getpass.getpass("Отдельный ограниченный runtime-ключ > ")
        require(re.fullmatch(r"[!-~]{16,4096}", key), "Проверьте runtime-ключ")
        separate(tid, key)
        core.ctl("disable", "--now", TUNNEL)
        managed(token, key)
        managed(env, f"CONTROL_PLANE_TUNNEL_ID={tid}\n")
    for path in (env, token, ROUTE):
        verify_managed(path)
    separate(core.private(env)[0].decode().strip().split("=", 1)[1], core.private(token)[0].decode())
    try:
        core.ctl("start", TUNNEL)
        state = "limited"
        for _ in range(24):
            try:
                state = connections.polling(connections.health("marvin-admin-tunnel"))
                if state != "limited":
                    break
            except subprocess.SubprocessError:
                pass
            time.sleep(2)
        require(state == "running", "Нет polling административного туннеля (" + state + ")")
        core.ctl("enable", TUNNEL)
    except BaseException:
        core.ctl("disable", "--now", TUNNEL)
        raise


def report():
    result = dict(https="limited", polling="limited", root="awaiting_owner", chatgpt="unverified")
    try:
        check_https()
        result["https"] = "running"
        if enrolled():
            result["root"] = "enrolled"
        result["polling"] = connections.polling(connections.health("marvin-admin-tunnel"))
    except (ValueError, KeyError, OSError, subprocess.SubprocessError):
        pass
    return result


def setup():
    password = None
    if not read("admin-configured"):
        password = getpass.getpass("Новый секрет владельца Linux Shell от 12 символов > ")
        require(len(password) >= 12 and password == getpass.getpass("Повторите секрет > "),
                "Длина или повтор секрета неверны")
    provision(password)
    print("В Windows откройте Marvin-Forms.cmd, выберите 1. SHA-256 сертификата CA (DER)", read("admin-pki"))
    print("Сертификат", core.BASE / CA, "Подпись", REVIEW, "Сессия", OWNER + "/v1/owner/shell")
    if not enrolled():
        point = input("Создайте ключ на странице подписи. Открытый ключ браузера или Enter для пропуска > ").strip()
        if point:
            pin = fingerprint(point)
            require(approved("Отпечаток совпадает с браузером? " + pin), "Ключ не добавлен")
            managed(PINS / pin, point)
    if approved("Запустить выделенный туннель Linux Shell с автозапуском? Доступ только владельцу."):
        connect()
    print("Откройте сессию на 15 минут и обновите инструменты отдельного подключения ChatGPT.")
    state = report()
    if core.query("-p", "ActiveState", core.TUNNEL) == "active":
        try:
            state["ordinary_polling"] = connections.polling(connections.health())
        except (ValueError, KeyError, OSError, subprocess.SubprocessError):
            state["ordinary_polling"] = "limited"
    return state
