"""Fixed local sources. No request supplies a path, executable, URL or option."""

from datetime import UTC, datetime
from hashlib import sha256
from http.client import HTTPConnection, HTTPException
import json
import os
import re
from selectors import DefaultSelector, EVENT_READ
import stat
import subprocess
import time
from typing import Literal

from cryptography.fernet import Fernet, InvalidToken
from pydantic import Field

from marvin.core.config import Model
from marvin.core.models import now
from marvin.mcp.groups import Observed
from .system import Rows, page


UNITS = {"marvin_server": "marvin-server.service", "marvin_tunnel": "marvin-tunnel.service"}
JOURNAL = "/usr/bin/journalctl"
SSH_CONFIG = "/etc/ssh/ssh_config"


def run(*argv, maximum=32768):
    """Bound both pipes while the child is running. Never return stderr."""
    output = bytearray()
    deadline = time.monotonic() + 3
    with subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          env={"LC_ALL": "C", "SYSTEMD_COLORS": "0"}, cwd="/") as child, DefaultSelector() as pipes:
        try:
            for stream in (child.stdout, child.stderr):
                pipes.register(stream, EVENT_READ)
            while pipes.get_map():
                events = pipes.select(deadline - time.monotonic())
                if not events or time.monotonic() >= deadline:
                    raise ValueError("source_unavailable")
                for key, _ in events:
                    chunk = os.read(key.fd, 4096)
                    if not chunk:
                        pipes.unregister(key.fd)
                    elif key.fileobj is child.stderr or len(output) + len(chunk) > maximum:
                        raise ValueError("source_unavailable")
                    else:
                        output.extend(chunk)
            if child.wait(timeout=deadline - time.monotonic()):
                raise ValueError("source_unavailable")
        except subprocess.TimeoutExpired:
            raise ValueError("source_unavailable") from None
        finally:
            if child.poll() is None:
                child.kill()
    return output.decode()


class Service(Model):
    alias: str
    load: str
    active: str
    sub: str


def services(query):
    return service_states(query, UNITS)


def service_states(query, units):
    rows, missing = [], []
    for alias, unit in units.items():
        try:
            raw = run("/usr/bin/systemctl", "--no-pager", "show",
                      "--property=LoadState,ActiveState,SubState", unit)
            fields = dict(line.split("=", 1) for line in raw.splitlines())
            states = [fields[key] for key in ("LoadState", "ActiveState", "SubState")]
            if not all(re.fullmatch("[a-z0-9-]{1,48}", value) for value in states):
                raise ValueError()
            rows.append(Service(alias=alias, load=states[0], active=states[1], sub=states[2]))
        except (OSError, KeyError, ValueError):
            missing.append(alias + "_unavailable")
    if not rows:
        raise ValueError("source_unavailable")
    return Rows[Service](**page(rows, query, "systemctl/show", lambda row: row.alias, missing))


class DiagnosticQuery(Model):
    command_id: Literal["journal_disk_usage", "uptime_summary"]


class Diagnostic(Observed):
    command_id: Literal["journal_disk_usage", "uptime_summary"]
    text: str = Field(max_length=512)


def diagnostic(query):
    if query.command_id == "journal_disk_usage":
        text = run(JOURNAL, "--system", "--disk-usage", "--no-pager", maximum=512)
    else:
        text = run("/usr/bin/uptime", "--pretty", maximum=512)
    if not text.strip():
        raise ValueError("source_unavailable")
    return Diagnostic(source="journalctl" if query.command_id == "journal_disk_usage" else "uptime",
                      observed_at=now(), command_id=query.command_id, text=text.strip())


class LogQuery(Model):
    source: Literal["marvin_server", "marvin_tunnel", "n8n"]
    since: str | None = Field(default=None, max_length=40,
                              description="ISO 8601 with offset within 24 hours. Omit on continuation.")
    limit: int = Field(default=25, ge=1, le=100)
    cursor: str | None = Field(default=None, min_length=1, max_length=1024)


class Entry(Model):
    timestamp: str
    priority: int = Field(ge=0, le=7, description="syslog severity, 0 emergency to 7 debug")
    message: str


class Journal(Observed):
    items: list[Entry] = Field(max_length=100)
    cursor: str | None


# Keep the native journal cursor (including machine/boot IDs) private, without a cursor store.
_tokens = Fernet(Fernet.generate_key())


def log_position(query, end):
    if query.cursor:
        if query.since is not None:
            raise ValueError("invalid_argument")
        try:
            source, start, cursor = json.loads(_tokens.decrypt(query.cursor.encode(), ttl=86400))
        except InvalidToken:
            raise ValueError("stale_target") from None
        if source != query.source:
            raise ValueError("stale_target")
        return max(start, end - 86400), cursor
    if query.since is None:
        return end - 86400, None
    try:
        start = datetime.fromisoformat(query.since)
        if start.tzinfo is None or not end - 86400 <= start.timestamp() <= end:
            raise ValueError()
        return start.timestamp(), None
    except (ValueError, OverflowError):
        raise ValueError("invalid_argument") from None


