"""Exercise the bundled service on the disposable installed-Windows acceptance runner."""
import json
import os
from pathlib import Path
import time


def exercise(out):
    from marvin.updates import transaction as tx
    from marvin.system import sensor_client as reader, sensor_package as package
    import ctypes
    import pywintypes
    import win32api
    import win32con
    import win32security as sec
    import win32service as scm

    if os.environ.get("GITHUB_ACTIONS") != "true" or not tx.installed():
        raise RuntimeError("Sensor acceptance requires the disposable installed Windows runner")
    assert not package.installed_product(), "Refusing to replace an existing machine component"
    out = Path(out)
    log = out / "sensor-msi.log"
    ctypes.windll.msi.MsiEnableLogW(0x1fff, str(log), 0)
    try:
        assert package.change("install") == "installed"
        assert package.pawn_version() in package.CURRENT, "Expected the packaged PawnIO release"
        # Exclude Administrators from all positive access checks for the actual read.
        original = sec.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_ALL_ACCESS)
        admins = sec.CreateWellKnownSid(sec.WinBuiltinAdministratorsSid, None)
        limited = sec.CreateRestrictedToken(original, 1, [(admins,0)], [], [])
        sec.ImpersonateLoggedOnUser(limited)
        try:
            assert not ctypes.windll.shell32.IsUserAnAdmin()
            manager = scm.OpenSCManager(None,None,scm.SC_MANAGER_CONNECT)
            try:
                try:
                    writable = scm.OpenService(manager,reader.SERVICE,scm.SERVICE_CHANGE_CONFIG)
                except pywintypes.error as exc:
                    assert exc.winerror == 5
                else:
                    scm.CloseServiceHandle(writable)
                    raise AssertionError("An ordinary reader could reconfigure the service")
                first = reader.observe()
                assert "pid" in first and first["protocol"] == 1, first
                assert first.get("issue") != "driver_unavailable", "Signed x64 image did not pass the service check"
                time.sleep(5)
                second = reader.observe()
                if second.get("observed_at") == first["observed_at"]:
                    time.sleep(.7)
                    second = reader.observe()
                assert second.get("pid") == first["pid"] and second["observed_at"] > first["observed_at"]
                service = scm.OpenService(manager, reader.SERVICE, scm.SERVICE_QUERY_STATUS)
                try:
                    until = time.monotonic() + 30
                    while scm.QueryServiceStatusEx(service)["CurrentState"] != scm.SERVICE_STOPPED:
                        if time.monotonic() >= until: raise AssertionError("Unused sensor host remained active")
                        time.sleep(.4)
                finally:
                    scm.CloseServiceHandle(service)
                resumed = reader.observe()
                assert resumed.get("pid") and resumed["observed_at"] > second["observed_at"], resumed
            finally:
                scm.CloseServiceHandle(manager)
        finally:
            sec.RevertToSelf()
            limited.Close()
            original.Close()
        receipt = dict(standard_user=True, service_reconfiguration_denied=True, idle_stop=True,
                       sample_count=len(second["rows"]), source_status=second["issue"], restarted=True)
    finally:
        if package.installed_product():
            assert package.change("remove") == "removed"
        ctypes.windll.msi.MsiEnableLogW(0,None,0)
    assert not package.installed_product()
    receipt["removed"] = True
    (out/"sensor-component.json").write_text(json.dumps(receipt,indent=2))
