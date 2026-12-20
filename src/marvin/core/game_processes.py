"""Shared installation matching. No polling, history or account state."""

from pathlib import Path

import psutil


def running_games(paths, processes=None, binaries=None):
    """Match verified installations. Require Steam ancestry unless a game specifies its binaries."""
    if not paths:
        return
    names = None
    if binaries is not None and all(app in binaries for app in paths.values()):
        names = {name for app in paths.values() for name in binaries[app]}
    for proc in psutil.process_iter() if processes is None else processes:
        try:
            name = proc.name().lower()
            if names is not None and name not in names:
                continue
            if "launcher" in name or name in {
                "steam.exe",
                "gameoverlayui.exe",
                "steamwebhelper.exe",
                "unitycrashhandler64.exe",
            }:
                continue
            exe = proc.exe()
            if not exe:
                continue
            path = Path(exe).resolve()
            app = next((paths[d] for d in path.parents if d in paths), None)
            if not app:
                continue
            if binaries is not None and path.name.lower() != name:
                continue
            if binaries is not None and app in binaries:
                if name not in binaries[app]:
                    continue
            elif not any(p.name().lower() == "steam.exe" for p in proc.parents()):
                continue
            yield app, proc.pid, proc.create_time()
        except (psutil.Error, OSError):
            continue
