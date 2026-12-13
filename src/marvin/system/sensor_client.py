"""Read the System module's bounded snapshot. SCM accepts only a fixed observation control."""
import json
import time
from pathlib import Path

from .sensor_package import SERVICE
OBSERVE = 128


def directory():
    from win32com.shell import shell, shellcon
    return Path(shell.SHGetFolderPath(0, shellcon.CSIDL_PROGRAM_FILES, None, 0)) / SERVICE


def read_snapshot(pid):
    import win32con
    import win32file

    path = directory() / "observation.json"
    h = win32file.CreateFile(str(path), win32con.GENERIC_READ,
                             win32con.FILE_SHARE_READ | win32con.FILE_SHARE_DELETE,
                             None, win32con.OPEN_EXISTING, 0, None)
    try:
        _, payload = win32file.ReadFile(h, 131073)
    finally:
        h.Close()
    return validate_snapshot(payload, pid)


def validate_snapshot(payload, pid):
    from datetime import datetime

    if len(payload) > 131072:
        raise ValueError("size_limit")
    page = json.loads(payload)
    if not isinstance(page, dict):
        raise ValueError("invalid_source_data")
    if page.get("protocol") != 1:
        raise ValueError("component_incompatible")
    if page.get("pid") != pid:
        return None
    observed = datetime.fromisoformat(page["observed_at"])
    if observed.tzinfo is None or not isinstance(page["rows"], list):
        raise ValueError("invalid_source_data")
    if len(page["rows"]) > 192:
        raise ValueError("size_limit")
    if 0 <= time.time() - observed.timestamp() < 7:
        return page


def observe():
    import pywintypes
    import win32service as scm

    try:
        manager = scm.OpenSCManager(None, None, scm.SC_MANAGER_CONNECT)
        try:
            service = scm.OpenService(manager, SERVICE, scm.SERVICE_START | scm.SERVICE_QUERY_STATUS | scm.SERVICE_USER_DEFINED_CONTROL)
            try:
                status = scm.QueryServiceStatusEx(service)
                if status["CurrentState"] == scm.SERVICE_STOPPED:
                    try:
                        scm.StartService(service, None)
                    except pywintypes.error as exc:
                        if exc.winerror != 1056:  # another reader started it
                            raise
                end = time.monotonic() + 11
                requested = False
                while time.monotonic() < end:
                    status = scm.QueryServiceStatusEx(service)
                    if status["CurrentState"] == scm.SERVICE_RUNNING:
                        if not requested:
                            scm.ControlService(service, OBSERVE)
                            requested = True
                        try:
                            page = read_snapshot(status["ProcessId"])
                        except pywintypes.error as exc:
                            if exc.winerror not in {2, 3, 32}:
                                raise
                        else:
                            if page:
                                return page
                    elif status["CurrentState"] == scm.SERVICE_STOPPED:
                        return {"issue": "source_unavailable"}
                    time.sleep(.25)
                return {"issue": "timeout"}
            finally:
                scm.CloseServiceHandle(service)
        finally:
            scm.CloseServiceHandle(manager)
    except pywintypes.error as exc:
        return {"issue": {5: "access_denied", 1060: "component_missing", 1058: "driver_unavailable",
                          1068: "driver_unavailable", 1075: "driver_unavailable"}.get(exc.winerror, "source_unavailable")}
    except ValueError as exc:
        if str(exc) in {"component_incompatible", "size_limit"}:
            return {"issue": str(exc)}
        return {"issue": "invalid_source_data"}
    except (OSError, TypeError, KeyError, OverflowError):
        return {"issue": "invalid_source_data"}
