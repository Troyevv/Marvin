"""One signed transition from QA 0.1.3. Never load a file under the staging user's UID."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).absolute().parent
BASE = Path("/opt/marvin-server")
ORIGINAL = "634d5267e540750e7755cdd791e33c8b04bf4b7c4c1b9f599c7c05e54b66d438"
PIN = "31d847755ebaf269aa352c60d8640f42ce3f540d9a66985afc9ceb85766f4944"


REPORT = BASE / "qa-transition.json"
STAGES = ("preflight", "packages", "installed", "profile", "tunnel", "backup", "publish", "start_core",
          "identity", "start_tunnel", "verify_install", "mobile", "grant", "revoke", "regrant",
          "restart", "reconnect", "audit", "complete")


class Progress:
    """Only finite labels and numbers. No exception messages, filenames, arguments or journal text."""
    def __init__(self):
        self.steps = []
        self.failure = None

    def step(self, stage):
        if stage not in STAGES:
            raise ValueError("unrecognized stage")
        self.steps.append(stage)
        self.write("running")

    def fail(self, exc):
        if self.failure is None:
            code = next((name for kind, name in (
                (subprocess.TimeoutExpired, "timeout"), (subprocess.CalledProcessError, "command_failed"),
                (PermissionError, "permission"), (FileNotFoundError, "missing"), (OSError, "io"),
                (ValueError, "validation")) if isinstance(exc, kind)), "internal")
            self.failure = {"stage": self.steps[-1] if self.steps else "preflight", "reason": code}
            if isinstance(exc, subprocess.CalledProcessError) and type(exc.returncode) is int:
                self.failure["exit_code"] = exc.returncode

    def write(self, state):
        if state not in ("running", "unchanged", "rollback_verified", "needs_review", "succeeded"):
            raise ValueError("invalid state")
        record = {"schema": 1, "state": state, "steps": self.steps, "failure": self.failure}
        with tempfile.NamedTemporaryFile(dir=BASE, delete=False) as out:
            out.write(json.dumps(record).encode())
            os.fchmod(out.fileno(), 0o644)
            out.flush()
            os.fsync(out.fileno())
        os.replace(out.name, BASE / REPORT.name)
        parent = os.open(BASE, os.O_DIRECTORY)
        try:
            os.fsync(parent)
        finally:
            os.close(parent)


def check(ok):
    if not ok:
        raise ValueError("integrity or readiness check failed")


def digest(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def inventory(root):
    entries = []
    for p in sorted(root.rglob("*")):
        name = str(p.relative_to(root))
        mode = p.lstat().st_mode
        if stat.S_ISLNK(mode):
            item = ["link", os.readlink(p)]
        elif stat.S_ISREG(mode):
            check(not mode & 0o6022)
            item = ["file", bool(mode & 0o111), digest(p)]
        elif stat.S_ISDIR(mode):
            check(not mode & 0o6022)
            continue
        else:
            raise ValueError("unknown object")
        entries.append([name, item])
    return hashlib.sha256(json.dumps(entries).encode()).hexdigest()


def reconstruct(old, tree, plan, source):
    check(inventory(old) == plan["before"])
    shutil.copytree(old, tree, symlinks=True)
    for name in plan["files"]:
        target = tree / name
        check(not target.is_symlink() and target.resolve().is_relative_to(tree))
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / "changed" / name, target)
        target.chmod(0o755 if name in plan["executables"] else 0o644)
    check(inventory(tree) == plan["after"])


def active(admin, core):
    admin.check_https()
    for _ in range(40):
        try:
            if admin.connections.polling(admin.connections.health()) == "running":
                return
        except (ValueError, KeyError, OSError, subprocess.SubprocessError):
            pass
        time.sleep(1)
    raise ValueError("MCP polling unavailable")


def update(network, device, progress):
    # The existing one-use signed plan arms a timer. Activate only after a
    # positive external acknowledgement. The rollback script marks cancellation.
    for _ in range(160):
        if (ROOT / "cancelled").exists():
            return
        if not Path("/run/marvin-recovery").exists():
            break
        time.sleep(1)
    else:
        return
    if (ROOT / "cancelled").exists():
        return
    os.chdir(ROOT)
    os.umask(0o022)
    lock = os.open("/opt", os.O_DIRECTORY | os.O_NOFOLLOW)
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    base_lock = os.open(BASE, os.O_DIRECTORY | os.O_NOFOLLOW)
    fcntl.flock(base_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    progress.step("preflight")
    plan = json.loads((ROOT / "transition.json").read_bytes())
    check(os.readlink(BASE / "current") == ORIGINAL and digest(BASE / ".installer/release.pgp") == PIN)
    with tempfile.TemporaryDirectory(dir=BASE) as folder:
        tree = Path(folder) / "release"
        progress.step("packages")
        reconstruct(BASE / ORIGINAL, tree, plan, ROOT)
        # Import only verified installer code. Runtime dependencies are unchanged.
        sys.path.insert(0, str(tree / "kit"))
        import administration as admin
        import install as core
        import lifecycle
        from common import STATE, atomic, read, run, save
        from releases import metadata
        info = metadata(ROOT, ROOT / "marvin.pgp", complete=False)
        check(info["version"] == "0.1.13" and info["digest"] == plan["digest"])
        progress.step("installed")
        record = read("installed")
        check(record["digest"] == ORIGINAL and record["version"] == "0.1.3"
              and record["core_schema"] == info["core_schema"] and not read("pending"))
        lifecycle.verify_install(record)
        progress.step("profile")
        check(admin.identity()[0].splitlines()[0] == device and admin.enrolled() and read("admin-local"))
        progress.step("tunnel")
        check(admin.running_tunnel() and not read("mobile-network"))
        admin.lan_address(network)
        active(admin, core)
        # Snapshot only root-owned installer metadata, never a service-controlled path.
        files = [STATE / name for name in ("installed", "files", "mobile-pki", "mobile-network")]
        files += [core.CONFIG / name for name in ("review.json", "administration.env", "mobile.crt",
                                                   "mobile.key", "mobile-verifier", "mobile-ca.crt")]
        files += [BASE / "mobile-ca.crt", core.UNITS / "marvin-review.service", core.UNITS / "marvin-shell.socket"]
        files += [STATE / "admin-update", BASE / "admin-update-014.json"]
        check(all(not p.is_symlink() and (not p.exists() or p.stat().st_uid == 0) for p in files))
        before = {p: (p.read_bytes(), stat.S_IMODE(p.stat().st_mode)) if p.exists() else None for p in files}
        previous_units = core.unit_pair()
        candidate_units = [(tree / name).read_bytes() for name in (core.SERVER, core.TUNNEL)]
        updated = admin.upgrade(record, info, staged=tree, progress=progress)
        granted = False
        try:
            progress.step("mobile")
            admin.mobile(network)
            active(admin, core)
            def policy(*args):
                return run("runuser", "-u", "marvin", "--", core.CURRENT / "marvin-serverctl", "policy", *args)
            # Signed owner decision covers one grant, its revocation test and final grant.
            progress.step("grant")
            admin.grant_standard()
            granted = True
            progress.step("revoke")
            policy("revoke", "server_admin")
            denied = policy("list")
            progress.step("regrant")
            admin.grant_standard()
            approved = policy("list")
            check("server_admin · Стандартное администрирование Linux — закрыто" in denied)
            check("server_admin · Стандартное администрирование Linux — постоянно" in approved)
            progress.step("restart")
            credentials = admin.running_tunnel()
            core.ctl("stop", core.TUNNEL)
            core.ctl("restart", core.SERVER)
            progress.step("reconnect")
            admin.resume_tunnel(credentials)
            active(admin, core)
            check(policy("list") == approved and admin.identity()[0].splitlines()[0] == device)
            lifecycle.verify_install(updated)
            progress.step("audit")
            evidence = run("runuser", "-u", "marvin", "--", core.PYTHON, "-IB", "-c", """
