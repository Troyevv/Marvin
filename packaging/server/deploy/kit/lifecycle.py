import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import install as core
from common import run, read, save, atomic, require, digest, STATE


def verify_install(record):
    require(core.CURRENT.is_symlink() and os.readlink(core.CURRENT) == record["digest"],
            "Неизвестный current, проверьте историю установки")
    for name in ("marvin", "marvin-tunnel"):
        require(core.account(name, False).pw_uid == record["uids"][name], "Сменился UID службы")
    require(core.unit_pair() == [(core.CURRENT / name).read_bytes() for name in (core.SERVER, core.TUNNEL)],
            "Обнаружена правка unit-файла")


def backup():
    output = run("runuser", "-u", "marvin", "--", core.PYTHON, "-IB", core.CURRENT / "backup.py", core.PROFILE)
    result = dict(line.split("=", 1) for line in output.splitlines())
    save("snapshot", result)
    return result


def recover(mode, snapshot):
    core.ctl("disable", "--now", core.TUNNEL)
    core.ctl("disable", core.SERVER)
    cmd = ["runuser", "-u", "marvin", "--", core.PYTHON, "-IB", "-m", "marvin.server.recovery",
           "--profile", core.PROFILE, "--mode", mode, "--backup", snapshot["backup"],
           "--device-id", snapshot["device_id"], "--sha256", snapshot["sha256"]]
    if mode == "sqlite":
        with subprocess.Popen(cmd + ["--wait-stop"], stdout=subprocess.PIPE, text=True) as process:
            require(process.stdout.readline().startswith("Экземпляр зафиксирован"), "Нет отметки Core")
            core.ctl("stop", core.SERVER)
            report = process.communicate(timeout=210)[0]
            require(process.returncode == 0, "Сверьте историю восстановления и аудит")
    else:
        core.ctl("stop", core.SERVER)
        for name in ("control-plane", "tunnel.env"):
            path = core.CONFIG / name
            if path.exists():
                os.replace(path, STATE / ("revoked-" + name))
        folder = Path(run("runuser", "-u", "marvin", "--", "mktemp", "-d", core.DATA / "rotate.XXXXXXXX"))
        target = folder / "new"
        report = run(*cmd, "--new-route-key", target)
        key = core.private(target, core.account("marvin", False).pw_uid)[0]
        require(len(key) == 64, "Не завершена ротация ключа")
        atomic(core.ROUTE, key)
        target.unlink()
    core.activate(None)
    return report


def remove(record, purge, keep_code=False):
    verify_install(record)
    core.ctl("disable", "--now", core.TUNNEL)
    core.ctl("disable", "--now", core.SERVER)
    snapshot = backup()
    if purge:
        # Keep a root-only copy outside the service account's home.
        preserved = STATE / "last-snapshot"
        preserved.mkdir(mode=0o700)
        for name in ("core.sqlite", "workflows.json"):
            source = Path(snapshot["backup"]).parent / name
            if source.exists():
                require(source.is_file() and not source.is_symlink() and
                        digest(source) == snapshot["sha256" if name == "core.sqlite" else "workflows_sha256"],
                        "Снимок не прошёл проверку")
                shutil.copyfile(source, preserved / name)
        snapshot["backup"] = str(preserved / "core.sqlite")
        save("snapshot", snapshot)
    for name in (core.SERVER, core.TUNNEL):
        (core.UNITS / name).unlink()
    core.ctl("daemon-reload")
    if not keep_code:
        core.CURRENT.unlink()
    if purge:
        # Include credentials from interrupted onboarding and revoked tunnel
        # files. Deliberately keep the independently protected backup material.
        for name in ("tokens", "n8n-effects", "revoked-control-plane", "revoked-tunnel.env"):
            (STATE / name).unlink(missing_ok=True)
        if (STATE / "adguard").exists():
            shutil.rmtree(STATE / "adguard")
        for root in (core.DATA, core.CONFIG):
            shutil.rmtree(root)
        for user in record["uids"]:
            run("userdel", user)
    save("removed", dict(purged=purge, snapshot=snapshot))
    return snapshot
