"""Standard administration. The worker receives typed values, never a shell or user-supplied Compose."""
import fcntl
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import subprocess
import sys
import time

from marvin.core.operations import sha
from .maintenance import Deploy, Directory, Ensure, Journal, Standard
from .linux import protected

KIT = Path("/opt/marvin-server/current/kit")
PACKAGES = {"diagnostics": ["jq", "sysstat", "lsof", "procps", "iproute2"],
            "backup": ["rsync", "zstd", "sqlite3"]}


def compose(step):
    # No interpolation, host bind, external volume, device, docker.sock or host namespace.
    return {"services": {"app": {
        "image": step.image, "user": "65534:65534", "read_only": True, "cap_drop": ["ALL"],
        "security_opt": ["no-new-privileges:true"], "pids_limit": 256, "mem_limit": f"{step.memory_mb}m",
        "cpus": 2, "tmpfs": ["/tmp:size=128m,nosuid,nodev"], "restart": "unless-stopped",
        "environment": {pair.name: pair.value for pair in step.settings},
        "ports": [f"127.0.0.1:{step.local_port}:{step.port}"],
        "logging": {"driver": "local", "options": {"max-size": "10m", "max-file": "2"}},
    }}, "networks": {"default": {"internal": True}}}


def unit(name):
    base = f"/usr/bin/docker compose --env-file /dev/null -p mvapp-{name} -f /etc/marvin-server/app-{name}.json"
    return f"""[Unit]
After=docker.service
Requires=docker.service
[Service]
Type=oneshot
RemainAfterExit=yes
TimeoutStartSec=180
ExecStart={base} up -d --wait --wait-timeout 90 --pull never
ExecStop={base} stop
[Install]
WantedBy=multi-user.target
"""


def app(step):
    from common import managed, read, require, run, save, verify_managed
    from install import CONFIG, UNITS, ctl, digest

    name = step.name
    service = f"mvapp-{name}.service"
    target = UNITS / service
    file = CONFIG / f"app-{name}.json"
    saved = read("applications", {})
    previous = saved.get(name)
    if previous:
        verify_managed(file)
        verify_managed(target, 0o644)
        require(digest(file) == previous and target.read_text() == unit(name), "conflict")
        require(run("systemctl", "show", "-p", "FragmentPath", "--value", service) == str(target)
                and not run("systemctl", "show", "-p", "DropInPaths", "--value", service), "conflict")
    if isinstance(step, Deploy):
        config = json.dumps(compose(step), sort_keys=True)
        if previous == sha(config):
            require(run("systemctl", "is-active", service) == "active", "not_running")
            return dict(name=name, digest=previous, active=True)
        require(previous == step.previous, "conflict")
        if not previous:
            require(not os.path.lexists(file) and not os.path.lexists(target) and
                    run("systemctl", "show", "-p", "LoadState", "--value", service) == "not-found"
                    and not run("docker", "ps", "-aq", "--filter", f"label=com.docker.compose.project=mvapp-{name}")
                    and f"mvapp-{name}_default" not in run("docker", "network", "ls", "--format", "{{.Name}}").split(),
                    "conflict")
        # No anonymous volumes. Upgrades replace only an ephemeral application.
        run("docker", "pull", step.image, timeout=900)
        require(run("docker", "image", "inspect", "-f", "{{len .Config.Volumes}}", step.image) == "0",
                "unmanaged_volume")
        old = file.read_text() if previous else None
        managed(target, unit(name), 0o644)
        managed(file, config)
        ctl("daemon-reload")
        try:
            require(not run("systemctl", "show", "-p", "DropInPaths", "--value", service), "conflict")
            ctl("restart", service)
            ctl("enable", service)
            require(run("systemctl", "is-active", service) == "active", "not_running")
            saved[name] = digest(file)
            save("applications", saved)
        except Exception:
            if old:
                managed(file, old)
                ctl("restart", service)
            else:
                ctl("stop", service)
            raise
    else:
        require(previous is not None, "not_managed")
        if step.action == "backup":
            return archive([file, target])
        if step.action != "status":
            ctl(step.action, service)
    return dict(name=name, digest=saved[name], active=run("systemctl", "is-active", service) == "active")


def archive(paths):
    from common import STATE, require, run
    from install import digest
    name = "snapshot-" + secrets.token_hex(12) + ".tar"
    target = STATE / name
    require(shutil.disk_usage(STATE).free > 5 * 1024**3, "space")
    run("tar", "--one-file-system", "-cf", target, "--", *paths, timeout=600)
    target.chmod(0o600)
    run("tar", "-tf", target, timeout=180)
    return dict(snapshot=name, sha256=digest(target))


