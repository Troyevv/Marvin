"""One console and one lock for all Debian installation stages."""
import argparse
import contextlib
import fcntl
import getpass
import json
import os
import platform
import pwd
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import install as core
import lifecycle
import administration as admin
from common import STATE, approved, read, require, run, save, secret
from releases import latest, metadata, version

PACKAGES = {"core": ["ca-certificates", "curl", "passwd", "util-linux", "diffutils", "iproute2"]}
PACKAGES.update(amnezia=["nftables", "procps", "openssh-server"], adguard=["iptables"])
PACKAGES.update(docker=["docker.io", "docker-cli", "docker-compose"],
                n8n=["apache2-bin", "openssl", "openssh-server", "nftables"],
                desktop=["openssh-server"], tunnel=[])
OPTIONS = set(PACKAGES) - {"core"}
BEELINK = set(OPTIONS)


def profile(value):
    require(isinstance(value, dict) and value.get("schema") == 1
            and not value.keys() - {"schema", "profile", "components", "files", "confirm"},
            "Нужен профиль schema 1 без встроенных реквизитов")
    mode = value.get("profile")
    parts = value.get("components", [])
    require(mode in ("core", "custom", "beelink") and isinstance(parts, list)
            and all(isinstance(part, str) and part in OPTIONS for part in parts)
            and (not parts or mode == "custom"), "Неверный профиль или состав")
    files = value.get("files", {})
    fields = {"email", "password", "form", "owner", "amnezia", "lan", "runtime_key"}
    require(isinstance(files, dict) and files.keys() <= fields
            and all(isinstance(path, str) and path.startswith("/")
                    for path in files.values()), "Допустимы только пути к реквизитам")
    # Both the native pair and an existing AdGuard-first pair need AmneziaWG.
    selected = {"core"} | (BEELINK if mode == "beelink" else set(parts))
    if "adguard" in selected:
        selected.add("amnezia")
    if "n8n" in selected:
        selected.add("docker")
    return selected


def choose():
    print("Marvin Server · Debian 13 amd64\n1  Core — только локальный сервер")
    if OPTIONS:
        print("2  Выбрать компоненты")
    if BEELINK:
        print("3  Beelink — все компоненты, обязательны оба VPN и блокировка выхода")
    answer = input("Профиль [1] > ").strip() or "1"
    if answer == "1":
        return {"schema": 1, "profile": "core"}
    if OPTIONS and answer == "2":
        return {"schema": 1, "profile": "custom",
                "components": [part for part in sorted(OPTIONS) if approved("Добавить " + part + "?")]}
    require(BEELINK and answer == "3", "Неизвестный профиль")
    return {"schema": 1, "profile": "beelink"}


def answers(parts):
    """Only in memory. The persisted selection never contains these fields."""
    values = {}
    if "amnezia" in parts and not core.external_failover() and not read("vpn"):
        print("Подготовьте закрытый экспорт AmneziaWG. После применения потребуется новый вход SSH из LAN.")
        values["amnezia"] = input("Абсолютный путь к файлу .conf владельца root > ").strip()
        values["lan"] = input("Подключённая сеть LAN для SSH, например 192.168.1.0/24 > ").strip()
    if "n8n" in parts and not read("workflow"):
        print("Для n8n нужны три разных пароля от 12 символов. Используйте буквы обоих регистров и цифры.")
        for key, prompt in (("email", "Email владельца n8n"), ("password", "Пароль владельца n8n"),
                            ("form", "Пароль формы для marvin"), ("owner", "Секрет подтверждения Marvin")):
            values[key] = getpass.getpass(prompt + " > ")
    if "tunnel" in parts and (not (core.CONFIG / "tunnel.env").exists() or
                              (core.query("-p", "UnitFileState", core.TUNNEL) != "enabled"
                               and approved("Заменить реквизиты отключённого туннеля?"))):
        values["tunnel_id"] = input("Выделенный Tunnel ID Marvin Server > ").strip()
        values["runtime_key"] = getpass.getpass("Минимальный runtime-ключ туннеля > ")
    return values


