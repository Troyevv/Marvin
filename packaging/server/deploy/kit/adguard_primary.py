"""AdGuard TUN primary, AmneziaWG standby. Only for existing host-managed installations."""

import concurrent.futures
import ipaddress
import json
import os
from pathlib import Path
import signal
import socket
import ssl
import subprocess as sp
import sys
import threading
import time

# The installed watchdog lives outside the replaceable tree. The update
# compatibility probe must import the candidate kit instead of current.
src = Path("/opt/marvin-server/current").resolve()
if __name__ == "__main__":
    kit = Path(__file__).resolve().parent if sys.argv[1:] == ["--check"] else src / "kit"
    sys.path.insert(0, str(kit))
import vpn
from common import atomic as atom, secret

dev = "mv-fallback"
PROFILE = Path("/root/amnezia.conf")


def conf():
    try:
        p = vpn.parse(secret(PROFILE))
        if b"fwmark=48240" not in p["uapi"].splitlines() or not {"address", "endpoint", "mtu"} <= p.keys():
            raise ValueError()
        return p
    except Exception:
        raise SystemExit("Проверьте совместимость закрытого профиля AmneziaWG") from None


DNS = ("94.140.14.140", "94.140.14.141")
status = Path("/run/marvin-failover.json")
cache = Path("/var/lib/marvin-failover/prefixes")
manual = Path("/run/marvin-vpn-control/manual")
portal = Path("/srv/marvin-portal")


# Keep the host controller compatible with the earlier kit on rollback.
def connect(p):
    for i in range(60):
        try:
            with socket.socket(socket.AF_UNIX) as s:
                s.settimeout(4)
                s.connect("/run/amneziawg/" + dev + ".sock")
                s.sendall(p["uapi"])
                if s.recv(1024).strip() != b"errno=0":
                    raise RuntimeError("invalid UAPI")
                break
        except (FileNotFoundError, ConnectionRefusedError):
            time.sleep(0.1)
    else:
        raise RuntimeError("no UAPI")
    sp.run(["ip", "addr", "add", p["address"] + "/32", "dev", dev], check=True)
    sp.run(["ip", "link", "set", dev, "mtu", str(p["mtu"]), "up"], check=True)
    Path("/proc/sys/net/ipv4/conf/" + dev + "/rp_filter").write_text("2")


def run(*a, ok=True):
    return sp.run(a, check=ok, capture_output=True, text=True, timeout=5).stdout.strip()


def ip(args, ok=True):
    return run("ip", "-4", *args.split(), ok=ok)


def route(host):
    return ip("route get " + host, False).split()


def probe(d, addr, dns):
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM if dns else socket.SOCK_STREAM) as s:
            s.settimeout(3)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, d.encode() + b"\0")
            s.connect((addr, 53 if dns else 443))
            if dns:
                tx = os.urandom(2)
                s.send(tx + bytes.fromhex("01000001000000000000036465620664656269616e036f72670000010001"))
                a = s.recv(2048)
                return len(a) >= 12 and a[:2] == tx and a[2] & 128 and not a[3] & 15 and a[6:8] != b"\0\0"
            with ssl.create_default_context().wrap_socket(s, server_hostname=addr) as t:
                t.sendall(("HEAD / HTTP/1.1\r\nHost: " + addr + "\r\nConnection: close\r\n\r\n").encode())
                return t.recv(256).startswith(b"HTTP/")
    except OSError:
        return False


def health():
    tests = {}
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        for d in ("tun0", dev):
            tests[d] = [pool.submit(probe, d, a, i < 2) for i, a in enumerate((*DNS, "1.1.1.1", "8.8.8.8"))]

    def up(d):
        r = [x.result() for x in tests[d]]
        return any(r[:2]) and any(r[2:])

    return up("tun0"), up(dev)


def choose(before, main, backup, enabled=True, pinned=False):
    old, good, bad = before
    if not enabled:
        return False, 0, 0
    good = min(3, good + 1) if main else 0
    bad = 0 if main else min(99, bad + 1)
    if pinned and backup:
        return True, good, bad
    return ((old and good < 3 and (backup or not main)) or (bad >= 2 and backup)), good, bad


def prefixes():
    rows = json.loads(ip("-j route show table all"))
    rr = [r for r in rows if str(r.get("table")) == "880"]
    if not rr or not all(r.get("dev") == "tun0" for r in rr):
        return None
    nets = [ipaddress.IPv4Network(r["dst"]) for r in rr]
    if not all(any(ipaddress.IPv4Address(a) in n for n in nets) for a in (*DNS, "1.1.1.1", "8.8.8.8")):
        return None
    if any(
        n.overlaps(ipaddress.ip_network(c))
        for n in nets
        for c in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
    ):
        return None
    return sorted(map(str, nets))


def mirror(nets):
    prev = {
        str(ipaddress.IPv4Network(r["dst"])) for r in json.loads(ip("-j route show table 48261", False) or "[]")
    }
    for n in set(nets) - prev:
        ip("route add " + n + " dev " + dev + " table 48261")
    for n in prev - set(nets):
        ip("route del " + n + " dev " + dev + " table 48261")
    if set(nets) != prev:
        print("Mirrored AdGuard IPv4 routes:", len(nets), flush=True)


RULES = {
    30750: "fwmark 48240 lookup main",
    30751: "oif mv-fallback lookup 48260",
    30752: "oif tun0 lookup 880",
    30793: "sport 1-1024 lookup main",
    30794: "sport 5900-5920 lookup main",
    30799: "lookup 48261",
    30802: "lookup 48261",
}


def rule(k, on):
    item = "pref " + str(k) + " " + RULES[k]
    if bool(ip("rule show pref " + str(k))) != on:
        ip(("rule add " if on else "rule del ") + item)


