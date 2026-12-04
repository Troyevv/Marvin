"""Bounded local TCP/UDP view from the Windows IP helper tables exposed by psutil."""
import socket
from uuid import uuid4

import psutil

from marvin.core.models import now


def sample():
    observed = now()
    rows = []
    issues = []
    try:
        entries = psutil.net_connections(kind="inet")
    except (psutil.AccessDenied, PermissionError):
        entries, issues = [], ["access_denied"]
    except (psutil.Error, OSError):
        entries, issues = [], ["source_unavailable"]
    for entry in entries[:1024]:
        tcp = entry.type == socket.SOCK_STREAM
        rows.append(dict(kind="tcp" if tcp else "udp", name="TCP" if tcp else "UDP",
                         state=entry.status if tcp else None, pid=entry.pid,
                         local_address=entry.laddr.ip if entry.laddr else None,
                         local_port=entry.laddr.port if entry.laddr else None,
                         remote_address=entry.raddr.ip if entry.raddr else None,
                         remote_port=entry.raddr.port if entry.raddr else None))
    if len(entries) > len(rows):
        issues.append("size_limit")
    return dict(snapshot_id=uuid4().hex, items=rows, snapshot=dict(completed_at=observed,
                status="partial" if issues else "complete", sources=[dict(source="iphelper", issues=issues)]))

