"""Debian 13 amd64. Run the verified installer with /usr/bin/python3 -I."""

import argparse
import base64
import gettext
import io
import json
import locale
import zlib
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
CLIENT_SHA = "6e70d8b256390aa4b7382a5a621eb48450e96606700c43e1afa438539c8dd906"


# This script runs by itself under python -I before the wheel is trusted.
# Generated from install.ru.po by ci/i18n.py.
CATALOG = b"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"
_russian = gettext.GNUTranslations(io.BytesIO(zlib.decompress(base64.b64decode(CATALOG))))
_code = "ru"


def tr(context, source):
    return _russian.pgettext(context, source) if _code == "ru" else source


def select_language():
    global _code
    pref = BASE / "ui-language.json"
    if pref.is_file():
        try:
            saved = json.loads(pref.read_bytes())["language"]
            _code = saved if saved in ("ru", "en") else "ru"
        except (OSError, ValueError, TypeError, KeyError):
            print("Invalid ui-language.json", file=sys.stderr)
    elif not os.path.lexists(CURRENT):
        tag = (locale.getlocale()[0] or "").lower().replace("-", "_")
        _code = "ru" if tag.split("_")[0] == "ru" else "en"


def save_language():
    pref = BASE / "ui-language.json"
    if not os.path.lexists(pref):
        with tempfile.NamedTemporaryFile(dir=BASE, delete=False) as output:
            output.write(json.dumps({"language": _code}).encode())
            os.fchmod(output.fileno(), 0o644)
        os.replace(output.name, pref)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def unpack(bundle, expected, work):
    require(re.fullmatch("[a-f0-9]{64}", expected), tr("server.install", "A trusted SHA-256 digest is required"))
    # Hash and extract the same private copy, even if the input path changes.
    archive = work / "bundle"
    shutil.copyfile(bundle, archive)
    require(digest(archive) == expected, tr("server.install", "The package SHA-256 digest does not match"))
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
                and path.resolve() == path and info.st_mode & 0o004, tr("server.install", "Invalid package file: ") + name)
        if name in ("python/bin/python3.12", "tunnel-client", "marvin-serverctl"):
            require(info.st_mode & 0o001, tr("server.install", "Missing execute permission for ") + name)
    require(re.fullmatch("[a-f0-9]{40}\n", (tree / "REVISION").read_text()), tr("server.install", "Git SHA missing"))
    require(digest(tree / "tunnel-client") == CLIENT_SHA, tr("server.install", "Invalid tunnel-client"))


def account(name, first):
    try:
        user = pwd.getpwnam(name)
    except KeyError:
        require(first, tr("server.install", "Service account missing"))
        subprocess.run(["useradd", "--system", "--user-group", "--no-create-home",
                        "--home-dir", "/nonexistent", "--shell", "/usr/sbin/nologin", name], check=True)
        user = pwd.getpwnam(name)
    else:
        require(not first, tr("server.install", "Username already in use: ") + name)
    group = grp.getgrgid(user.pw_gid)
    require(0 < user.pw_uid < 1000 and user.pw_gid != 0 and group.gr_name == name
            and user.pw_shell == "/usr/sbin/nologin" and user.pw_dir == "/nonexistent"
            and not group.gr_mem and os.getgrouplist(name, user.pw_gid) == [user.pw_gid]
            and not any(u.pw_name != name and (u.pw_uid == user.pw_uid or u.pw_gid == user.pw_gid)
                        for u in pwd.getpwall()), tr("server.install", "A dedicated system account is required for ") + name)
    return user


def directory(path, uid, mode, create):
    if create and not os.path.lexists(path):
        path.mkdir(mode=mode)
        os.chown(path, uid, -1)
    info = path.lstat()
    require(info.st_uid == uid and info.st_mode == stat.S_IFDIR | mode,
            tr("server.install", "Check ownership and permissions for {path}").format(path=path))


def private(path, uid=0):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW), "rb") as stream:
        info = os.fstat(stream.fileno())
        require(info.st_uid == uid and info.st_mode == stat.S_IFREG | 0o600 and info.st_nlink == 1
                and 0 < info.st_size <= 4096, tr("server.install", "Unsafe file: {path}").format(path=path))
        return stream.read(4097), info.st_ctime_ns


def as_server(*args, python=PYTHON):
    subprocess.run(["runuser", "-u", "marvin", "--", python, "-IB", *args], check=True)