from contextlib import closing
import pysqlite3 as sql
with closing(sql.connect("file:/var/lib/marvin-server/state/core.sqlite?mode=ro", uri=True)) as db:
    print(" ".join(row[0] for row in db.execute(
        "SELECT event FROM audit WHERE object_id='server_admin' AND event IN ('policy.denied','policy.always') ORDER BY id DESC LIMIT 3")))
""")
            check(evidence == "policy.always policy.denied policy.always")
            report = dict(version=info["version"], restart=True, revoke_test=True, audit=evidence,
                          ca=read("mobile-pki"), revision=info["revision"])
            save("admin-update", report)
            atomic(BASE / "admin-update-014.json", json.dumps(report), 0o644)
            progress.step("complete")
            progress.write("succeeded")
        except BaseException as exc:
            progress.fail(exc)
            if granted:
                try:
                    policy("revoke", "server_admin")
                except Exception:
                    # Do not switch to a version unable to interpret an outstanding grant.
                    core.ctl("start", core.SERVER)
                    core.ctl("start", core.TUNNEL)
                    policy("revoke", "server_admin")
            core.ctl("stop", core.TUNNEL)
            core.ctl("stop", core.SERVER)
            core.publish(BASE / ORIGINAL, BASE / ".next", False, candidate_units, previous_units)
            for path, data in before.items():
                if data:
                    atomic(path, *data)
                elif path.exists():
                    path.unlink()
            core.ctl("daemon-reload")
            core.ctl("restart", "marvin-review.service")
            core.ctl("start", core.SERVER)
            core.ctl("start", core.TUNNEL)
            raise


def main(network, device):
    check(os.geteuid() == 0 and ROOT.parent == Path("/root") and ROOT.stat().st_uid == 0)
    progress = Progress()
    try:
        update(network, device, progress=progress)
    except BaseException as exc:
        progress.fail(exc)
        state = "needs_review"
        try:
            if os.readlink(BASE / "current") == ORIGINAL:
                subprocess.run(["systemctl", "is-active", "--quiet", "marvin-server.service"], check=True, timeout=5)
                subprocess.run(["systemctl", "is-active", "--quiet", "marvin-tunnel.service"], check=True, timeout=5)
                subprocess.run(["curl", "-fsS", "--max-time", "3", "http://127.0.0.1:8766/readyz"],
                               check=True, stdout=subprocess.DEVNULL)
                state = "rollback_verified" if "publish" in progress.steps else "unchanged"
        finally:
            progress.write(state)
        raise


if __name__ == "__main__":
    main(*sys.argv[1:])
