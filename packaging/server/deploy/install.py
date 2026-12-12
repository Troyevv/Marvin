"""Debian 13 amd64. Run the verified installer with /usr/bin/python3 -I."""

import argparse
import fcntl
import grp
import hashlib
import os
import platform
import pwd
import re
import shutil
import stat
import subprocess
import tarfile
import tempfile
from pathlib import Path

BASE = Path("/opt/marvin-server")
CURRENT = BASE / "current"
PYTHON = CURRENT / "python/bin/python3.12"
DATA = Path("/var/lib/marvin-server")
PROFILE = DATA / "state"
CONFIG = Path("/etc/marvin-server")
ROUTE = CONFIG / "marvin-route"
UNITS = Path("/etc/systemd/system")
SERVER = "marvin-server.service"
TUNNEL = "marvin-tunnel.service"
CLIENT_SHA = "6e70d8b256390aa4b7382a5a621eb48450e96606700c43e1afa438539c8dd906"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def unpack(bundle, expected, work):
    require(re.fullmatch("[a-f0-9]{64}", expected), "Нужен доверенный SHA-256")
    # Hash and extract the same private copy, even if the input path changes.
    archive = work / "bundle"
    shutil.copyfile(bundle, archive)
    require(digest(archive) == expected, "SHA-256 поставки не совпадает")
    tree = work / "release"
    tree.mkdir()
    with tarfile.open(archive, "r:gz") as source:
        source.extractall(tree, filter="data")
    require(re.fullmatch("[a-f0-9]{40}\n", (tree / "REVISION").read_text()), "Нет Git SHA")
    require(digest(tree / "tunnel-client") == CLIENT_SHA, "Неверный tunnel-client")
    for name in (SERVER, TUNNEL, "python/bin/python3.12", "ready.py", "backup.py"):
        require((tree / name).is_file(), "Неполная поставка")
    return tree


def account(name, first):
    try:
        user = pwd.getpwnam(name)
    except KeyError:
        require(first, "Утрачена учётная запись службы")
        subprocess.run(["useradd", "--system", "--user-group", "--no-create-home",
                        "--home-dir", "/nonexistent", "--shell", "/usr/sbin/nologin", name], check=True)
        user = pwd.getpwnam(name)
    else:
        require(not first, "Имя пользователя уже занято " + name)
    group = grp.getgrgid(user.pw_gid)
    require(0 < user.pw_uid < 1000 and user.pw_gid != 0 and group.gr_name == name
            and user.pw_shell == "/usr/sbin/nologin" and user.pw_dir == "/nonexistent"
            and not group.gr_mem and os.getgrouplist(name, user.pw_gid) == [user.pw_gid]
            and not any(u.pw_name != name and (u.pw_uid == user.pw_uid or u.pw_gid == user.pw_gid)
                        for u in pwd.getpwall()), "Нужна отдельная системная учётная запись " + name)
    return user


def directory(path, uid, mode, create):
    if create and not os.path.lexists(path):
        path.mkdir(mode=mode)
        os.chown(path, uid, -1)
    info = path.lstat()
    require(info.st_uid == uid and info.st_mode == stat.S_IFDIR | mode,
            f"Проверьте владельца и права {path}")


def private(path, uid=0):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW), "rb") as stream:
        info = os.fstat(stream.fileno())
        require(info.st_uid == uid and info.st_mode == stat.S_IFREG | 0o600 and info.st_nlink == 1
                and 0 < info.st_size <= 4096, f"Небезопасный файл {path}")
        return stream.read(4097), info.st_ctime_ns


def as_server(*args):
    subprocess.run(["runuser", "-u", "marvin", "--", PYTHON, "-IB", *args], check=True)