def preflight(parts, record, pending):
    require(time.time() > 1754697600 and os.cpu_count(), "Проверьте часы и CPU")
    ram = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    require(ram >= (1700 if "n8n" in parts else 450) * 1024**2, "Недостаточно RAM")
    require(shutil.disk_usage("/opt").free >= 900 * 1024**2, "Мало места в /opt")
    used = int(run("du", "-sx", "--block-size=1", core.DATA).split()[0]) if core.DATA.exists() else 0
    require(shutil.disk_usage("/var").free > used + (6 if "n8n" in parts else 1) * 1024**3,
            "Недостаточно места в /var для данных, образов и копии")
    if not record and not pending:
        for path in (core.DATA, core.CONFIG, core.CURRENT, core.BASE / ".next", core.BASE / ".bootstrap"):
            require(not os.path.lexists(path), f"Обнаружен прежний профиль или ресурс {path}")
        require(not any(core.unit_pair()), "Чужие службы Marvin")
        names = {u.pw_name for u in pwd.getpwall()} | {g.gr_name for g in core.grp.getgrall()}
        require(not names.intersection(("marvin", "marvin-tunnel")), "Имена служб заняты")
        for port in (8766, 8767):
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", port))
    if "n8n" in parts and not read("compose"):
        for port in (5678, 18443, 19443, 18767):
            with socket.socket() as sock:
                try:
                    sock.bind(("0.0.0.0", port))
                except OSError:
                    raise ValueError(f"Порт {port} занят до установки n8n") from None
        if shutil.which("docker") and Path("/run/docker.sock").exists():
            import workflows
            require(not run("docker", "ps", "-aq", "--filter",
                            "label=com.docker.compose.project=" + workflows.PROJECT),
                    "Обнаружен неуправляемый проект n8n")
    if core.external_failover():
        # Fail before recording pending, stopping the admin plane or installing packages.
        core.check_failover(Path(__file__).resolve().parents[1])
    elif "amnezia" in parts and not read("vpn"):
        import network
        if shutil.which("nft") and shutil.which("ip"):
            network.check_conflicts()
        for service in ("ufw", "firewalld"):
            require(core.query("-p", "ActiveState", service + ".service") != "active",
                    "Уже действует межсетевой экран " + service)
    try:
        socket.getaddrinfo("deb.debian.org", 443)
        dns = True
    except OSError:
        dns = False
    installing = parts - {"amnezia", "adguard"} if core.external_failover() else parts
    return dict(cpu=os.cpu_count(), ram=ram, debian_dns=dns, components=sorted(parts),
                packages=sorted({pkg for part in installing for pkg in PACKAGES[part]}))


def dependencies(packages, *, refresh=False):
    missing = []
    for package in packages:
        status = subprocess.run(["dpkg-query", "-W", "-f=${Status}", package],
                                capture_output=True, text=True)
        if refresh or status.stdout != "install ok installed":
            missing.append(package)
    if not missing:
        return
    with tempfile.TemporaryDirectory() as work:
        sources = Path(work) / "debian.list"
        signed = "deb [signed-by=/usr/share/keyrings/debian-archive-keyring.gpg]"
        sources.write_text(f"{signed} http://deb.debian.org/debian trixie main\n"
                           f"{signed} http://deb.debian.org/debian trixie-updates main\n"
                           f"{signed} http://deb.debian.org/debian-security trixie-security main\n")
        apt = ["apt-get", "-o", f"Dir::Etc::sourcelist={sources}", "-o", "Dir::Etc::sourceparts=-",
               "-o", "APT::Get::List-Cleanup=0", "-o", "APT::Update::Error-Mode=any",
               "-o", "Acquire::AllowInsecureRepositories=false", "-o", "APT::Get::AllowUnauthenticated=false"]
        os.environ["DEBIAN_FRONTEND"] = "noninteractive"
        run(*apt, "update", timeout=600)
        run(*apt, "install", "-y", "--no-install-recommends", "--no-remove", *missing, timeout=1800)


def status():
    try:
        run(core.PYTHON, "-IB", core.CURRENT / "ready.py", timeout=10)
        return "running"
    except (OSError, subprocess.SubprocessError):
        return "error"


