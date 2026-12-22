"""AmneziaWG UAPI, independent probes and host egress policy."""
import base64
import configparser
import ipaddress
import json
import re
import socket
import subprocess
import time
from pathlib import Path

from common import require, run, read, save, secret, atomic
from install import CONFIG

AWG = "mv-awg"
AD = "mv-reserve"
NS = "mv-adguard"
MARK = 48240
TABLE = "48240"
LAN = (ipaddress.ip_network("10.0.0.0/8"), ipaddress.ip_network("172.16.0.0/12"),
       ipaddress.ip_network("192.168.0.0/16"))


# amneziawg-tools stores these six [Interface] ranges as pairs of uint16.
# amneziawg-go uses snake_case names in the device part of the UAPI.
RANGES = {
    "rekeyaftertime": "rekey_after_time",
    "rekeytimeout": "rekey_timeout",
    "rejectaftertime": "reject_after_time",
    "keepalivetimeout": "keepalive_timeout",
    "maxhandshakeattempts": "max_handshake_attempts",
    "contentpaddingaddition": "content_padding_addition",
}
SCALARS = {"jc", "jmin", "jmax", "s1", "s2", "s3", "s4"}
HEADERS = ("h1", "h2", "h3", "h4")
PACKETS = {"i1", "i2", "i3", "i4", "i5"}


def interval(field, value, bits=16):
    message = "Неверное число или диапазон AmneziaWG для " + field
    require(re.fullmatch(r"[0-9]{1,10}(?:-[0-9]{1,10})?", value), message)
    bounds = value.split("-")
    low, high = int(bounds[0]), int(bounds[-1])
    require(0 <= low <= high < 1 << bits, message)
    return low, high


def key(raw, field):
    message = "Неверный ключ AmneziaWG для " + field
    require(re.fullmatch(r"[A-Za-z0-9+/]{43}=", raw), message)
    data = base64.b64decode(raw, validate=True)
    require(any(data) and base64.b64encode(data).decode() == raw, message)
    return data.hex()


def parse(text):
    cfg = configparser.ConfigParser(interpolation=None, delimiters=("=",), strict=True)
    try:
        cfg.read_string(text)
    except configparser.Error:
        raise ValueError("Нужен экспорт AmneziaWG .conf") from None
    require(cfg.sections() == ["Interface", "Peer"] and not cfg.defaults(), "Нужен один peer AmneziaWG")
    local, peer = cfg["Interface"], cfg["Peer"]
    options = SCALARS | set(HEADERS) | PACKETS | set(RANGES) | {"headerprotectionkey"}
    require(set(local) <= options | {"address", "dns", "privatekey", "mtu"}
            and set(peer) <= {"publickey", "presharedkey", "allowedips", "endpoint", "persistentkeepalive"},
            "Запрещены hooks и неизвестные параметры AmneziaWG")
    require("0.0.0.0/0" in peer["allowedips"].replace(" ", "").split(","), "Нужен полный туннель IPv4")
    host, port = peer["endpoint"].rsplit(":", 1)
    addr = ipaddress.IPv4Address(host)
    require(addr.is_global and 1 <= int(port) <= 65535, "Нужен публичный IPv4 endpoint AmneziaWG")
    interface = ipaddress.IPv4Interface(local["address"].split(",")[0])
    mtu = int(local.get("mtu", "1280"))
    require(1200 <= mtu <= 1500, "Неверный MTU")

    lines = ["set=1", "private_key=" + key(local["privatekey"], "PrivateKey"),
             f"fwmark={MARK}", "replace_peers=true"]
    for field in sorted(options.intersection(local)):
        value = local[field]
        if field in PACKETS:
            require(re.fullmatch(r"[ -~]{1,2048}", value), "Неверный пакет AmneziaWG " + field)
        elif field == "headerprotectionkey":
            lines.append("header_protection_key=" + key(value, "HeaderProtectionKey"))
            continue
        elif field in SCALARS:
            require("-" not in value, "Ожидается одно число AmneziaWG для " + field)
            interval(field, value)
        elif field in RANGES:
            interval(field, value)
        lines.append(RANGES.get(field, field) + "=" + value)

    require(int(local.get("jmin", 0)) <= int(local.get("jmax", 0)), "Jmin больше Jmax")
    if "headerprotectionkey" in local:
        require(all(int(local.get(f"s{i}", 0)) >= 12 for i in range(1, 5)),
                "С HeaderProtectionKey каждое из S1–S4 должно быть не меньше 12")
    # Defaults on a new userspace interface are the four message types 1–4.
    headers = sorted(interval(name, local.get(name, str(i)), 32) for i, name in enumerate(HEADERS, 1))
    require(all(a[1] < b[0] for a, b in zip(headers, headers[1:])), "Диапазоны H1–H4 пересекаются")
    keepalive = peer.get("persistentkeepalive", "25")
    interval("PersistentKeepalive", keepalive)
    lines += ["public_key=" + key(peer["publickey"], "PublicKey"), "endpoint=" + str(addr) + ":" + str(int(port)),
              "allowed_ip=0.0.0.0/0", "persistent_keepalive_interval=" + keepalive]
    if "presharedkey" in peer:
        lines.append("preshared_key=" + key(peer["presharedkey"], "PresharedKey"))
    return dict(address=str(interface.ip), endpoint=str(addr), port=int(port), mtu=mtu,
                uapi=("\n".join(lines) + "\n\n").encode())


