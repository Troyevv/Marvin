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
import sys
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
FAILOVER = "marvin-failover.service"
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
    validate(tree)
    return tree


def validate(tree):
    server = "python/lib/python3.12/site-packages/marvin/server/"
    for name in (SERVER, TUNNEL, "REVISION", "uv.lock", "python/bin/python3.12", "tunnel-client",
                 "ready.py", "backup.py", "marvin-serverctl", server + "__main__.py",
                 server + "operator.py", server + "recovery.py"):
        path = tree / name
        info = path.lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_size and info.st_nlink == 1
                and path.resolve() == path and info.st_mode & 0o004, "Неверный файл поставки " + name)
        if name in ("python/bin/python3.12", "tunnel-client", "marvin-serverctl"):
            require(info.st_mode & 0o001, "Нет права запуска " + name)
    require(re.fullmatch("[a-f0-9]{40}\n", (tree / "REVISION").read_text()), "Нет Git SHA")
    require(digest(tree / "tunnel-client") == CLIENT_SHA, "Неверный tunnel-client")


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


def as_server(*args, python=PYTHON):
    subprocess.run(["runuser", "-u", "marvin", "--", python, "-IB", *args], check=True)


def initial_setup(*, desktop=False):
    if not (sys.stdin is not None and sys.stdout is not None and sys.stdin.isatty() and sys.stdout.isatty()
            and os.path.samestat(os.fstat(sys.stdin.fileno()), os.fstat(sys.stdout.fileno()))):
        print("Нет интерактивной консоли. Права не выданы.")
        return
    if desktop:
        from marvin.server.pairing import console

        identity = subprocess.check_output([
            "runuser", "-u", "marvin", "--", PYTHON, "-IB", "-c",
            "from pathlib import Path; from marvin.server.runtime import read_device; "
            "print(read_device(Path('/var/lib/marvin-server/state/core.sqlite')))",
        ], text=True).strip()
        console(account, identity)
        return
    print("""
Первоначальная настройка Marvin Server
  1  Подключить ChatGPT — разрешить чтение идентификатора, версии
     и состояния сервера. Туннель подключается отдельно.
  2  Использовать инструменты n8n — разрешить просмотр каталога и схем,
     запуск зарегистрированных чтений и работу с заявками на операции.
     Нужна настройка n8n. Регистрацию подтверждаете отдельно.
  3  Обе возможности

Права сохранятся после перезагрузки до отзыва. Изменения через workflow
и доступ к Linux останутся закрыты.""")
    try:
        choice = input("Выберите 1, 2 или 3 (Enter — пропустить) > ").strip()
        if choice not in ("1", "2", "3"):
            print("Права не выданы.")
            return
        answer = input("Выдать выбранные права постоянно? [да/yes, Enter — нет] > ")
        if answer.strip().casefold() not in ("да", "yes"):
            print("Права не выданы.")
            return
    except (EOFError, KeyboardInterrupt):
        print("\nНастройка отменена. Права не выданы.")
        return

    grants = []
    if choice in ("1", "3"):
        grants.append("server_read")
    if choice in ("2", "3"):
        grants.extend(("server_workflow_catalog", "server_workflow_read", "server_operations"))
    try:
        for grant in grants:
            as_server("-m", "marvin.server.operator", "policy", "grant", grant, "--scope", "always")
    except (OSError, subprocess.CalledProcessError, KeyboardInterrupt):
        raise ValueError("Служба запущена. Часть прав могла сохраниться. Проверьте "
                         "runuser -u marvin -- /opt/marvin-server/current/marvin-serverctl policy list") from None
    print("Выбранные права сохранены.")


def provision(uid, release):
    python = release / "python/bin/python3.12"
    output = DATA / "initial-route"
    if not os.path.lexists(DATA):
        # Only a complete, bound profile becomes visible at the final path.
        # Incomplete scratch directories are never candidates for adoption.
        scratch = Path(tempfile.mkdtemp(prefix=".marvin-initial-", dir=DATA.parent))
        os.chown(scratch, uid, -1)
        as_server("-m", "marvin.server.recovery", "--profile", scratch / "state",
                  "--mode", "rotate", "--new-route-key", scratch / output.name, python=python)
        require(not os.path.lexists(DATA), "Каталог данных появился во время установки")
        scratch.rename(DATA)
    else:
        directory(DATA, uid, 0o700, False)
        directory(PROFILE, uid, 0o700, False)
        # Never substitute an unbound key on retry. Check as the service UID.
        source = private(ROUTE, os.geteuid())[0] if os.path.lexists(ROUTE) else private(output, uid)[0]
        as_server("-c", "import sys; from pathlib import Path; "
                  "from marvin.server.recovery import verify_initial; "
                  "verify_initial(Path(sys.argv[1]), sys.argv[2])",
                  PROFILE, hashlib.sha256(source).hexdigest(), python=python)
    if os.path.lexists(ROUTE):
        key = private(ROUTE, os.geteuid())[0]
        require(re.fullmatch(b"[0-9a-f]{64}", key), "Проверьте секрет маршрута")
        if not os.path.lexists(output):
            return
        require(private(output, uid)[0] == key, "Различаются ключи первичной установки")
    else:
        key, _ = private(output, uid)
        require(re.fullmatch(b"[0-9a-f]{64}", key), "Неверный локальный секрет")
        with tempfile.NamedTemporaryFile(dir=CONFIG, prefix=".route-", delete=False) as stream:
            stream.write(key)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(stream.name, ROUTE)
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


