"""Small, root-only operations shared by the installer and systemd timers."""
import json
import os
import re
import stat
import subprocess
import tempfile
from pathlib import Path

from install import BASE, require, directory, digest

STATE = BASE / ".installer"


def run(*args, data=None, timeout=120):
    result = subprocess.run(args, input=data or b"", stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            timeout=timeout, check=True)
    return result.stdout.decode().strip()


def private_path(path):
    path = Path(path)
    require(path.is_absolute() and ".." not in path.parts, "Нужен абсолютный путь")
    for folder in reversed(path.parents):
        info = folder.lstat()
        require(stat.S_ISDIR(info.st_mode) and not info.st_uid and not info.st_mode & 0o022,
                "Недоверенный родитель файла реквизитов")
    return path


def secret(path):
    path = private_path(path)
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        require(not info.st_uid and info.st_mode == stat.S_IFREG | 0o600 and info.st_nlink == 1
                and 0 < info.st_size <= 65536, "Требуется закрытый файл root 0600")
        return stream.read(65537).decode().strip()


def atomic(path, content, mode=0o600):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        out.write(content.encode() if isinstance(content, str) else content)
        os.fchmod(out.fileno(), mode)
        out.flush()
        os.fsync(out.fileno())
    os.replace(out.name, path)
    fd = os.open(path.parent, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def save(name, value):
    directory(STATE, 0, 0o700, True)
    atomic(STATE / name, json.dumps(value, ensure_ascii=False))


def read(name, default=None):
    if not os.path.lexists(STATE):
        return default
    directory(STATE, 0, 0o700, False)
    path = STATE / name
    return json.loads(secret(path)) if os.path.lexists(path) else default


def approved(question):
    while True:
        answer = input(question + " [да/yes, Enter — нет] > ").strip().casefold()
        if answer in {"да", "yes"}:
            return True
        if answer in {"", "нет", "no"}:
            return False
        print("Ответ не распознан. Введите да, yes, нет или no.")


def verify_managed(path, mode=0o600):
    private_path(path)
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and not info.st_uid
            and info.st_mode == stat.S_IFREG | mode and read("files", {}).get(str(path)) == digest(path),
            f"Чужой или изменённый файл {path}")


def managed(path, content, mode=0o600):
    private_path(path)
    owners = read("files", {})
    if os.path.lexists(path):
        verify_managed(path, mode)
        if path.read_bytes() == content.encode():
            return
    atomic(path, content, mode)
    owners[str(path)] = digest(path)
    save("files", owners)


def administration(*, admin=False, workflows=False):
    from install import CONFIG, DATA
    lines = []
    if admin or read("admin-local"):
        lines.append(f"MARVIN_ADMIN_DIRECTORY={DATA}/admin")
        lines.append("MARVIN_UNIFIED_SHELL=1")
        if address := read("mobile-network"):
            lines.append("MARVIN_MOBILE_ADDRESS=" + address.split("/")[0])
            lines.append("MARVIN_DEVICE_NETWORK=" + address)
            if host := read("device-funnel"):
                label = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
                require(re.fullmatch(rf"{label}\.{label}\.ts\.net", host), "Некорректный адрес Funnel")
                lines.append("MARVIN_DEVICE_FUNNEL=" + host)
    if workflows or read("provisioned"):
        lines.append(f"MARVIN_WORKFLOWS_DIRECTORY={DATA}/workflow-settings")
    managed(CONFIG / "administration.env", "".join(line + "\n" for line in lines))