def components(config, parts, interactive):
    result = {"core": status(), "components": {name: "skipped" for name in OPTIONS}}
    import connections

    def attempt(name, action):
        try:
            dependencies(PACKAGES[name])
            result["components"].update(action())
        except Exception as exc:
            result["components"][name] = "limited"
            reason = str(exc) if type(exc) is ValueError else type(exc).__name__
            if isinstance(exc, subprocess.CalledProcessError):
                reason = f"{Path(exc.cmd[0]).name} (код {exc.returncode})"
            if isinstance(exc, FileNotFoundError) and exc.filename:
                reason = "Отсутствует " + Path(exc.filename).name
            result[name + "_reason"] = reason

    if interactive and config.get("profile") == "beelink" and not read("admin-local"):
        if approved("Подключить Linux Shell к общему Gateway до установки VPN?"):
            try:
                dependencies(["openssl", "openssh-server"])
                result["admin"] = admin.setup()
                result["shell_permission"] = admin.offer_permission()
            except (ValueError, OSError, subprocess.SubprocessError) as exc:
                result["admin_reason"] = str(exc) if type(exc) is ValueError else type(exc).__name__
    if "tunnel" in parts:
        attempt("tunnel", lambda: connections.tunnel(config, interactive))
    if "docker" in parts:
        def docker():
            run("systemctl", "enable", "--now", "docker.service")
            run("docker", "compose", "version")
            if "n8n" in parts:
                dependencies(PACKAGES["n8n"])
                image = next(row.split()[1] for row in (core.CURRENT / "n8n/compose.yaml").read_text().splitlines()
                             if row.strip().startswith("image:"))
                if subprocess.run(["docker", "image", "inspect", image], capture_output=True).returncode:
                    run("docker", "pull", image, timeout=1200)
            return {"docker": "running"}
        attempt("docker", docker)
    if "amnezia" in parts:
        import network
        try:
            if not core.external_failover():
                dependencies([pkg for part in parts & {"adguard", "amnezia"} for pkg in PACKAGES[part]])
            network.install(config, interactive, parts)
            report = network.report()
            if "adguard" not in parts:
                report["adguard"] = "skipped"
            result["components"].update(report)
        except (ValueError, KeyError, OSError, subprocess.SubprocessError) as exc:
            result["components"]["amnezia"] = "limited"
            result["vpn_reason"] = str(exc) if type(exc) is ValueError else type(exc).__name__
            if "adguard" in parts:
                result["components"]["adguard"] = "awaiting_owner"
    if "desktop" in parts:
        attempt("desktop", lambda: connections.desktop(interactive))
    protected = ("amnezia" not in parts or
                 (result["components"].get("kill_switch") == "running" and result["components"].get("active")))
    if not protected and "n8n" in parts:
        result["n8n_reason"] = "Настройка отложена до подтверждения активного VPN и kill switch"
    elif "n8n" in parts and result["components"]["docker"] != "running":
        result["n8n_reason"] = "Настройка отложена до готовности Docker и образа n8n"
    elif "n8n" in parts:
        def n8n():
            import workflows
            workflows.install(config, interactive)
            require(json.loads(run("curl", "-fsS", "http://127.0.0.1:8766/readyz"))["n8n"] == "running",
                    "Не подтверждена готовность провайдера n8n")
            return {"n8n": "running", "https": "running"}
        attempt("n8n", n8n)
    for component in parts - {"core"}:
        if result["components"][component] == "skipped":
            result["components"][component] = "limited"
    result["core"] = status()
    result["ready"] = result["core"] == "running" and all(
        result["components"].get(name) == "running" for name in parts - {"core"})
    if "amnezia" in parts:
        result["ready"] &= result["components"].get("kill_switch") == "running"
        result["ready"] &= result["components"].get("application") == "running"
    if "adguard" in parts:
        result["ready"] &= result["components"].get("failover") == "running"
    if read("admin-local"):
        result["admin"] = admin.report()
    if config.get("profile") == "beelink":
        state = result.get("admin", {})
        if not (state.get("polling") == "running" and state.get("root") == "enrolled"
                and state.get("https") == "running"):
            result["ready"] = False
            result["admin_resume"] = "bash marvin admin"
    if not result["ready"]:
        result["resume"] = "bash marvin"
    return result