def v6(backup):
    if bool(run("ip", "-6", "rule", "show", "pref", "30799")) != backup:
        run("ip", "-6", "rule", "add" if backup else "del", "pref", "30799", "to", "2000::/3", "unreachable")


def select(backup, ready=False):
    # A missing primary table falls straight through to the warm standby.
    # An unresponsive but still present tunnel is superseded after two probes.
    if ready or backup:
        for k in (30793, 30794, 30802):
            rule(k, True)
    if backup:
        v6(True)
        rule(30799, True)
    else:
        rule(30799, False)
        v6(False)
        if not ready:
            for k in (30802, 30794, 30793):
                rule(k, False)


def cleanup():
    for k in reversed(RULES):
        ip("rule del pref " + str(k) + " " + RULES[k], False)
    run("ip", "-6", "rule", "del", "pref", "30799", "to", "2000::/3", "unreachable", ok=False)
    status.unlink(missing_ok=True)


def dns_keep():
    # Keep the existing AdGuard supervisor's DNS and DHCP backup format.
    target = Path("/etc/resolv.conf")
    if target.is_symlink() or not target.is_file():
        return
    old = target.read_text()
    if not old or len(old) > 16384 or old.startswith("# adguard-berlin\n"):
        return
    atom(Path("/var/lib/adguard-berlin/dhcp"), old)
    keep = "".join(x for x in old.splitlines(True) if x.split()[:1] != ["nameserver"])
    atom(target, "# adguard-berlin\n" + "".join("nameserver " + a + "\n" for a in DNS) + keep, 0o644)


def enabled():
    return run("systemctl", "show", "-p", "ActiveState", "--value", "adguard-berlin") in (
        "active",
        "activating",
        "failed",
        "reloading",
        "deactivating",
    )


def publish(state, main, backup, on, pinned=False):
    label = "off" if not on else ("amnezia" if state[0] else "adguard")
    if on and (dev if state[0] else "tun0") not in route(DNS[0]):
        label = "unknown"
    data = dict(
        active=label, manual=pinned, adguard=main, amnezia=backup, good=state[1], bad=state[2], ts=int(time.time())
    )
    atom(status, json.dumps(data) + "\n", 0o644)
    # Optional read-only status for the existing home portal's /app bind mount.
    # Never expose credentials, routes, or a control channel to the HTTP server.
    try:
        if (
            portal.is_dir()
            and portal.resolve() == portal
            and not portal.stat().st_uid
            and not portal.stat().st_mode & 0o022
        ):
            public = {k: data[k] for k in ("active", "manual", "adguard", "amnezia", "ts")}
            atom(portal / "vpn-status.json", json.dumps(public), 0o644)
    except OSError:
        pass


def watch(child, stop):
    state = False, 0, 0
    nets = json.loads(cache.read_text()) if cache.exists() else None
    if nets:
        mirror(nets)
    last = None
    next_probe = 0
    broken = 0
    pinned = False
    while not stop.is_set():
        if child.poll() is not None:
            raise RuntimeError("AWG exited")
        on = enabled()
        if not on:
            select(False)
            if state[0]:
                run("/usr/bin/python3", "-IB", "/var/lib/adguard-berlin/monitor.py", "restore", ok=False)
            state = False, 0, 0
            publish(state, False, False, False)
            next_probe = 0
            stop.wait(2)
            continue
        if state[0]:
            dns_keep()
        if time.monotonic() < next_probe and pinned == manual.exists():
            stop.wait(1)
            continue
        pinned = manual.exists()
        next_probe = time.monotonic() + 10
        main, backup = health()
        now = prefixes()
        main = bool(main and now and "lookup 880" in ip("rule show pref 30801"))
        if now and now != nets:
            mirror(now)
            atom(cache, json.dumps(now))
            nets = now
        if not nets:
            backup = False
        state = choose(state, main, backup, pinned=pinned)
        # A lost interface has already fallen through to the standby rule.
        on = enabled()
        if not on:
            select(False)
            publish((False, 0, 0), False, False, False)
            continue
        if not now and backup:
            state = True, 0, state[2]
        select(state[0], backup)
        if state[0]:
            dns_keep()
        publish(state, main, backup, True, pinned)
        summary = (state[0], main, backup)
        if summary != last:
            print("Preferred", "Amnezia" if state[0] else "AdGuard", "health", main, backup, flush=True)
            last = summary
        broken = 0 if backup else broken + 1
        if broken >= 18 and main:
            raise RuntimeError("Restarting stale standby")


def start():
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *a: stop.set())
    p = conf()
    addr = ipaddress.ip_address(p["address"])
    if (
        addr.is_multicast
        or addr.is_reserved
        or addr.is_loopback
        or addr.is_unspecified
        or addr.is_link_local
        or addr == ipaddress.ip_address(p["endpoint"])
        or "local" in route(str(addr))
    ):
        raise ValueError("Address conflict")
    child = None
    try:
        rule(30750, True)
        child = sp.Popen([str(src / "amneziawg-go"), "-f", dev], stdout=sp.DEVNULL, stderr=sp.DEVNULL)
        connect(p)
        ip("route add default dev " + dev + " table 48260")
        rule(30751, True)
        rule(30752, True)
        watch(child, stop)
    finally:
        cleanup()
        if child is not None:
            child.terminate()
            child.wait(timeout=5)


if __name__ == "__main__":
    if sys.argv[1:] == ["--check"]:
        conf()
    elif sys.argv[1:] == ["cleanup"]:
        cleanup()
    elif sys.argv[1:] == []:
        start()
    else:
        sys.exit(2)
