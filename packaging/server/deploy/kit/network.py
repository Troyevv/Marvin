"""Install only the requested network units. Entry point for oneshot checks."""
import ipaddress
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).parent))
import vpn
import install as core
from vpn_portal import snapshot
from common import STATE, approved, atomic, managed, read, require, run, save, secret
from install import CONFIG, CURRENT, PYTHON, UNITS, ctl

COMMAND = f"{PYTHON} -IB {CURRENT}/kit/network.py"
GUARD = "marvin-guard.service"
WATCH = "marvin-watch.timer"


def unit(name, body):
    require(not any((UNITS / (name + ".d")).glob("*.conf")), f"Обнаружен drop-in {name}")
    managed(UNITS / name, body, 0o644)


def install_units(cfg):
    policy = vpn.rules(cfg)
    run("nft", "-c", "-f", "-", data=policy.encode())
    managed(CONFIG / "guard.nft", policy)
    unit(GUARD, f"""[Unit]
DefaultDependencies=no
After=local-fs.target nftables.service
Before=network-pre.target network.target docker.service shutdown.target
Wants=network-pre.target
Conflicts=shutdown.target
OnFailure=emergency.target
OnFailureJobMode=isolate
[Service]
Type=oneshot
ExecStart=/usr/sbin/nft -f {CONFIG}/guard.nft
RemainAfterExit=yes
[Install]
WantedBy=sysinit.target
RequiredBy=network-pre.target docker.service
""")
    unit("marvin-vpn.service", f"""[Unit]
Requires={GUARD}
After={GUARD} network.target
[Service]
Type=exec
ExecStart={CURRENT}/amneziawg-go -f {vpn.AWG}
ExecStartPost={COMMAND} configure
Restart=always
RestartSec=10
UMask=0077
CapabilityBoundingSet=CAP_NET_ADMIN CAP_NET_RAW
NoNewPrivileges=yes
StandardOutput=null
StandardError=null
[Install]
WantedBy=multi-user.target
""")
    unit("marvin-watch.service", f"""[Unit]
After={GUARD} network.target
Requires={GUARD}
[Service]
Type=oneshot
ExecStart={COMMAND} tick
TimeoutStartSec=60
""")
    unit(WATCH, """[Timer]
OnBootSec=15
OnUnitInactiveSec=15
AccuracySec=1
[Install]
WantedBy=timers.target
""")
    ctl("daemon-reload")


def recent_ssh(start, lan):
    events = run("journalctl", "--no-pager", "-q", "--since", "@" + str(start), "-o", "cat",
                 "_COMM=sshd-session", "_COMM=sshd")
    for ip in re.findall(r"^Accepted \S+ for \S+ from ([0-9.]+) port ", events, re.M):
        if ipaddress.ip_address(ip) in ipaddress.ip_network(lan):
            return True
    return False


def check_conflicts():
    require(not any(Path("/sys/class/net").glob("tun*")) and
            not any(Path("/sys/class/net").glob("wg*")), "Обнаружен работающий VPN")
    require("table inet marvin_vpn" not in run("nft", "list", "tables"), "Чужая таблица marvin_vpn")
    require(not any(Path("/sys/class/net", name).exists() for name in (vpn.AWG, vpn.AD))
            and not Path("/run/netns", vpn.NS).exists(), "Занята сеть Marvin")
    require(not re.search(r"^124(?:79|8[0-5]):", vpn.ip("rule"), re.M), "Занято правило маршрутизации")
    require(not any(item.get("table") in (48240, 48241, 48242)
                    for item in json.loads(vpn.ip("-j", "route", "show", "table", "all"))), "Занята таблица VPN")