def message(text):
    # Units can log arbitrary request data. Project known events, never pass
    # free-form tails, multiline payloads, headers, URLs or binary fields.
    if isinstance(text, str):
        for event in ("Starting", "Started", "Stopping", "Stopped", "Failed", "Listening on",
                      "Deactivated successfully", "Scheduled restart job", "Main process exited",
                      "Application startup complete", "Application shutdown complete"):
            if re.match(r"^(?:marvin-(?:server|tunnel)\.service: |INFO:\s+)?" + event + r"\b", text):
                return event
    return "[redacted]"


def logs(query):
    end = time.time()
    start, cursor = log_position(query, end)
    from ..root_worker import ROOT_SOCKET
    from . import protected

    if query.source == "n8n" or os.path.exists(ROOT_SOCKET):
        result = protected.logs(query, start, cursor)
    else:
        result = journal(query, start, end, cursor, ("--unit=" + UNITS[query.source],))
    # Root workers are one-shot. Seal the native position in the long-lived Core.
    if result.cursor:
        result.cursor = _tokens.encrypt(json.dumps([query.source, start, result.cursor]).encode()).decode()
    return result


def journal(query, start, end, cursor, target):
    # JSON output alone can silently look empty when there are no readable journals.
    run(JOURNAL, "--system", "--disk-usage", "--no-pager", maximum=512)
    position = (["--cursor=" + cursor] if cursor else
                [f"--since=@{start:.6f}", f"--until=@{end:.6f}"])
    output = run(JOURNAL, "--system", "--no-pager", "--reverse", "--output=json",
                 "--output-fields=MESSAGE,PRIORITY", *position, f"--lines={query.limit + 1}",
                 *target, maximum=512 * 1024)
    items = []
    token = None
    for line in output.split("\n"):
        if not line:
            continue
        record = json.loads(line)
        stamp = int(record["__REALTIME_TIMESTAMP"]) / 1_000_000
        native = record["__CURSOR"]
        if cursor and not items and native != cursor:
            raise ValueError("stale_target")
        if stamp < start:
            break
        if stamp > end or not isinstance(native, str) or not re.fullmatch(r"[a-zA-Z0-9;=_-]{1,400}", native):
            raise ValueError("source_unavailable")
        if len(items) == query.limit:
            token = native
            break
        items.append(Entry(timestamp=datetime.fromtimestamp(stamp, UTC).isoformat(),
                           priority=int(record["PRIORITY"]), message=message(record.get("MESSAGE"))))
    if cursor and not items:
        raise ValueError("stale_target")
    return Journal(source="journalctl/" + query.source, observed_at=now(), items=items, cursor=token)


class ConfigQuery(Model):
    resource_id: Literal["ssh_client"]


class Directive(Model):
    name: Literal["hashknownhosts", "gssapiauthentication", "forwardagent", "forwardx11"]
    enabled: bool


class Config(Observed):
    sha256: str
    size_bytes: int
    directives: list[Directive] = Field(max_length=100)


def config():
    with os.fdopen(os.open(SSH_CONFIG, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > 32768:
            raise ValueError("source_unavailable")
        raw = stream.read(32769)
        if len(raw) != info.st_size or os.fstat(stream.fileno()).st_mtime_ns != info.st_mtime_ns:
            raise ValueError("source_unavailable")
    rows = []
    for line in raw.decode().splitlines():
        match = re.fullmatch(r"(hashknownhosts|gssapiauthentication|forwardagent|forwardx11)[\s=]+(yes|no)",
                             line.partition("#")[0].strip().lower())
        if match:
            rows.append(Directive(name=match[1], enabled=match[2] == "yes"))
    return Config(source="ssh_client", observed_at=now(), sha256=sha256(raw).hexdigest(),
                  size_bytes=len(raw), directives=rows[:100],
                  limitations=["directives_truncated"] if len(rows) > 100 else [])


class Container(Model):
    alias: Literal["n8n"]
    state: str
    uptime_seconds: int | None
    health: str | None


class Readiness(Observed):
    reachable: bool | None
    ready: bool | None
    http_status: int | None


def readiness(port):
    conn = HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        conn.request("GET", "/healthz/readiness")
        with conn.getresponse() as response:
            status = response.status
        return Readiness(source="n8n/healthz/readiness", observed_at=now(), reachable=True, http_status=status,
                         ready=status == 200 if status in (200, 503) else None,
                         limitations=[] if status in (200, 503) else ["unexpected_http_status"])
    except (OSError, HTTPException) as exc:
        return Readiness(source="n8n/healthz/readiness", observed_at=now(), http_status=None,
                         reachable=False if isinstance(exc, ConnectionRefusedError) else None,
                         ready=None, limitations=["readiness_unavailable"])
    finally:
        conn.close()
