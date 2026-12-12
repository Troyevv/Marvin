"""Local runtime.log only. Never serialize a plan, path, binding or exception."""

from functools import cache
import hashlib
import json
import logging
from pathlib import Path
import re
import sys

from marvin.core.models import now
from marvin.version import application_version

_COUNTERS = ("revision", "entries", "files", "directories", "active_workers",
             "inaccessible_files", "inaccessible_directories", "policy_excluded",
             "reparse_excluded", "changed_entries", "io_errors", "visibility_excluded",
             "memory_bytes", "memory_peak_bytes", "memory_limit_bytes", "error")
_APIS = {"FindFirstChangeNotificationW", "WaitForSingleObject", "GetOverlappedResult",
         "ReadDirectoryChangesW", "CreateFile", "GetSecurityInfo", "GetFileInformationByHandle",
         "GetTokenInformation", "FILE_NOTIFY_INFORMATION", "CreateEvent", "ResetEvent"}
_ERRORS = {"permission_denied", "source_unavailable", "ordinary_token_required", "unsupported",
           "snapshot_visibility_unavailable", "snapshot_expired", "resource_limit", "cancelled",
           "timeout", "conflict", "queue_full", "stale_target"}


@cache
def _build():
    sha = None
    try:
        # Installed and PR Testing bundles keep this beside the python directory.
        with (Path(sys.executable).parent.parent / "REVISION.txt").open(encoding="ascii") as stream:
            value = stream.read(64).strip()
        if re.fullmatch("[0-9a-f]{40}", value):
            sha = value
    except (OSError, UnicodeError):
        pass
    return dict(version=application_version(), sha=sha)


def failure_code(exc):
    if isinstance(exc, ValueError) and str(exc) in _ERRORS:
        return str(exc)
    return "source_unavailable"


def evidence(cause, exc=None):
    code = getattr(exc, "winerror", None)
    api = getattr(exc, "funcname", None) or getattr(getattr(exc, "__cause__", None), "funcname", None)
    return dict(cause=cause, winerror=code if type(code) is int else None,
                api=api if api in _APIS else None)


def record(phase, reason, *, job=None, snapshot=None, selection=None, origin=None,
           status=None, guard=None, transport=None, **fields):
    """Only internal enums and bounded numeric observations belong in fields."""
    try:
        data = dict(utc=now(), **_build(), phase=phase, reason=reason, request_id=job,
                    snapshot_id=snapshot, transport_id=transport, origin=origin,
                    scope_ref=hashlib.sha256(selection.encode()).hexdigest()[:16] if selection else None,
                    **fields)
        if guard is not None:
            data.update(guard_reason=getattr(guard, "reason", None),
                        evidence=getattr(guard, "failure", None))
        if status:
            data["native"] = {k: status[k] for k in _COUNTERS if type(status.get(k)) is int}
            data["native"]["state"] = status["state"]
        logging.getLogger(__name__).info("file_analysis %s", json.dumps(data, separators=(",", ":")))
    except Exception:
        # A diagnostic failure cannot prevent revocation or worker teardown.
        logging.getLogger(__name__).warning("file_analysis diagnostic_unavailable")
