"""Use the published Linux client, with its own routes and resolver."""
import hashlib
import io
import os
import subprocess
import tarfile
from pathlib import Path

from common import STATE, atomic, approved, managed, read, require, run, save
from install import ctl, digest, UNITS
from releases import fetch
from vpn import AD, NS, ip

URL = "https://github.com/AdguardTeam/AdGuardVPNCLI/releases/download/v1.9.3/adguardvpn-cli-1.9.3-linux-x86_64.tar.gz"
ARCHIVE = "4ef1033eba2dfbfdafd80e6835048aac867a475ad01d11094dd6aefc032d1320"
BINARY = "f18400b7620116e060cbba77cadb9860f8307ac802dcdd2b7419bc1026ac9785"
CLIENT = STATE / "adguardvpn-cli"
HOME = STATE / "adguard"
UNIT = "marvin-adguard.service"


def authorize():
    if not CLIENT.exists():
        data = fetch(URL, 32_000_000)
        require(hashlib.sha256(data).hexdigest() == ARCHIVE, "Изменился архив AdGuard")
        with tarfile.open(fileobj=io.BytesIO(data)) as archive:
            binary = archive.extractfile("adguardvpn-cli-1.9.3-linux-x86_64/adguardvpn-cli").read()
        require(hashlib.sha256(binary).hexdigest() == BINARY, "Неверный AdGuard CLI")
        atomic(CLIENT, binary, 0o700)
    require(digest(CLIENT) == BINARY, "Изменён AdGuard CLI")
    HOME.mkdir(mode=0o700, exist_ok=True)
    env = dict(os.environ, HOME=str(HOME))
    print("Войдите в AdGuard через штатный браузерный вход. Дождитесь подтверждения тарифа.")
    subprocess.run([CLIENT, "login"], check=True, env=env)
    subprocess.run([CLIENT, "license"], check=True, env=env)
    require(approved("Вход и тариф подтверждены, разрешить автоматический выбор быстрого сервера AdGuard?"), "Тариф не подтверждён")
    for option, value in (("set-mode", "TUN"), ("set-tun-device-name", "mv-ad-tun")):
        subprocess.run([CLIENT, "config", option, value], check=True, env=env, capture_output=True)
    managed(UNITS / UNIT, f"""[Unit]
After=marvin-guard.service
Requires=marvin-guard.service
[Service]
Type=exec
Environment=HOME={HOME}
UMask=0077
ExecStart=/usr/sbin/ip netns exec {NS} {CLIENT} connect --fastest --no-fork --ipv4only --boot
StandardOutput=null
StandardError=null
Restart=on-failure
RestartSec=10
""", 0o644)
    ctl("daemon-reload")


def prepare():
    # The VPN client owns routing only inside this namespace. No packet entering
    # it from the host may fall back to its physical uplink when the TUN dies.
    run("ip", "netns", "add", NS)
    ip("link", "add", AD, "type", "veth", "peer", "name", "uplink", "netns", NS)
    ip("addr", "add", "169.254.248.1/30", "dev", AD)
    ip("link", "set", AD, "up")
    run("sysctl", "-qw", f"net.ipv4.conf.{AD}.rp_filter=2")
    for command in ("link set lo up", "addr add 169.254.248.2/30 dev uplink", "link set uplink up",
                    "route add default via 169.254.248.1"):
        run("ip", "-n", NS, *command.split())
    directory = Path("/etc/netns") / NS
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    managed(directory / "resolv.conf", "nameserver 1.1.1.1\n", 0o644)
    ns = ["ip", "netns", "exec", NS]
    run(*ns, "nft", "-f", "-", data=b"""table inet mv {
 chain forward {
  type filter hook forward priority -10; policy drop;
  iifname "uplink" oifname "mv-ad-tun" accept
  iifname "mv-ad-tun" oifname "uplink" ct state established,related accept
 }
 chain nat {
  type nat hook postrouting priority srcnat; policy accept;
  oifname "mv-ad-tun" masquerade
 }
}
""")
    run(*ns, "sysctl", "-qw", "net.ipv4.ip_forward=1")
    run("sysctl", "-qw", f"net.ipv4.conf.{AD}.forwarding=1")
    # Docker's default FORWARD policy is DROP. Scope any exception to our veth.
    if Path("/usr/sbin/iptables").exists() and "DOCKER-USER" in run("iptables", "-S"):
        for direction in ("-i", "-o"):
            rule = ["DOCKER-USER", direction, AD, "-j", "ACCEPT"]
            if subprocess.run(["iptables", "-C", *rule], capture_output=True).returncode:
                run("iptables", "-I", *rule)


def ensure_reserve():
    try:
        if not Path("/run/netns", NS).exists():
            prepare()
        require(digest(CLIENT) == BINARY, "Изменён AdGuard CLI")
        run("systemctl", "start", UNIT)
        return bool(run("ip", "-n", NS, "link", "show", "mv-ad-tun"))
    except (OSError, ValueError, subprocess.SubprocessError):
        return False
