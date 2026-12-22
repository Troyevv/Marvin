"""Small, on-demand observations from the service UID's Linux namespace."""

from datetime import UTC, datetime
from hashlib import sha256
from math import isfinite
import os
from pathlib import Path
import socket
import stat
import time
from typing import Annotated, Literal

import psutil
from pydantic import Field

from marvin.core.config import Model
from marvin.core.models import now
from marvin.mcp.groups import Observed


class Empty(Model):
    pass


Cursor = Annotated[str, Field(pattern="^[0-9a-f]{64}$")]


class Page(Model):
    limit: int = Field(default=25, ge=1, le=100)
    cursor: Cursor | None = Field(default=None, description="Opaque next page token, unchanged filters.")


class Rows[T](Observed):
    items: list[T] = Field(max_length=100)
    cursor: Cursor | None


def page(rows, query, source, key, limitations=()):
    # Seek the next identity in a fresh observation. Never trust a client offset.
    def token(row):
        return sha256(f"{source}:{key(row)}".encode()).hexdigest()

    start = 0
    if query.cursor:
        start = next((i for i, row in enumerate(rows) if token(row) == query.cursor), None)
        if start is None:
            raise ValueError("stale_target")
    end = start
    size = 0
    for row in rows[start:start + query.limit]:
        size += len(row.model_dump_json().encode()) + 1
        if size > 30000:
            break
        end += 1
    return dict(items=rows[start:end], cursor=token(rows[end]) if end < len(rows) else None,
                observed_at=now(), source=source, limitations=list(limitations))


class Memory(Model):
    total_bytes: int
    available_bytes: int


class Disk(Model):
    total_bytes: int
    free_bytes: int


class Load(Model):
    minutes_1: float
    minutes_5: float
    minutes_15: float


class Summary(Observed):
    cpu_percent: float | None
    sample_seconds: float
    ram: Memory | None
    root_disk: Disk | None
    load: Load | None
    uptime_seconds: float | None
    cpu_temperature_c: float | None


def temperature():
    values = [sensor.current for chip, sensors in psutil.sensors_temperatures().items()
              if chip.lower() in {"coretemp", "k10temp", "zenpower", "cpu_thermal", "cpu-thermal", "x86_pkg_temp"}
              for sensor in sensors if sensor.current is not None and isfinite(sensor.current)]
    return max(values, default=None)


def summary():
    missing = []

    def measure(name, read):
        try:
            value = read()
            if value is not None:
                return value
        except (OSError, psutil.Error, ValueError, NotImplementedError):
            pass
        missing.append(name + "_unavailable")
        return None

    def memory():
        info = psutil.virtual_memory()
        return Memory(total_bytes=info.total, available_bytes=info.available)

    def disk():
        info = psutil.disk_usage("/")
        return Disk(total_bytes=info.total, free_bytes=info.free)

    def load():
        short, medium, long = os.getloadavg()
        return Load(minutes_1=short, minutes_5=medium, minutes_15=long)

    interval = 0.1
    readings = dict(cpu_percent=measure("cpu", lambda: psutil.cpu_percent(interval=interval)),
                    ram=measure("ram", memory), root_disk=measure("root_disk", disk),
                    load=measure("load", load), uptime_seconds=measure(
                        "uptime", lambda: time.clock_gettime(time.CLOCK_BOOTTIME)),
                    cpu_temperature_c=measure("cpu_temperature", temperature))
    if not any(value is not None for value in readings.values()):
        raise ValueError("source_unavailable")
    return Summary(source="psutil/procfs+statvfs+boottime+hwmon", observed_at=now(),
                   sample_seconds=interval, limitations=missing, **readings)


class ProcessQuery(Page):
    sort: Literal["pid", "cpu", "ram"] = "pid"


class Process(Model):
    pid: int
    name: str
    started_at: str
    cpu_seconds: float
    rss_bytes: int
    status: str


def processes(query):
    rows = []
    skipped = False
    for pid in psutil.pids():
        try:
            proc = psutil.Process(pid)
            with proc.oneshot():
                # psutil.name() may consult cmdline when comm is truncated.
                name = Path(f"/proc/{pid}/comm").read_bytes()[:64].rstrip(b"\n").decode(errors="replace")
                cpu = proc.cpu_times()
                row = Process(pid=pid, name=name, status=proc.status(),
                              started_at=datetime.fromtimestamp(proc.create_time(), UTC).isoformat(),
                              cpu_seconds=cpu.user + cpu.system, rss_bytes=proc.memory_info().rss)
            if proc.is_running():
                rows.append(row)
        except (psutil.NoSuchProcess, FileNotFoundError):
            continue
        except (psutil.Error, OSError):
            skipped = True
    if not rows and skipped:
        raise ValueError("source_unavailable")
    rows.sort(key=lambda p: (-p.cpu_seconds if query.sort == "cpu" else
                             -p.rss_bytes if query.sort == "ram" else 0, p.pid))
    return Rows[Process](**page(rows, query, "psutil/procfs",
                                lambda p: (query.sort, p.pid, p.started_at),
                                ["process_access_limited"] if skipped else []))


