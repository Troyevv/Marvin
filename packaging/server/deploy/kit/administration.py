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
import tempfile

from cryptography.hazmat.primitives.asymmetric import ec

import connections
import install as core
import private_https as tls
from common import (administration, approved, atomic, managed, read, require, run, save, verify_managed)
from marvin.server.n8n.owner import derive

OWNER = "https://admin.marvin.localhost:18445"
REVIEW = "https://review.marvin.localhost:18444"
LOCAL = ("marvin-shell.socket", "marvin-root.socket", "marvin-review.service")
UNITS = (*LOCAL, "marvin-shell@.service", "marvin-root@.service")
CONFIG = core.CONFIG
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


def running_tunnel():
    if core.query("-p", "ActiveState", core.TUNNEL) == "active":
        return core.access_files(time.time_ns())
    return None


def resume_tunnel(credentials):
    if credentials:
        require(credentials == core.access_files(time.time_ns()), "Изменились реквизиты MCP")
        core.ctl("start", core.TUNNEL)


def shell_slots(previous, release):
    """Update only the managed ordinary socket while Core is stopped. Keep root serialized."""
    if not read("admin-local"):
        return
    name = "marvin-shell.socket"
    path = core.UNITS / name
    old, new = ((folder / "admin" / name).read_text() for folder in (previous, release))
    if old == new:
        return
    require(old.count("MaxConnections=") == 1 and
            (old.replace("MaxConnections=1\n", "MaxConnections=4\n") == new or
             new.replace("MaxConnections=1\n", "MaxConnections=4\n") == old),
            "Непредусмотренное изменение сокета команд")
    verify_managed(path, 0o644)
    require(path.read_text() in (old, new) and core.query("-p", "FragmentPath", name) == str(path)
            and not core.query("-p", "DropInPaths", name), "Изменён сокет обычных команд")
    require(core.query("-p", "NConnections", name) == "0", "Сокет обычных команд занят")
    if path.read_text() != new:
        managed(path, new, 0o644)
    core.ctl("daemon-reload")
    if core.query("-p", "ActiveState", name) == "active":
        require(core.query("-p", "MaxConnections", name) == new.split("MaxConnections=")[1].splitlines()[0],
                "systemd не применил лимит команд")


def upgrade(record, info, *, staged=None, progress=None):
    """Keep the profile, pairing and tunnel. Only the presence directory may be added."""
    import lifecycle
    checkpoint = progress.step if progress else lambda stage: None
    if record["digest"] == info["digest"]:
        return record
    archive = Path(f"marvin-server-{info['revision']}.tar.gz")
    with tempfile.TemporaryDirectory(dir=core.BASE) as work:
        tree = staged if staged is not None else core.unpack(archive, info["digest"], Path(work))
        core.validate(tree)
        require((tree / "REVISION").read_text().strip() == info["revision"], "Неверная ревизия")
        release = core.stage(tree, info["digest"])
    previous = core.BASE / record["digest"]
    names = (core.SERVER, core.TUNNEL)
    units = core.unit_pair()
    candidate = [(release / name).read_bytes() for name in names]
    if candidate != units:
        marker = b"ReadWritePaths=/var/lib/marvin-server\n"
        added = b"RuntimeDirectory=marvin-portal-members\nRuntimeDirectoryMode=0755\n"
        require(units == [(previous / name).read_bytes() for name in names]
                and units[0].count(marker) == 1 and b"RuntimeDirectory" not in units[0]
                and candidate == [units[0].replace(marker, marker + added), units[1]],
                "Для изменения unit-файлов нужен мастер полного обновления")
    pending = core.BASE / ".next"
    require(not os.path.lexists(pending), "Проверьте незавершённое обновление")
    credentials = running_tunnel()
    before = identity()
    review = "marvin-review.service"
    restart_review = read("admin-local") and core.query("-p", "ActiveState", review) == "active"
    if credentials:
        core.ctl("stop", core.TUNNEL)
    try:
        core.ctl("stop", core.SERVER)
        checkpoint("backup")
        lifecycle.backup()
        checkpoint("publish")
        core.publish(release, pending, False, units, candidate)
        if units != candidate:
            core.ctl("daemon-reload")
        shell_slots(previous, release)
        checkpoint("start_core")
        core.ctl("start", core.SERVER)
        if restart_review:
            checkpoint("mobile")
            core.ctl("restart", review)
            if network := read("mobile-network"):
                wait_mobile(lan_address(network))
        checkpoint("identity")
        require(identity() == before, "Изменились профиль или доступ")
        checkpoint("start_tunnel")
        resume_tunnel(credentials)
        updated = dict(record, **info)
        checkpoint("verify_install")
        lifecycle.verify_install(updated)
        save("installed", updated)
        return updated
    except BaseException as exc:
        if progress:
            progress.fail(exc)
        if os.readlink(core.CURRENT) == release.name:
            core.ctl("stop", core.SERVER)
            core.publish(previous, pending, False, candidate, units)
            if units != candidate:
                core.ctl("daemon-reload")
            if read("admin-local") and (core.UNITS / "marvin-shell.socket").read_bytes() == (
                    release / "admin" / "marvin-shell.socket").read_bytes():
                shell_slots(release, previous)
        elif units != candidate and pending.is_symlink() and os.readlink(pending) == release.name:
            # publish may have replaced the service just before the final current rename failed.
            current_units = core.unit_pair()
            require(os.readlink(core.CURRENT) == previous.name and current_units in (units, candidate),
                    "Службы изменились во время обновления")
            if current_units == candidate:
                atomic(core.UNITS / core.SERVER, units[0], 0o644)
                core.ctl("daemon-reload")
            pending.unlink()
        core.ctl("start", core.SERVER)
        resume_tunnel(credentials)
        if restart_review:
            core.ctl("restart", review)
        raise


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
        content = (core.CURRENT / "admin" / name).read_text()
        if name == "marvin-review.service" and read("mobile-network"):
            content += "\n[Service]\nStateDirectory=marvin-review\nStateDirectoryMode=0700\n"
            for item in ("admin-ca.crt", "mobile.key", "mobile.crt", "mobile-verifier"):
                content += f"LoadCredential={item}:{CONFIG / item}\n"
        managed(core.UNITS / name, content, 0o644)
    core.ctl("daemon-reload")