def initial_setup(*, desktop=False):
    if not (sys.stdin is not None and sys.stdout is not None and sys.stdin.isatty() and sys.stdout.isatty()
            and os.path.samestat(os.fstat(sys.stdin.fileno()), os.fstat(sys.stdout.fileno()))):
        print(tr("server.install", "No interactive console. No permissions granted."))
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
    print(tr("server.install", "\nMarvin Server initial setup\n  1  Connect ChatGPT — allow it to read the server ID, version and status.\n     Connect the tunnel separately.\n  2  Use n8n tools — allow browsing the catalog and schemas, running registered\n     read workflows and handling operation requests. Requires n8n configuration.\n     Confirm registration separately.\n  3  Both options\n\nPermissions persist across restarts until revoked. Workflow changes and\nLinux access will remain disabled."))
    try:
        choice = input(tr("server.install", "Select 1, 2 or 3 (Enter to skip) > ")).strip()
        if choice not in ("1", "2", "3"):
            print(tr("server.install", "No permissions granted."))
            return
        answer = input(tr("server.install", "Grant the selected permissions permanently? [yes, Enter for no] > "))
        if answer.strip().casefold() not in ("да", "yes"):
            print(tr("server.install", "No permissions granted."))
            return
    except (EOFError, KeyboardInterrupt):
        print(tr("server.install", "\nSetup cancelled. No permissions granted."))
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
        raise ValueError(tr("server.install", "The service is running. Some permissions may already have been granted. Check with runuser -u marvin -- /opt/marvin-server/current/marvin-serverctl policy list")) from None
    print(tr("server.install", "Selected permissions saved."))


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
        require(not os.path.lexists(DATA), tr("server.install", "The data directory appeared during installation"))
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
        require(re.fullmatch(b"[0-9a-f]{64}", key), tr("server.install", "Check the route secret"))
        if not os.path.lexists(output):
            return
        require(private(output, uid)[0] == key, tr("server.install", "Initial setup keys do not match"))
    else:
        key, _ = private(output, uid)
        require(re.fullmatch(b"[0-9a-f]{64}", key), tr("server.install", "Invalid local secret"))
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
        require(changed <= approved_at, tr("server.install", "Access settings have changed. The owner must approve the change"))
        if path.name == "tunnel.env":
            require(re.fullmatch(rb"CONTROL_PLANE_TUNNEL_ID=tunnel_[A-Za-z0-9_-]{1,128}\n?", data),
                    tr("server.install", "Only the tunnel ID is expected"))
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


def stage(tree, expected):
    release = BASE / expected
    if os.path.lexists(release):
        # Also check a previously unpacked target before stopping either service.
        directory(release, os.geteuid(), 0o755, False)
        validate(release)
        check = subprocess.run(["diff", "-qr", "--no-dereference", tree, release], stdout=subprocess.DEVNULL)
        require(check.returncode == 0, tr("server.install", "The saved version differs from the verified package"))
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
            require(root == UNITS or not os.path.lexists(root / name), tr("server.install", "Another source defines unit ") + name)
            for folder in (name + ".d", "marvin-.service.d", "service.d"):
                require(not any((root / folder).glob("*.conf")), tr("server.install", "Found a drop-in for ") + name)
        path = UNITS / name
        if not os.path.lexists(path):
            pair.append(None)
            continue
        info = path.lstat()
        require(info.st_mode == stat.S_IFREG | 0o644 and info.st_uid == os.geteuid()
                and info.st_nlink == 1 and not query("-p", "DropInPaths", name),
                tr("server.install", "Check owner, type, permissions and drop-ins for ") + name)
        pair.append(path.read_bytes())
    return pair


def publish(release, pending, retry, before, after):
    # Keep current as the reference for old units until BOTH replacements
    # complete. The final rename consumes the only evidence of an unfinished run.
    require(unit_pair() == before, tr("server.install", "Unit files changed during installation"))
    if not retry:
        pending.symlink_to(release.name)
    for name, old, new in zip((SERVER, TUNNEL), before, after, strict=True):
        if old == new:
            continue
        with tempfile.NamedTemporaryFile(dir=UNITS, delete=False) as unit:
            unit.write(new)
        os.chmod(unit.name, 0o644)
        os.replace(unit.name, UNITS / name)
    require(pending.is_symlink() and os.readlink(pending) == release.name, tr("server.install", "The .next link has changed"))
    os.replace(pending, CURRENT)