def lan_network(value):
    lan = ipaddress.ip_network(value)
    require(lan.version == 4 and any(lan.subnet_of(n) for n in LAN) and lan.prefixlen >= 16,
            "Нужна частная LAN IPv4 /16 или уже")
    return str(lan)


def rules(cfg):
    lan = lan_network(cfg["lan"])
    endpoint = ipaddress.IPv4Address(cfg["endpoint"])
    port = int(cfg["port"])
    # Atomic delete/recreate of our table only. No established WAN output bypass.
    return f"""destroy table inet marvin_vpn
table inet marvin_vpn {{
 chain dns {{
  type nat hook output priority dstnat; policy accept;
  ip daddr != 127.0.0.0/8 meta l4proto {{ tcp, udp }} th dport 53 dnat ip to 1.1.1.1
 }}
 chain output {{
  type filter hook output priority -10; policy drop;
  oifname "lo" accept
  oifname {{ "{AWG}", "{AD}" }} accept
  meta mark {MARK} ip daddr {endpoint} udp dport {port} accept
  udp sport 68 udp dport 67 accept
  meta l4proto {{ tcp, udp }} th dport {{ 53, 853 }} drop
  ip daddr {lan} accept
  oifname "mv-n8n" accept
 }}
 chain forward {{
  type filter hook forward priority -10; policy drop;
  iifname "{AD}" ip saddr 169.254.248.2 meta l4proto {{ tcp, udp }} th dport {{ 53, 80, 443 }} accept
  oifname "{AD}" ip daddr 169.254.248.2 ct state established,related accept
  iifname "mv-n8n" oifname {{ "{AWG}", "{AD}" }} accept
  oifname "mv-n8n" ct state established,related accept
 }}
 chain nat {{
  type nat hook postrouting priority srcnat; policy accept;
  ip saddr 169.254.248.2 masquerade
  oifname {{ "{AWG}", "{AD}" }} meta nfproto ipv4 masquerade
 }}
}}
"""


def ip(*args):
    return run("ip", "-4", *args)


def configure():
    profile = parse(secret(CONFIG / "amnezia.conf"))
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(4)
        for _ in range(50):
            try:
                sock.connect(f"/run/amneziawg/{AWG}.sock")
                break
            except (FileNotFoundError, ConnectionRefusedError):
                time.sleep(.1)
        sock.sendall(profile["uapi"])
        require(sock.recv(1024).strip() == b"errno=0", "Клиент отклонил профиль")
    ip("addr", "replace", profile["address"] + "/32", "dev", AWG)
    ip("link", "set", AWG, "mtu", str(profile["mtu"]), "up")
    run("sysctl", "-qw", f"net.ipv4.conf.{AWG}.rp_filter=2")


def uplink():
    # Strict reverse-path filtering would drop the outer packet when the
    # preferred route points into a tunnel. Never relax forwarding globally.
    routes = json.loads(ip("-j", "route", "show", "table", "main", "default"))
    for route in routes:
        device = route.get("dev", "")
        if not re.fullmatch(r"[a-zA-Z0-9_.-]{1,15}", device) or device in (AWG, AD, ".", ".."):
            continue
        path = Path("/proc/sys/net/ipv4/conf") / device / "rp_filter"
        if path.read_text().strip() == "1":
            saved = read("rp-filter", {})
            save("rp-filter", {**saved, device: "1"})
            path.write_text("2")