def stop(*, remove=False, purge=False):
    users = read("admin-accounts")
    if not users:
        return
    for name in UNITS:
        if (core.UNITS / name).exists():
            verify_managed(core.UNITS / name, 0o644)
    for name in LOCAL:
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


def settings(password):
    if not read("admin-configured"):
        require(not os.path.lexists(core.DATA / "admin"), "Обнаружена прежняя настройка Linux Shell")
    values = {"owner.crt": core.private(CONFIG / "admin.crt")[0],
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
    for name in ("marvin-shell", "marvin-review"):
        uid = core.account(name, name not in users).pw_uid
        require(users.get(name, uid) == uid, "Сменился UID " + name)
        users[name] = uid
        save("admin-accounts", users)
    units()
    tls.certificates(("admin", "review"), authority=CA, marker="admin-pki", title="Marvin local administration")
    for filename in (CA, "admin.crt", "admin.key", "review.crt", "review.key"):
        verify_managed(CONFIG / filename)
    managed(core.BASE / CA, (CONFIG / CA).read_text(), 0o644)
    review_config()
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
        credentials = running_tunnel()
        if credentials:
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
            resume_tunnel(credentials)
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


def report():
    result = dict(https="limited", polling="limited", root="awaiting_owner", chatgpt="unverified")
    try:
        check_https()
        result["https"] = "running"
        if enrolled():
            result["root"] = "enrolled"
        result["polling"] = connections.polling(connections.health())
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
    print("Используется действующий плагин Marvin Server. Выберите права на странице владельца.")
    return report()


def offer_permission():
    if approved("Разрешить обычные команды marvin-shell постоянно во всех чатах, Codex и Dot до отзыва? "
                "Root требует отдельной подписи. Для другого режима нажмите Enter."):
        run("runuser", "-u", "marvin", "--", core.CURRENT / "marvin-serverctl",
            "policy", "grant", "server_command", "--scope", "always")
        if approved("Разрешить стандартное администрирование до отзыва? Приложения, службы, журналы и копии."):
            grant_standard()
        if not read("mobile-network") and approved("Открыть подтверждения владельца в частной домашней сети?"):
            network = input("Адрес Beelink с маской (пример 192.168.1.10/24) > ").strip()
            enable_mobile(network)
            print("Откройте https://" + lan_address(network) + ":18446/v1/owner/shell",
                  "CA", core.BASE / "mobile-ca.crt", "SHA-256 DER", read("mobile-pki"))
        return "always"
    return "unchanged"


def review_config():
    values = dict(bind="127.0.0.1", origin=REVIEW, owner=OWNER)
    if lan := read("mobile-network"):
        values["mobile"] = lan
    managed(CONFIG / "review.json", json.dumps(values))


def lan_address(network):
    from ipaddress import IPv4Interface, IPv4Network
    value = IPv4Interface(network)
    require(any(value.network.subnet_of(IPv4Network(block)) for block in
                ("192.168.0.0/16", "172.16.0.0/12", "10.0.0.0/8"))
            and value.network.prefixlen >= 16 and value.ip not in
            (value.network.network_address, value.network.broadcast_address), "Нужен адрес домашней сети")
    return str(value.ip)


def mobile(network):
    address = lan_address(network)
    require(read("mobile-network", network) == network, "Смена сети требует повторного выпуска сертификата")
    tls.certificates(("mobile",), authority="mobile-ca.crt", marker="mobile-pki",
                     title="Marvin private approval", address=address)
    # Snapshot the current owner verifier under the service UID. Never follow a
    # service-controlled path as root, or send an owner password through MCP.
    verifier = run("runuser", "-u", "marvin", "--", core.PYTHON, "-IB", "-c", """
from pathlib import Path
from marvin.server.n8n.history import read_file
print(read_file(Path('/var/lib/marvin-server/admin/owner-verifier')).hex())
""")
    require(re.fullmatch("[a-f0-9]{96}", verifier), "Нет локального секрета владельца")
    managed(CONFIG / "mobile-verifier", verifier)
    managed(core.BASE / "mobile-ca.crt", (CONFIG / "mobile-ca.crt").read_text(), 0o644)
    save("mobile-network", network)
    review_config()
    units()
    administration(admin=True)
    core.ctl("restart", "marvin-review.service")
    wait_mobile(address)


def wait_mobile(address):
    # Type=exec confirms the interpreter started. The reviewer may still be
    # importing modules or waiting for the first DHCP lease. Fail closed on TLS.
    deadline = time.monotonic() + 120
    while True:
        try:
            tls.check(address, 18446, "/v1/owner/shell", {200}, "mobile-ca.crt")
            return
        except subprocess.CalledProcessError as exc:
            if exc.returncode != 7 or time.monotonic() >= deadline:
                raise
            time.sleep(.5)


def grant_standard():
    return run("runuser", "-u", "marvin", "--", core.CURRENT / "marvin-serverctl",
               "policy", "grant", "server_admin", "--scope", "always")


def enable_mobile(network):
    mobile(network)
    credentials = running_tunnel()
    if credentials:
        core.ctl("stop", core.TUNNEL)
    try:
        core.ctl("restart", core.SERVER)
    finally:
        resume_tunnel(credentials)
    check_https()