class Interface(Model):
    name: str
    up: bool | None
    addresses: list[str] = Field(max_length=16)


class Network(Observed):
    interfaces: list[Interface] | None = Field(max_length=100)
    default_ipv4: bool | None
    default_ipv6: bool | None
    vpn_egress: Literal["amnezia", "adguard", "blocked"] | None = Field(
        default=None, description="Last managed IPv4 exit observed within 90 seconds, null if absent or stale.")


def vpn_egress(missing):
    try:
        fd = os.open("/run/marvin-vpn-state", os.O_NOFOLLOW | os.O_NONBLOCK | os.O_RDONLY)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(fd)
            if (info.st_uid or info.st_mode != stat.S_IFREG | 0o644 or info.st_nlink != 1
                    or not 0 <= time.time() - info.st_mtime < 90):
                raise ValueError()
            return {b"mv-awg\n": "amnezia", b"mv-reserve\n": "adguard",
                    b"blocked\n": "blocked"}[stream.read(32)]
    except FileNotFoundError:
        return None
    except (OSError, KeyError, ValueError):
        missing.append("vpn_state_unavailable")
        return None


def default_route(version):
    path = "/proc/net/route" if version == 4 else "/proc/net/ipv6_route"
    with open(path, encoding="ascii", errors="replace") as stream:
        if version == 4:
            next(stream, None)
        for line in stream:
            fields = line.split()
            if version == 4:
                dest, mask, flags = fields[1], fields[7], fields[3]
            else:
                dest, mask, flags = fields[0], fields[1], fields[8]
            if not int(dest + mask, 16) and int(flags, 16) & 0x201 == 1:
                return True
    return False


def network():
    missing = []
    try:
        stats = psutil.net_if_stats()
    except OSError:
        stats = {}
    try:
        rows = []
        size = 0
        for name, entries in sorted(psutil.net_if_addrs().items()):
            addresses = [a.address for a in entries if a.family in (socket.AF_INET, socket.AF_INET6)]
            if len(rows) == 100:
                missing.append("interfaces_truncated")
                break
            if len(addresses) > 16:
                missing.append("addresses_truncated")
            if name not in stats:
                missing.append("link_state_unavailable")
            row = Interface(name=name, up=stats[name].isup if name in stats else None, addresses=addresses[:16])
            size += len(row.model_dump_json().encode()) + 1
            if size > 30000:
                missing.append("interfaces_truncated")
                break
            rows.append(row)
    except OSError:
        missing.append("interfaces_unavailable")
        rows = None
    routes = {}
    for version in (4, 6):
        try:
            routes[version] = default_route(version)
        except (OSError, ValueError, IndexError):
            routes[version] = None
            missing.append(f"ipv{version}_routes_unavailable")
    if rows is None and all(value is None for value in routes.values()):
        raise ValueError("source_unavailable")
    egress = vpn_egress(missing)
    return Network(source="psutil+procfs/net" + ("+marvin-watch" if egress else ""), vpn_egress=egress, observed_at=now(), limitations=sorted(set(missing)),
                   interfaces=rows, default_ipv4=routes[4], default_ipv6=routes[6])


class Port(Model):
    protocol: Literal["tcp", "udp"]
    address: str
    port: int
    pid: int | None = Field(description="Owning process if visible to the service UID.")


def ports(query):
    rows = []
    for item in psutil.net_connections(kind="inet"):
        if not item.laddr or item.raddr:
            continue
        if item.type == socket.SOCK_STREAM and item.status == psutil.CONN_LISTEN:
            protocol = "tcp"
        elif item.type == socket.SOCK_DGRAM:
            protocol = "udp"
        else:
            continue
        rows.append(Port(protocol=protocol, address=item.laddr.ip, port=item.laddr.port, pid=item.pid))
    # SO_REUSEPORT may yield several indistinguishable sockets for the same
    # endpoint and PID. Expose that endpoint once so a cursor always advances.
    rows = list({(p.protocol, p.address, p.port, p.pid): p for p in rows}.values())
    rows.sort(key=lambda p: (p.protocol, p.address, p.port, p.pid or -1))
    result = page(rows, query, "psutil/net_connections", lambda p: p.model_dump_json())
    if any(p.pid is None for p in result["items"]):
        result["limitations"].append("socket_owner_unavailable")
    return Rows[Port](**result)
