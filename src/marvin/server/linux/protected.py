"""One fixed read on the existing root connection. No shell or script input."""

from datetime import datetime
import re
import socket
import time
from typing import Literal

from pydantic import Field, TypeAdapter

from marvin.core.config import Model
from marvin.core.models import now
from marvin.core.operations import Digest, sha
from . import sources
from .system import Rows

PREFIX = b"read-v1 "
MAX_REPLY = 32768
DOCKER = "/usr/bin/docker"
CONTAINER = "marvin-p2d-n8n-1"


class Containers(Model):
    kind: Literal["containers"]


class Journal(Model):
    kind: Literal["journal"]
    source: Literal["marvin_server", "marvin_tunnel", "n8n"]
    start: float = Field(allow_inf_nan=False, gt=0)
    limit: int = Field(ge=1, le=100)
    cursor: str | None = Field(default=None, pattern=r"^[a-zA-Z0-9;=_-]{1,400}$")


class PublicationMode(Model):
    kind: Literal["publication_mode"]


class Deployment(Model):
    digest: Digest


_REQUEST = TypeAdapter(Containers | Journal | PublicationMode)
IMAGE = "sha256:2a3d82aa9f8d94695ce6cfa51bc331b56e2ebe7d916fb12463bfefe205eaf440"


def inspect_container(*, publication=False):
    # Project on the privileged side. Verify the Compose identity even if a
    # container has taken over the fixed name. Never serialize State.Health.Log.
    template = ('{{.Name}} {{index .Config.Labels "com.docker.compose.project"}} '
                '{{index .Config.Labels "com.docker.compose.service"}} {{.Id}} '
                '{{.State.Status}} {{.State.StartedAt}} '
                '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}} '
                '{{.HostConfig.LogConfig.Type}}')
    if publication:
        # Docker renders only fixed predicates. No raw environment, command or port list.
        template += (
            ' {{.Image}} {{range .Config.Env}}{{$k := index (split . "=") 0}}'
            '{{if eq $k "DB_TYPE"}}{{if eq . "DB_TYPE=sqlite"}} sqlite{{else}} x{{end}}{{end}}'
            '{{if eq $k "N8N_USE_WORKFLOW_PUBLICATION_SERVICE"}}'
            '{{if eq . "N8N_USE_WORKFLOW_PUBLICATION_SERVICE=false"}} sync{{else}} x{{end}}{{end}}'
            '{{if or (eq $k "N8N_USE_WORKFLOW_PUBLICATION_SERVICE_FILE") (eq $k "N8N_CONFIG_FILES") '
            '(eq $k "NODE_OPTIONS") (eq $k "EXECUTIONS_MODE") (eq $k "DB_TYPE_FILE")}} x{{end}}{{end}}'
            ' {{if and (eq (join .Config.Entrypoint " ") "tini -- /docker-entrypoint.sh") '
            '(not .Config.Cmd)}}stock{{end}}'
            ' {{range $p, $bindings := .NetworkSettings.Ports}}{{range $bindings}}'
            '{{if and (eq $p "5678/tcp") (eq .HostIp "127.0.0.1") (eq .HostPort "5678")}}'
            'local{{else}}x{{end}}{{end}}{{end}}')
    fields = sources.run(DOCKER, "--host=unix:///run/docker.sock", "container", "inspect",
                         "--format", template, CONTAINER, maximum=512).split()
    if publication:
        if (len(fields) != 13 or fields[4] != "running" or fields[6] != "healthy" or fields[8] != IMAGE
                or set(fields[9:11]) != {"sync", "sqlite"} or fields[11:] != ["stock", "local"]):
            raise ValueError("source_unavailable")
        fields = fields[:8]
    if len(fields) != 8 or fields[:3] != ["/" + CONTAINER, "marvin-p2d", "n8n"]:
        raise ValueError("source_unavailable")
    identity, state, started, health, driver = fields[3:]
    if (not re.fullmatch("[0-9a-f]{64}", identity)
            or state not in {"created", "restarting", "running", "removing", "paused", "exited", "dead"}
            or health not in {"none", "starting", "healthy", "unhealthy"}):
        raise ValueError("source_unavailable")
    return identity, state, started, health, driver


def read(query):
    if isinstance(query, PublicationMode):
        identity, *_ = inspect_container(publication=True)
        return Deployment(digest=sha(identity))
    if isinstance(query, Containers):
        _, state, started, health, _ = inspect_container()
        uptime = None
        limitations = []
        if state == "running":
            stamp = datetime.fromisoformat(started)
            if stamp.tzinfo and 0 < stamp.timestamp() <= time.time():
                uptime = int(time.time() - stamp.timestamp())
        if uptime is None:
            limitations.append("uptime_unavailable")
        if health == "none":
            limitations.append("health_unavailable")
            health = None
        item = sources.Container(alias="n8n", state=state, uptime_seconds=uptime, health=health)
        return Rows[sources.Container](source="docker/n8n", observed_at=now(), items=[item],
                                       cursor=None, limitations=limitations)
    end = time.time()
    if query.start > end:
        raise ValueError("invalid_argument")
    if query.source == "n8n":
        identity, _, _, _, driver = inspect_container()
        if driver != "journald":
            raise ValueError("source_unavailable")
        target = ("_UID=0", "_COMM=dockerd", "CONTAINER_ID_FULL=" + identity)
    else:
        target = ("--unit=" + sources.UNITS[query.source],)
    return sources.journal(query, max(query.start, end - 86400), end, query.cursor, target)


def reply(line):
    try:
        if len(line) > 2048:
            raise ValueError("invalid_argument")
        query = _REQUEST.validate_json(line)
        data = read(query).model_dump_json().encode()
        if len(data) <= MAX_REPLY:
            return data
    except (ValueError, KeyError, TypeError, OSError, OverflowError) as exc:
        if str(exc) == "stale_target":
            return b"stale_target"
    return b"source_unavailable"


def request(query, model):
    from ..root_worker import ROOT_SOCKET

    try:
        with socket.socket(socket.AF_UNIX) as control, control.makefile("rb") as stream:
            control.settimeout(10)
            control.connect(ROOT_SOCKET)
            if not re.fullmatch(rb"/[^\n]+ [0-9a-f]{64}\n", stream.readline(1024)):
                raise ValueError()
            control.sendall(PREFIX + query.model_dump_json().encode() + b"\n")
            data = stream.readline(MAX_REPLY + 2)
            if data == b"stale_target\n":
                raise ValueError("stale_target")
            if len(data) > MAX_REPLY + 1 or not data.endswith(b"\n"):
                raise ValueError()
            return model.model_validate_json(data)
    except (OSError, ValueError) as exc:
        if str(exc) == "stale_target":
            raise
        raise ValueError("source_unavailable") from None


def deployment():
    return request(PublicationMode(kind="publication_mode"), Deployment).digest


def containers():
    return request(Containers(kind="containers"), Rows[sources.Container])


def logs(query, start, cursor):
    return request(Journal(kind="journal", source=query.source, start=start,
                           limit=query.limit, cursor=cursor), sources.Journal)