def n8n(step):
    import workflows as w
    from common import administration, read, require, run, save
    from marvin.server.n8n.runtime import readiness_problem

    if isinstance(step, Ensure):
        # Keep the application private even during the first owner/setup request.
        if not read("compose"):
            require(not read("n8n-effects") and not w.SETTINGS.exists(), "conflict")
        host, peer = w.prepare()
        require(readiness_problem(5678) is None, "not_ready")
        if not read("workflow"):
            w.tls.certificates()
            w.tls.configure_proxy()
            values = read("automatic-owner")
            if not values:
                require(not read("n8n-effects") and not read("tokens"), "conflict")
                values = {k: "Aa2-" + secrets.token_hex(24) for k in ("password", "form", "owner")}
                values["email"] = "marvin-owner@example.invalid"
                save("automatic-owner", values)
            tokens = read("tokens") or {k: secrets.token_hex(32) for k in
                                        ("manage-read", "manage-propose", "webhook-echo_report")}
            save("tokens", tokens)
            w.setup(host, peer, {**values, **tokens})
        if not read("provisioned"):
            administration(workflows=True)
            save("provisioned", True)
    else:
        plan = read("compose")
        require(plan and plan.get("started"), "not_managed")
        w.volume(plan)
        if step.action == "backup":
            data = w.snapshot()
            return dict(name="n8n", snapshot=Path(data["folder"]).name, sha256=data["archive"])
        if step.action in ("start", "restart"):
            run(*w.COMPOSE, step.action, timeout=120)
    # Resolve the current Compose member, not the name convention of a
    # particular Compose build. A readiness probe does not authorize publishing.
    plan = read("compose")
    w.volume(plan)
    container = run(*w.COMPOSE, "ps", "-q", "n8n")
    require(bool(re.fullmatch("[0-9a-f]{12,64}", container)), "container_missing")
    template = ('{{.Image}} {{index .Config.Labels "marvin.owner"}} '
                '{{index .Config.Labels "com.docker.compose.project"}} '
                '{{index .Config.Labels "com.docker.compose.service"}} '
                '{{.State.Status}} {{.State.Health.Status}} {{json .NetworkSettings.Ports}}')
    for _ in range(60 if step.action != "status" else 1):
        info = run("docker", "container", "inspect", "--format", template, container).split(maxsplit=6)
        require(len(info) == 7 and info[1:4] == [plan["identity"], w.PROJECT, "n8n"], "wrong_container")
        require(info[0] == protected.IMAGE, "wrong_image")
        bindings = {k: v for k, v in json.loads(info[6]).items() if v}
        require(bindings == {"5678/tcp": [{"HostIp": "127.0.0.1", "HostPort": "5678"}]}, "wrong_binding")
        if info[4:6] == ["running", "healthy"] and readiness_problem(5678) is None:
            return dict(name="n8n", health="ready", port=5678, publication="loopback")
        time.sleep(1)
    raise ValueError("not_ready")


def perform(step):
    from common import private_path, read, require, run, save
    from wizard import PACKAGES as dependencies, dependencies as install
    if isinstance(step, Journal):
        result = protected.read(protected.Journal(kind="journal", source=step.source, limit=step.limit,
                                                  start=time.time() - 86400))
        return result.model_dump(mode="json", exclude={"cursor"})
    if isinstance(step, Directory):
        base = private_path("/srv/marvin-apps")
        folders = read("app-directories", {})
        if not base.exists():
            base.mkdir(mode=0o755)
        path = private_path(base / step.name)
        if step.name in folders:
            info = path.lstat()
            require(info.st_uid == 0 and info.st_mode == stat.S_IFDIR | int(folders[step.name], 8), "conflict")
        else:
            path.mkdir(mode=0o700)
        path.chmod(int(step.mode, 8))
        folders[step.name] = step.mode
        save("app-directories", folders)
        return dict(directory=str(path), mode=step.mode)
    if isinstance(step, Ensure):
        packages = PACKAGES.get(step.component, dependencies["docker"])
        if step.component == "n8n":
            packages = [*packages, *dependencies["n8n"]]
        install(packages, refresh=step.update)
        if step.component == "n8n":
            return n8n(step)
        if step.component == "docker":
            run("systemctl", "enable", "--now", "docker.service")
            run("docker", "compose", "version")
        for pkg in packages:
            require(run("dpkg-query", "-W", "-f=${Status}", pkg) == "install ok installed", "not_ready")
        return dict(ready=step.component)
    if step.name == "n8n":
        return n8n(step)
    return app(step)


def main():
    if os.geteuid() != 0:
        return 1
    os.umask(0o022)
    sys.path.insert(0, str(KIT))
    step_number = 0
    try:
        job = Standard.model_validate_json(sys.stdin.buffer.read(73729))
        if job.command.fingerprint() != job.digest:
            raise ValueError("conflict")
        lock = os.open("/opt", os.O_DIRECTORY | os.O_NOFOLLOW)
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for step_number, step in enumerate(job.command.steps, 1):
            result = perform(step)
            print(json.dumps(dict(step=step_number, result=result)), flush=True)
        return 0
    except Exception as exc:
        # Never pass installer subprocess output, request data, credentials or tracebacks to MCP.
        reason = "check_failed"
        if isinstance(exc, subprocess.CalledProcessError):
            reason = "dependency_or_service_failed"
        elif type(exc) is ValueError and str(exc) in {"conflict", "not_ready", "space", "not_managed", "unmanaged_volume",
                                                     "container_missing", "wrong_container", "wrong_image", "wrong_binding"}:
            reason = str(exc)
        print(json.dumps(dict(step=step_number, error=reason, inspect_before_retry=True)), flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