def policy():
    uplink()
    # Keep connected networks and the physical route to VPN providers.
    for priority, rule in [
        ("12480", ["fwmark", str(MARK), "lookup", "main"]),
        ("12481", ["iif", AD, "from", "169.254.248.2", "lookup", "main"]),
        ("12482", ["lookup", "main", "suppress_prefixlength", "0"]),
        ("12483", ["oif", AWG, "lookup", "48241"]),
        ("12484", ["oif", AD, "lookup", "48242"]),
        ("12485", ["lookup", TABLE]),
    ]:
        if not ip("rule", "show", "pref", priority):
            ip("rule", "add", "pref", priority, *rule)


def probe(device):
    try:
        args = ["default", "dev", device, "table", "48241" if device == AWG else "48242"]
        if device == AD:
            args += ["via", "169.254.248.2"]
        ip("route", "replace", *args)
        # Bind the DNS query and the TLS socket to the channel being tested.
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, device.encode() + b"\0")
            sock.settimeout(3)
            sock.connect(("1.1.1.1", 53))
            query = bytes.fromhex("724801000001000000000000") + b"\x03deb\x06debian\x03org\x00\x00\x01\x00\x01"
            sock.send(query)
            response = sock.recv(2048)
            require(response[:2] == query[:2] and response[3] & 15 == 0 and response[6:8] != b"\0\0",
                    "Нет ответа DNS")
        run("curl", "--interface", "if!" + device, "--max-time", "6", "--fail", "--silent",
            "--resolve", "one.one.one.one:443:1.1.1.1", "https://one.one.one.one/cdn-cgi/trace")
        return True
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def transition(previous, primary, reserve):
    up = min(3, previous.get("up", 0) + 1) if primary else 0
    down = 0 if primary else min(2, previous.get("down", 0) + 1)
    active = previous.get("active")
    if primary and (active != AD or not reserve or up >= 3):
        active = AWG
    elif reserve and (active == AD or down >= 2):
        active = AD
    elif not primary:
        active = None
    return dict(active=active, up=up, down=down, primary=primary, reserve=reserve)


def tick():
    cfg = read("vpn")
    if "table inet marvin_vpn" not in run("nft", "list", "tables"):
        run("nft", "-f", "-", data=rules(cfg).encode())
    policy()
    before = read("channels", {})
    primary = probe(AWG)
    reserve = False
    if cfg["authorized"]:
        from reserve import ensure_reserve
        reserve = ensure_reserve() and probe(AD)
    result = transition(before, primary, reserve)
    active = result["active"]
    if active:
        route = ["default", "dev", active, "table", TABLE]
        if active == AD:
            route += ["via", "169.254.248.2"]
        ip("route", "replace", *route)
    else:
        ip("route", "replace", "unreachable", "default", "table", TABLE)
    result["application"] = application(active)
    if active != before.get("active"):
        print("Marvin VPN", before.get("active"), "->", active or "blocked", flush=True)
    result["time"] = time.time()
    save("channels", result)
    atomic(Path("/run/marvin-vpn-state"), (active or "blocked") + "\n", 0o644)
    return result


def rollback():
    # Preserve fail-closed egress. Restore the agreed LAN via the physical table.
    if not read("ssh-confirmed"):
        ip("route", "replace", "unreachable", "default", "table", TABLE)
        if not ip("rule", "show", "pref", "12479"):
            ip("rule", "add", "pref", "12479", "to", read("vpn")["lan"], "lookup", "main")
        run("nft", "-f", "-", data=rules(read("vpn")).encode())
        save("channels", dict(active=None, reason="ssh_unconfirmed"))


def application(active):
    if not active:
        return False
    try:
        require("dev " + active + " " in ip("route", "get", "1.1.1.1") + " ", "Не тот маршрут")
        run("getent", "ahostsv4", "deb.debian.org", timeout=5)
        run("curl", "-4", "--max-time", "7", "--fail", "--silent", "--head", "https://deb.debian.org/")
        return True
    except (ValueError, OSError, subprocess.SubprocessError):
        return False


def exercise():
    """Exercise the actual watchdog and both routes, with the guard still loaded."""
    save("failover", False)
    first = tick()
    require(first["primary"] and first["reserve"], "Перед проверкой нужны два работающих канала")
    try:
        ip("link", "set", AWG, "down")
        tick()
        standby = tick()
        require(standby["active"] == AD and standby["application"], "Не подтверждён выход через резерв")
    finally:
        ip("link", "set", AWG, "up")
    for _ in range(5):
        time.sleep(2)
        result = tick()
        if result["active"] == AWG and result["up"] >= 3 and result["reserve"] and result["application"]:
            save("failover", True)
            return
    raise ValueError("Не подтверждён устойчивый возврат на основной канал")