def external_failover():
    # Even a paused service with no tun0 owns the routing policy.
    return os.path.lexists(UNITS / FAILOVER)


def check_failover(tree):
    """Check the verified candidate before changing current. No network effects."""
    if not external_failover():
        return
    require(not os.path.lexists(BASE / ".installer/vpn"),
            "Одновременно настроены два контроллера VPN. Проверьте конфигурацию до обновления")
    client = tree / "amneziawg-go"
    probe = tree / "kit/adguard_primary.py"
    for path in (client, probe, tree / "kit/vpn.py", tree / "kit/common.py", tree / "kit/install.py",
                 tree / "kit/vpn_portal.py"):
        require(path.is_file() and path.resolve() == path, "Неполная поставка для резерва AmneziaWG")
    require(os.access(client, os.X_OK) and digest(client) ==
            "ea504eee87594ee79f9b650a9cfd1154e5c7ab202cf9b8067ec86593beceefa7",
            "Проверьте клиент AmneziaWG из поставки")
    # Use the same interpreter as the host unit. Neither the profile nor its
    # parsed representation may cross the subprocess boundary.
    check = subprocess.run(["/usr/bin/python3", "-IB", probe, "--check"], timeout=10,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    require(check.returncode == 0, "Резерв AmneziaWG несовместим с поставкой или недоступен профиль")


def stage(tree, expected):
    check_failover(tree)
    release = BASE / expected
    if os.path.lexists(release):
        # Also check a previously unpacked target before stopping either service.
        directory(release, os.geteuid(), 0o755, False)
        validate(release)
        check = subprocess.run(["diff", "-qr", "--no-dereference", tree, release], stdout=subprocess.DEVNULL)
        require(check.returncode == 0, "Сохранённая версия отличается от проверенной поставки")
    else:
        tree.rename(release)
    return release


def unit_paths():
    paths = subprocess.check_output(["systemd-analyze", "unit-paths"], text=True).splitlines()
    return [Path(path) for path in paths]


def unit_pair():
    # The manager can still have the old view until daemon-reload.
    roots = unit_paths()
    pair = []
    for name in (SERVER, TUNNEL):
        for root in roots:
            require(root == UNITS or not os.path.lexists(root / name), "Другой источник unit " + name)
            for folder in (name + ".d", "marvin-.service.d", "service.d"):
                require(not any((root / folder).glob("*.conf")), "Найден drop-in для " + name)
        path = UNITS / name
        if not os.path.lexists(path):
            pair.append(None)
            continue
        info = path.lstat()
        require(info.st_mode == stat.S_IFREG | 0o644 and info.st_uid == os.geteuid()
                and info.st_nlink == 1 and not query("-p", "DropInPaths", name),
                "Проверьте владельца, тип, права и drop-in для " + name)
        pair.append(path.read_bytes())
    return pair


def publish(release, pending, retry, before, after):
    # Keep current as the reference for old units until BOTH replacements
    # complete. The final rename consumes the only evidence of an unfinished run.
    require(unit_pair() == before, "Unit-файлы изменились во время установки")
    if not retry:
        pending.symlink_to(release.name)
    for name, old, new in zip((SERVER, TUNNEL), before, after, strict=True):
        if old == new:
            continue
        with tempfile.NamedTemporaryFile(dir=UNITS, delete=False) as unit:
            unit.write(new)
        os.chmod(unit.name, 0o644)
        os.replace(unit.name, UNITS / name)
    require(pending.is_symlink() and os.readlink(pending) == release.name, "Изменилась ссылка .next")
    os.replace(pending, CURRENT)


def install(bundle, expected, work, *, revision=None, interactive=True):
    first = not os.path.lexists(CURRENT)
    pending = BASE / ".next"
    retry = os.path.lexists(pending)
    bootstrap = BASE / ".bootstrap"
    resuming = os.path.lexists(bootstrap)
    if resuming:
        require(first and not retry and bootstrap.is_symlink() and os.readlink(bootstrap) == expected
                and bootstrap.lstat().st_uid == os.geteuid() and bootstrap.is_dir(),
                "Прервана первичная подготовка. Нужна та же проверенная поставка и исправная .bootstrap")
    if first and not retry and not resuming:
        for path in (DATA, CONFIG, UNITS / SERVER, UNITS / TUNNEL):
            require(not os.path.lexists(path), f"Уже существует {path}. Проверьте прежнюю установку")
    tree = unpack(bundle, expected, work)
    if revision:
        require((tree / "REVISION").read_text().strip() == revision, "Неверная ревизия")
    if retry:
        require(pending.is_symlink() and os.readlink(pending) == expected
                and pending.lstat().st_uid == os.geteuid() and pending.is_dir(),
                "Незавершённая публикация. Нужна та же проверенная поставка и исправная ссылка .next")
    names = (SERVER, TUNNEL)
    previous = [None, None]
    if not first:
        require(CURRENT.is_symlink() and CURRENT.lstat().st_uid == os.geteuid()
                and re.fullmatch("[0-9a-f]{64}", os.readlink(CURRENT)),
                "Неизвестная установка")
        directory(BASE / os.readlink(CURRENT), os.geteuid(), 0o755, False)
        previous = [(CURRENT / name).read_bytes() for name in names]
    before = unit_pair()
    after = [(tree / name).read_bytes() for name in names]
    # Only a prefix of the ordered writes is possible, and only with .next.
    require(before == previous or retry and before in ([after[0], previous[1]], after),
            "Неоднозначное состояние unit-файлов. Сверьте current, .next и обе службы")
    release = stage(tree, expected)
    fresh = first and not retry and not resuming
    initializing = fresh or resuming
    if fresh:
        names_in_use = {u.pw_name for u in pwd.getpwall()} | {g.gr_name for g in grp.getgrall()}
        require(not names_in_use.intersection(("marvin", "marvin-tunnel")), "Имена служб уже заняты")
        bootstrap.symlink_to(release.name)
    if initializing:
        require(not os.path.lexists(DATA) or os.path.lexists(CONFIG), "Утрачена конфигурация установки")

    def creating(name):
        return fresh or (resuming and not os.path.lexists(CONFIG)
                         and name not in {u.pw_name for u in pwd.getpwall()})

    server = account("marvin", creating("marvin"))
    tunnel = account("marvin-tunnel", creating("marvin-tunnel"))
    require(server.pw_uid != tunnel.pw_uid, "Требуются разные UID")
    directory(CONFIG, os.geteuid(), 0o700, initializing)
    if initializing:
        require(all(path == ROUTE or re.fullmatch(r"\.route-[a-z0-9_]+", path.name) for path in CONFIG.iterdir())
                and (os.path.lexists(DATA) or not os.path.lexists(ROUTE)),
                "Посторонние параметры доступа при начальной установке")
        provision(server.pw_uid, release)
        os.replace(bootstrap, pending)
        retry = True
    else:
        directory(DATA, server.pw_uid, 0o700, False)
        directory(PROFILE, server.pw_uid, 0o700, False)
        require(re.fullmatch(b"[0-9a-f]{64}", private(ROUTE, os.geteuid())[0]), "Проверьте секрет маршрута")
    resume = None
    if not first:
        resume = pause_tunnel()
        if retry or previous != after:
            resume = None
        ctl("stop", SERVER)
        as_server(CURRENT / "backup.py", PROFILE)
    publish(release, pending, retry, before, after)
    ctl("daemon-reload")
    activate(resume)
    if fresh and interactive:
        initial_setup()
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
    if sys.argv[1:2] == ["--wizard"]:
        # The launcher has verified and unpacked these exact bytes privately.
        sys.path.insert(0, str(Path(__file__).parent / "runtime/kit"))
        from wizard import main as wizard
        raise SystemExit(wizard(sys.argv[2:]))
    parser = argparse.ArgumentParser(description="Установка и обновление Marvin Server")
    parser.add_argument("--desktop", action="store_true", help="Подключить Desktop или отозвать доступ")
    parser.add_argument("bundle", type=Path, nargs="?")
    parser.add_argument("sha256", nargs="?")
    args = parser.parse_args()
    require(os.geteuid() == 0 and platform.machine() == "x86_64"
            and platform.freedesktop_os_release()["ID"] == "debian"
            and platform.freedesktop_os_release()["VERSION_ID"] == "13"
            and Path("/run/systemd/system").is_dir(), "Нужны root и Debian 13 amd64 с systemd")
    os.environ.clear()
    os.environ["PATH"] = "/usr/sbin:/usr/bin:/sbin:/bin"
    os.umask(0o022)
    if args.desktop:
        require(not args.bundle and not args.sha256 and CURRENT.is_symlink() and CURRENT.lstat().st_uid == 0,
                "Требуется установленный Marvin Server")
        if not PYTHON.samefile(sys.executable):
            os.execv(PYTHON, [str(PYTHON), "-IB", str(Path(__file__).absolute()), "--desktop"])
    else:
        require(args.bundle and args.sha256, "Укажите архив и SHA-256")
    directory(BASE, 0, 0o755, True)
    fd = os.open(BASE, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.desktop:
            initial_setup(desktop=True)
            return
        with tempfile.TemporaryDirectory(dir=BASE) as work:
            install(args.bundle, args.sha256, Path(work))
    finally:
        os.close(fd)


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        raise SystemExit("Настройка прервана. Сверьте список подключённых устройств.") from None
    except (OSError, ValueError, subprocess.CalledProcessError, tarfile.TarError) as exc:
        raise SystemExit(f"Установка не завершена ({exc}). Проверьте состояние служб и снимок.") from None
