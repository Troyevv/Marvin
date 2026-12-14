"""One panel generation. Window replacement is allowed only before the first gesture."""


def owner(hwnd, gui, process):
    try:
        if hwnd and gui.IsWindow(hwnd):
            pid = process.GetWindowThreadProcessId(hwnd)[1]
            if pid > 0:
                return pid
    except Exception as error:
        if getattr(error, "winerror", None) not in (6, 1400):
            raise
    return None


class PanelTarget:
    def __init__(self, process, created, launcher, gui, api, info):
        self.process, self.launcher = process, launcher
        self.gui, self.api, self.info = gui, api, info
        self.hwnd = None
        info.update(ui_pid=process.pid, created=created, windows=[])
        if process.create_time() != created:
            raise RuntimeError("Panel PID reused before window discovery")

    def alive(self):
        if self.launcher.poll() is not None or not self.process.is_running():
            raise RuntimeError(f"Panel generation lost: pid={self.process.pid}, owner_exit={self.launcher.returncode}")

    def current(self, handle):
        self.alive()
        return owner(handle, self.gui, self.api) == self.process.pid

    def require(self):
        if not self.current(self.hwnd):
            raise RuntimeError(f"Lost panel window {self.hwnd}, expected pid={self.process.pid}")
        return self.hwnd

    def ready(self, handles, title, caption):
        self.alive()
        for handle in handles:
            try:
                if not self.current(handle) or self.gui.GetWindowText(handle) != title:
                    continue
                if self.hwnd != handle:
                    self.hwnd = handle
                    self.info["windows"].append(handle)
                if self.current(handle) and caption(handle) and self.current(handle):
                    return handle
            except Exception as error:
                if getattr(error, "winerror", None) not in (6, 1400):
                    raise
                self.info["windows"].append(dict(lost=handle, winerror=error.winerror))
                self.alive()
        return None


def editor_window(handles, title, launcher, gui, api):
    """The Windows venv launcher may own a separate python.exe with the Qt window."""
    if not launcher.is_running():
        raise RuntimeError(f"Editor launcher {launcher.pid} exited")
    processes = {p.pid: p for p in [launcher, *launcher.children(recursive=True)]}
    for handle in handles:
        process = processes.get(owner(handle, gui, api))
        if process and process.is_running() and gui.IsWindowVisible(handle):
            if gui.GetWindowText(handle) == title and owner(handle, gui, api) == process.pid:
                return handle, process
    return None


def first_open_complete(directory, pid, started_ns):
    """The caption can report HTCAPTION even before QML enters its opening animation."""
    import json
    try:
        lines = (directory / f"{pid}.jsonl").read_bytes().splitlines(keepends=True)
    except FileNotFoundError:
        return False
    for line in lines:
        if line.endswith(b"\n"):
            event = json.loads(line)
            if (event["stage"] == "window.first_open_complete" and event["pid"] == pid
                    and event["monotonic_ns"] >= started_ns):
                return True
    return False