def install(config, interactive, parts):
    if core.external_failover():
        require(not read("vpn"), "Конфликт контроллеров VPN")
        return
    cfg = read("vpn")
    if not cfg:
        check_conflicts()
        files = config.get("files", {})
        path = files.get("amnezia") or config.get("answers", {}).get("amnezia", "")
        data = secret(path)
        fields = vpn.parse(data)
        lan = vpn.lan_network(config["answers"]["lan"] if interactive else secret(files["lan"]))
        require(any(route.get("dst") == lan for route in json.loads(vpn.ip("-j", "route"))),
                "LAN не совпадает с подключённой сетью")
        require(interactive and approved(f"Оставить LAN {lan}, закрыть внешний IPv4, IPv6 и DNS вне VPN?"),
                "Запустите bash marvin в консоли для подтверждения LAN и свежего SSH")
        cfg = dict(lan=lan, endpoint=fields["endpoint"], port=fields["port"], authorized=False)
        managed(CONFIG / "amnezia.conf", data)
        save("vpn", cfg)
    if "adguard" in parts and not cfg["authorized"] and interactive:
        import reserve
        try:
            reserve.authorize()
            cfg["authorized"] = True
            save("vpn", cfg)
        except (OSError, ValueError, subprocess.SubprocessError):
            print("Вход AdGuard не завершён. Повторите bash marvin для штатной авторизации.")
    install_units(cfg)
    confirm = not read("ssh-confirmed")
    if confirm:
        ctl("enable", "--now", "ssh.service")
        start = int(time.time()) + 1
        run("systemd-run", "--unit=marvin-recover", "--collect", "--on-active=180s", *COMMAND.split(), "rollback")
    ctl("enable", "--now", GUARD)
    ctl("enable", "--now", "marvin-vpn.service")
    if confirm:
        print("Откройте свежий административный SSH-вход из LAN в течение 150 секунд. Мастер проверит его сам.")
        for _ in range(75):
            time.sleep(2)
            if recent_ssh(start, cfg["lan"]):
                save("ssh-confirmed", True)
                ctl("stop", "marvin-recover.timer")
                break
        require(read("ssh-confirmed"), "Нет нового входа SSH, выход закрыт. Повторите bash marvin.")
    result = vpn.tick()
    if not result["reserve"] and cfg["authorized"]:
        time.sleep(6)
        result = vpn.tick()
    try:
        if result["primary"] and result["reserve"] and not read("failover") and interactive:
            if approved("Проверить отказ Amnezia и возврат? Текущие внешние соединения могут оборваться."):
                ctl("stop", WATCH, "marvin-watch.service")
                vpn.exercise()
    finally:
        ctl("enable", "--now", WATCH)
    return result


def external_report():
    # This profile mirrors AdGuard routes. It cannot certify the Beelink kill switch.
    state = snapshot()
    active = state.get("active")
    if active not in ("amnezia", "adguard") or state.get(active) is not True:
        active = None
    return dict(managed_by=core.FAILOVER, primary="adguard", reserve="amnezia", active=active,
                manual=state.get("manual"), kill_switch="unmanaged", application="limited",
                adguard="running" if state.get("adguard") is True else "limited",
                amnezia="running" if state.get("amnezia") is True else "limited",
                failover="running" if active and state.get("amnezia") is True else "limited")


def report():
    if core.external_failover():
        return external_report()
    state = read("channels", {})
    recent = 0 <= time.time() - state.get("time", 0) < 90
    guarded = "table inet marvin_vpn" in run("nft", "list", "tables")
    return dict(kill_switch="running" if guarded else "error",
                application="running" if recent and state.get("application") else "limited",
                amnezia="running" if recent and state.get("primary") else "limited",
                adguard="running" if recent and state.get("reserve") else "awaiting_owner",
                failover="running" if recent and read("failover") and state.get("application") else "limited",
                active=state.get("active") if recent else None)


if __name__ == "__main__":
    try:
        {"configure": vpn.configure, "tick": vpn.tick, "rollback": vpn.rollback}[sys.argv[1]]()
    except Exception as exc:
        sys.exit("VPN: " + type(exc).__name__)


def uninstall():
    from install import digest
    names = [WATCH, "marvin-watch.service", "marvin-adguard.service", "marvin-vpn.service", GUARD]
    inventory = read("files", {})
    for name in names:
        path = UNITS / name
        if path.exists():
            require(inventory.get(str(path)) == digest(path), f"Изменён unit {name}")
    for name in names:
        path = UNITS / name
        if path.exists():
            ctl("disable", "--now", name)
            path.unlink()
    if Path("/run/netns", vpn.NS).exists():
        run("ip", "netns", "del", vpn.NS)
        for option in ("-i", "-o"):
            subprocess.run(["iptables", "-D", "DOCKER-USER", option, vpn.AD, "-j", "ACCEPT"], capture_output=True)
    resolver = Path("/etc/netns") / vpn.NS / "resolv.conf"
    if str(resolver) in inventory and resolver.exists():
        from common import verify_managed
        verify_managed(resolver, 0o644)
        resolver.unlink()
    for priority in range(12479, 12486):
        if vpn.ip("rule", "show", "pref", str(priority)):
            vpn.ip("rule", "del", "pref", str(priority))
    for device, original in read("rp-filter", {}).items():
        path = Path("/proc/sys/net/ipv4/conf") / device / "rp_filter"
        if path.exists() and path.read_text().strip() == "2":
            path.write_text(original)
    Path("/run/marvin-vpn-state").unlink(missing_ok=True)
    if vpn.TABLE in vpn.ip("route", "show", "table", "all"):
        vpn.ip("route", "flush", "table", vpn.TABLE)
    run("nft", "destroy", "table", "inet", "marvin_vpn")
    ctl("daemon-reload")
    (STATE / "vpn").unlink()