def apply(args, info, key):
    record = read("installed")
    pending = read("pending")
    require(not pending or pending == info["digest"], "Возобновите тем же комплектом")
    if record and not pending:
        lifecycle.verify_install(record)
    if args.action == "admin":
        require(record and not pending and not args.profile and info["core_schema"] == record["core_schema"]
                and status() == "running", "Нужны действующий Core и интерактивная консоль")
        require(record["digest"] == info["digest"] or version(info["version"]) > version(record["version"]),
                "Для Gateway нужна текущая или более новая поставка")
        print("Обновление Gateway на месте. Core и действующий туннель кратко перезапустятся. "
              "Сохраните доступ к консоли. Плагин, устройство, VPN, Docker и Desktop сохраняются.")
        require(approved("Настроить службы и установить недостающие openssl и openssh-server?"), "Отмена")
        dependencies(["openssl", "openssh-server"])
        fd = os.open(core.BASE, os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            lifecycle.verify_install(record)
            before = admin.identity()
            updated = admin.upgrade(record, info)
            state = admin.setup()
            require(admin.identity() == before and read("installed") == updated, "Изменились профиль или доступ")
            lifecycle.verify_install(updated)
            permission = admin.offer_permission()
            return dict(core=status(), admin=state, identity="unchanged", device_id=before[0].splitlines()[0],
                        shell_permission=permission, version=updated["version"],
                        ready=state["polling"] == "running" and state["root"] == "enrolled"
                        and state["https"] == "running")
        finally:
            os.close(fd)
    if args.action == "check":
        try:
            available = info if args.offline else latest(key)
        except (OSError, ValueError, subprocess.SubprocessError):
            return dict(installed=record, available=None, ready=False,
                        reason="Не удалось проверить подписанный канал Linux. Установка сохранена.")
        return dict(installed=record, available=available)
    if args.action == "status":
        result = dict(installed=record, core=status(), pending=pending)
        if read("admin-local"):
            result["admin"] = admin.report()
        if read("compose"):
            result["n8n"] = json.loads(run("curl", "-fsS", "http://127.0.0.1:8766/readyz"))["n8n"]
        if record and "tunnel" in record["components"]:
            import connections
            try:
                result["polling"] = connections.polling(connections.health())
                result["delivery"] = "running" if read("delivery") == connections.instance()["instance_id"] else "awaiting_owner"
            except (KeyError, OSError, ValueError, subprocess.SubprocessError):
                result["polling"] = "limited"
        if record and "desktop" in record["components"]:
            import connections
            result["desktop_connected"] = connections.asyncio.run(connections.connected())
        if core.external_failover() or read("vpn"):
            import network
            result["vpn"] = network.report()
        return result
    if args.action in {"restore", "emergency", "remove", "backup"}:
        require(record and not pending and not args.profile, "Нужна завершённая установка и консоль")
        if args.action == "remove":
            require(approved("Остановить и удалить службы? Данные и снимок сохранятся."), "Отмена")
            purge = args.purge and approved("Удалить также данные, токены и UID? Копия останется.")
            if read("vpn"):
                import network
                keep = approved("Сохранить VPN и защиту? Для этого останется код таймера.")
                if not keep:
                    require(approved("Отключить VPN и разрешить прямой выход в Интернет?"), "Отмена")
                    network.uninstall()
                require(not keep or not purge, "Очистка данных требует отключения VPN")
            if read("compose", {}).get("started"):
                import workflows
                workflows.remove(purge)
            admin.stop(remove=True, purge=purge)
            return dict(snapshot=lifecycle.remove(record, purge, keep_code=bool(read("vpn"))))
        if args.action == "backup":
            require(approved("Остановить службы для снимка?"), "Отмена")
            resume = core.pause_tunnel()
            core.ctl("stop", core.SERVER)
            try:
                snapshot = lifecycle.backup()
                if read("compose", {}).get("started"):
                    import workflows
                    snapshot["n8n"] = workflows.snapshot()
                    save("snapshot", snapshot)
                return dict(snapshot=snapshot)
            finally:
                core.activate(resume)
        snapshot = json.loads(secret(args.snapshot)) if args.snapshot else read("snapshot")
        require(snapshot and approved(f"Вернуть {snapshot}? Позднейшие записи будут потеряны."), "Отмена")
        if args.action == "emergency":
            require(approved("Внешний ключ отозван? Закрыть права и заменить маршрутный ключ?"), "Отмена")
        admin.stop()
        if snapshot.get("n8n"):
            require(approved("Остановить n8n и вернуть проверенную копию тома? Новые исполнения будут потеряны."),
                    "Отмена восстановления")
            import workflows
            core.ctl("disable", "--now", core.TUNNEL)
            workflows.restore(snapshot["n8n"])
        return dict(report=lifecycle.recover("full" if args.action == "emergency" else "sqlite", snapshot))

    interactive = not args.profile
    if args.profile:
        config = json.loads(secret(args.profile))
    elif record:
        config = record["selection"]
    else:
        config = choose()
    parts = profile(config)
    if record:
        require(set(record["components"]) <= parts, "Удаление компонентов требует отдельного решения")
        old, new = version(record["version"]), version(info["version"])
        if record["digest"] != info["digest"]:
            require(args.action in ("update", "rollback", "plan"), "Выберите update или rollback")
            if args.action == "rollback":
                require(old > new and record["core_schema"] == info["core_schema"],
                        "Откат возможен только при совместимой схеме")
            else:
                require(new > old, "Нужна более новая версия")
    else:
        require(args.action in ("install", "plan"), "Сначала установите Core")
    plan = preflight(parts, record, pending)
    if core.external_failover():
        plan["vpn"] = {"managed_by": core.FAILOVER, "primary": "adguard", "reserve": "amnezia"}
    plan.update(release=info, installed=record, downtime="Остановка Core и туннеля, снимок SQLite" if record else None)
    if args.action == "plan":
        return plan
    if interactive:
        print(json.dumps(plan, ensure_ascii=False, indent=2))
        require(approved("Установить указанные пакеты и службы с автозапуском?"), "Отмена")
        # Do not let an incomplete optional component leak fields into the
        # automation profile, release record, plan, exceptions or subprocesses.
        config = dict(config, answers=answers(parts))
    else:
        require(config.get("confirm") == info["digest"], "Для согласия укажите confirm с digest поставки")
    core.directory(core.BASE, 0, 0o755, True)
    fd = os.open(core.BASE, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        save("pending", info["digest"])
        dependencies(PACKAGES["core"])
        archive = Path(f"marvin-server-{info['revision']}.tar.gz")
        if read("compose", {}).get("started") and args.action in ("update", "rollback"):
            import workflows
            workflows.snapshot()
        with tempfile.TemporaryDirectory(dir=core.BASE) as work:
            if record and record["digest"] == info["digest"] and not pending and status() == "running":
                tree = core.unpack(archive, info["digest"], Path(work))
                core.stage(tree, info["digest"])
            else:
                admin.stop()
                core.install(archive, info["digest"], Path(work), revision=info["revision"], interactive=interactive)
                if read("admin-local"):
                    admin.provision(None)
        selection = {k: v for k, v in config.items() if k in ("schema", "profile", "components")}
        result = dict(info, selection=selection, components=sorted(parts),
                      uids={user: pwd.getpwnam(user).pw_uid for user in ("marvin", "marvin-tunnel")})
        save("installed", result)
        if not record:
            atomic_key = STATE / "release.pgp"
            shutil.copyfile(key, atomic_key)
            atomic_key.chmod(0o600)
        (STATE / "pending").unlink()
        return dict(installed=result, **components(config, parts, interactive))
    finally:
        os.close(fd)


def main(argv):
    parser = argparse.ArgumentParser(description="Мастер Marvin Server")
    parser.add_argument("action", choices=("admin", "plan", "install", "status", "check", "update", "rollback",
                                          "backup", "restore", "emergency", "remove"), nargs="?", default="install")
    parser.add_argument("--profile", type=Path)
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--snapshot", type=Path)
    parser.add_argument("--purge", action="store_true")
    args = parser.parse_args(argv)
    output = sys.stdout
    try:
        distro = platform.freedesktop_os_release()
        require(os.geteuid() == 0 and platform.machine() == "x86_64" and distro["ID"] == "debian"
                and distro["VERSION_ID"] == "13" and Path("/proc/1/comm").read_text().strip() == "systemd",
                "Нужны root и Debian 13 amd64 с systemd")
        os.umask(0o022)
        with contextlib.ExitStack() as stack:
            fd = os.open("/opt", os.O_DIRECTORY | os.O_NOFOLLOW)
            stack.callback(os.close, fd)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            key = STATE / "release.pgp"
            if not key.exists():
                key = Path("marvin.pgp")
            info = metadata(Path("."), key)
            if args.profile:
                # The child processes also inherit fd 1. Reserve the original
                # descriptor for exactly one machine-readable result.
                output = os.fdopen(os.dup(1), "w", encoding="utf-8")
                os.dup2(2, 1)
                stack.enter_context(contextlib.redirect_stdout(sys.stderr))
            elif args.action not in ("check", "status", "plan"):
                require(sys.stdin.isatty() and sys.stdout.isatty() and
                        os.path.samestat(os.fstat(0), os.fstat(1)), "Нужна доверенная консоль или --profile")
            result = apply(args, info, key)
        print(json.dumps(result, ensure_ascii=False), file=output)
        return 0 if result.get("ready", True) and result.get("core", "running") == "running" else 2
    except (Exception, KeyboardInterrupt) as exc:
        reason = str(exc) if type(exc) is ValueError else type(exc).__name__
        if isinstance(exc, subprocess.CalledProcessError):
            reason = f"{Path(exc.cmd[0]).name} (код {exc.returncode})"
        print(json.dumps(dict(state="error", reason=reason, resume="Повторите мастер с тем же комплектом"),
                         ensure_ascii=False), file=output)
        return 1
