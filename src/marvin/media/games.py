"""Match only a foreground executable, never infer a title from fullscreen."""

from marvin.core.language import tr

from pathlib import PureWindowsPath

BUILTIN = {"elitedangerous64.exe": "Elite Dangerous", "elitedangerous.exe": "Elite Dangerous",
           "forzahorizon5.exe": "Forza Horizon 5"}


def profile(path, title):
    file = PureWindowsPath(path)
    if (not file.is_absolute() or len(file.drive) != 2 or file.suffix.lower() != ".exe"
            or ".." in file.parts or not title.strip()):
        raise ValueError(tr("media.games", "Select a local game .exe and enter a name."))
    return str(file).casefold(), title.strip()


def match(path, games):
    exe = PureWindowsPath(path)
    return games.get(str(exe).casefold()) or BUILTIN.get(exe.name.casefold())


def foreground(games):
    import psutil
    import win32gui
    import win32process
    import pywintypes
    from marvin.system.scan_admission import foreground_window

    try:
        hwnd = foreground_window()
        if hwnd and not win32gui.IsIconic(hwnd):
            process = psutil.Process(win32process.GetWindowThreadProcessId(hwnd)[1])
            title = match(process.exe(), games)
            if title and hwnd == foreground_window():
                return title, process.pid, process.create_time()
    except (OSError, psutil.Error, pywintypes.error):
        pass
    return None