def provision(uid):
    output = DATA / "initial-route"
    as_server("-m", "marvin.server.recovery", "--profile", PROFILE,
              "--mode", "rotate", "--new-route-key", output)
    key, _ = private(output, uid)
    require(re.fullmatch(b"[0-9a-f]{64}", key), "Неверный локальный секрет")
    with os.fdopen(os.open(ROUTE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
        stream.write(key)
        stream.flush()
        os.fsync(stream.fileno())
    output.unlink()


def ctl(*args):
    subprocess.run(["systemctl", *args], check=True)


def query(*args):
    return subprocess.check_output(["systemctl", "show", "--value", *args], text=True).strip()


def access_files(approved_at):
    values = {}
    for path in (ROUTE, CONFIG / "control-plane", CONFIG / "tunnel.env"):
        data, changed = private(path, os.geteuid())
        require(changed <= approved_at, "Изменились параметры доступа. Требуется решение владельца")
        if path.name == "tunnel.env":
            require(re.fullmatch(rb"CONTROL_PLANE_TUNNEL_ID=tunnel_[A-Za-z0-9_-]{1,128}\n?", data),
                    "Ожидается только ID туннеля")
        values[path] = hashlib.sha256(data).digest()
    return values


def pause_tunnel():
    enabled = query("-p", "UnitFileState", TUNNEL) == "enabled"
    active = query("-p", "ActiveState", TUNNEL) == "active"
    link = UNITS / "multi-user.target.wants" / TUNNEL
    approved_at = link.lstat().st_ctime_ns if enabled and link.is_symlink() else 0
    ctl("disable", "--now", TUNNEL)
    if enabled and active and approved_at:
        directory(CONFIG, os.geteuid(), 0o700, False)
        return approved_at, access_files(approved_at)
    return None


def publish(tree, expected):
    release = BASE / expected
    if release.exists():
        # A repeated install or rollback must use the same verified bytes.
        subprocess.run(["diff", "-qr", "--no-dereference", tree, release], check=True)
    else:
        tree.rename(release)
    directory(release, os.geteuid(), 0o755, False)
    link = tree.parent / "current"
    link.symlink_to(expected)
    os.replace(link, CURRENT)
    for name in (SERVER, TUNNEL):
        with tempfile.NamedTemporaryFile(dir=UNITS, delete=False) as unit:
            unit.write((release / name).read_bytes())
        os.chmod(unit.name, 0o644)
        os.replace(unit.name, UNITS / name)


def install(bundle, expected, work):
    first = not os.path.lexists(CURRENT)
    if first:
        for path in (DATA, CONFIG, UNITS / SERVER, UNITS / TUNNEL):
            require(not os.path.lexists(path), f"Уже существует {path}. Проверьте прежнюю установку")
    else:
        require(CURRENT.is_symlink() and re.fullmatch("[0-9a-f]{64}", os.readlink(CURRENT)),
                "Неизвестная установка")
    resume = None if first else pause_tunnel()
    tree = unpack(bundle, expected, work)
    server = account("marvin", first)
    tunnel = account("marvin-tunnel", first)
    require(server.pw_uid != tunnel.pw_uid, "Требуются разные UID")
    directory(CONFIG, 0, 0o700, first)
    directory(DATA, server.pw_uid, 0o700, first)
    if not first:
        directory(PROFILE, server.pw_uid, 0o700, False)
        require(re.fullmatch(b"[0-9a-f]{64}", private(ROUTE)[0]), "Проверьте секрет маршрута")
        for name in (SERVER, TUNNEL):
            require((UNITS / name).read_bytes() == (CURRENT / name).read_bytes()
                    and not query("-p", "DropInPaths", name), "Изменён unit " + name)
            if (tree / name).read_bytes() != (CURRENT / name).read_bytes():
                resume = None
        ctl("stop", SERVER)
        as_server(CURRENT / "backup.py", PROFILE)
    publish(tree, expected)
    ctl("daemon-reload")
    if first:
        provision(server.pw_uid)
    activate(resume)
    print("Marvin Server готов. Git SHA", (CURRENT / "REVISION").read_text().strip())


def activate(resume):
    ctl("enable", "--now", SERVER)  # ExecStartPost waits for /readyz.
    if resume:
        approved_at, before = resume
        require(access_files(approved_at) == before, "Конфигурация доступа изменилась")
        try:
            ctl("start", TUNNEL)
            ctl("enable", TUNNEL)
        except BaseException:
            ctl("disable", "--now", TUNNEL)
            raise
    else:
        print("Внешний вход не включён. Для подключения требуется решение владельца.")


def main():
    parser = argparse.ArgumentParser(description="Установка и обновление Marvin Server")
    parser.add_argument("bundle", type=Path)
    parser.add_argument("sha256")
    args = parser.parse_args()
    require(os.geteuid() == 0 and platform.machine() == "x86_64"
            and platform.freedesktop_os_release()["ID"] == "debian"
            and platform.freedesktop_os_release()["VERSION_ID"] == "13"
            and Path("/run/systemd/system").is_dir(), "Нужны root и Debian 13 amd64 с systemd")
    os.environ.clear()
    os.environ["PATH"] = "/usr/sbin:/usr/bin:/sbin:/bin"
    os.umask(0o022)
    directory(BASE, 0, 0o755, True)
    fd = os.open(BASE, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with tempfile.TemporaryDirectory(dir=BASE) as work:
            install(args.bundle, args.sha256, Path(work))
    finally:
        os.close(fd)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError, tarfile.TarError) as exc:
        raise SystemExit(f"Установка не завершена ({exc}). Проверьте состояние служб и снимок.") from None