def install(bundle, expected, work):
    first = not os.path.lexists(CURRENT)
    pending = BASE / ".next"
    retry = os.path.lexists(pending)
    bootstrap = BASE / ".bootstrap"
    resuming = os.path.lexists(bootstrap)
    if resuming:
        require(first and not retry and bootstrap.is_symlink() and os.readlink(bootstrap) == expected
                and bootstrap.lstat().st_uid == os.geteuid() and bootstrap.is_dir(),
                tr("server.install", "Initial setup interrupted. The same verified package and a valid .bootstrap link are required"))
    if first and not retry and not resuming:
        for path in (DATA, CONFIG, UNITS / SERVER, UNITS / TUNNEL):
            require(not os.path.lexists(path), tr("server.install", "{path} already exists. Check the previous installation").format(path=path))
    tree = unpack(bundle, expected, work)
    if retry:
        require(pending.is_symlink() and os.readlink(pending) == expected
                and pending.lstat().st_uid == os.geteuid() and pending.is_dir(),
                tr("server.install", "Publication interrupted. The same verified package and a valid .next link are required"))
    names = (SERVER, TUNNEL)
    previous = [None, None]
    if not first:
        require(CURRENT.is_symlink() and CURRENT.lstat().st_uid == os.geteuid()
                and re.fullmatch("[0-9a-f]{64}", os.readlink(CURRENT)),
                tr("server.install", "Unrecognized installation"))
        directory(BASE / os.readlink(CURRENT), os.geteuid(), 0o755, False)
        previous = [(CURRENT / name).read_bytes() for name in names]
    before = unit_pair()
    after = [(tree / name).read_bytes() for name in names]
    # Only a prefix of the ordered writes is possible, and only with .next.
    require(before == previous or retry and before in ([after[0], previous[1]], after),
            tr("server.install", "Ambiguous unit file state. Check current, .next and both services"))
    release = stage(tree, expected)
    fresh = first and not retry and not resuming
    initializing = fresh or resuming
    if fresh:
        names_in_use = {u.pw_name for u in pwd.getpwall()} | {g.gr_name for g in grp.getgrall()}
        require(not names_in_use.intersection(("marvin", "marvin-tunnel")), tr("server.install", "Service names already in use"))
        bootstrap.symlink_to(release.name)
    if initializing:
        require(not os.path.lexists(DATA) or os.path.lexists(CONFIG), tr("server.install", "Installation configuration missing"))

    def creating(name):
        return fresh or (resuming and not os.path.lexists(CONFIG)
                         and name not in {u.pw_name for u in pwd.getpwall()})

    server = account("marvin", creating("marvin"))
    tunnel = account("marvin-tunnel", creating("marvin-tunnel"))
    require(server.pw_uid != tunnel.pw_uid, tr("server.install", "The services require different UIDs"))
    directory(CONFIG, os.geteuid(), 0o700, initializing)
    if initializing:
        require(all(path == ROUTE or re.fullmatch(r"\.route-[a-z0-9_]+", path.name) for path in CONFIG.iterdir())
                and (os.path.lexists(DATA) or not os.path.lexists(ROUTE)),
                tr("server.install", "Unexpected access settings during initial setup"))
        provision(server.pw_uid, release)
        os.replace(bootstrap, pending)
        retry = True
    else:
        directory(DATA, server.pw_uid, 0o700, False)
        directory(PROFILE, server.pw_uid, 0o700, False)
        require(re.fullmatch(b"[0-9a-f]{64}", private(ROUTE, os.geteuid())[0]), tr("server.install", "Check the route secret"))
    resume = None
    if not first:
        resume = pause_tunnel()
        if retry or previous != after:
            resume = None
        ctl("stop", SERVER)
        as_server(CURRENT / "backup.py", PROFILE)
    save_language()
    publish(release, pending, retry, before, after)
    ctl("daemon-reload")
    activate(resume)
    if fresh:
        initial_setup()
    print(tr("server.install", "Marvin Server ready. Git SHA"), (CURRENT / "REVISION").read_text().strip())


def activate(resume):
    ctl("enable", "--now", SERVER)  # ExecStartPost waits for /readyz.
    if resume:
        approved_at, before = resume
        require(access_files(approved_at) == before, tr("server.install", "Access configuration changed"))
        try:
            ctl("start", TUNNEL)
            ctl("enable", TUNNEL)
        except BaseException:
            ctl("disable", "--now", TUNNEL)
            raise
    else:
        print(tr("server.install", "External access is disabled. The owner must approve the connection."))


def main():
    select_language()
    parser = argparse.ArgumentParser(description=tr("server.install", "Install or update Marvin Server"))
    parser.add_argument("--desktop", action="store_true", help=tr("server.install", "Connect Desktop or revoke access"))
    parser.add_argument("bundle", type=Path, nargs="?")
    parser.add_argument("sha256", nargs="?")
    args = parser.parse_args()
    require(os.geteuid() == 0 and platform.machine() == "x86_64"
            and platform.freedesktop_os_release()["ID"] == "debian"
            and platform.freedesktop_os_release()["VERSION_ID"] == "13"
            and Path("/run/systemd/system").is_dir(), tr("server.install", "Requires root and Debian 13 amd64 with systemd"))
    os.environ.clear()
    os.environ["PATH"] = "/usr/sbin:/usr/bin:/sbin:/bin"
    os.umask(0o022)
    if args.desktop:
        require(not args.bundle and not args.sha256 and CURRENT.is_symlink() and CURRENT.lstat().st_uid == 0,
                tr("server.install", "Marvin Server must be installed"))
        if not PYTHON.samefile(sys.executable):
            os.execv(PYTHON, [str(PYTHON), "-IB", str(Path(__file__).absolute()), "--desktop"])
    else:
        require(args.bundle and args.sha256, tr("server.install", "Specify the archive and SHA-256 digest"))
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
        raise SystemExit(tr("server.install", "Setup interrupted. Check the list of connected devices.")) from None
    except (OSError, ValueError, subprocess.CalledProcessError, tarfile.TarError) as exc:
        raise SystemExit(tr("server.install", "Installation incomplete ({exc}). Check service status and the snapshot.").format(exc=exc)) from None
