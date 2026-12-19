"""Catalog local installations before looking for a matching profile."""

import ctypes
import os
from pathlib import Path
import re
from uuid import UUID

import psutil

from marvin.system.file_scope import local_path, is_link, directories


def known_folder(name):
    if os.name != "nt":
        return Path.home() / name
    guid = UUID(
        {
            "Documents": "fdd39ad0-238f-46af-adb4-6c85480369c7",
            "LocalLow": "a520a1a4-1780-4ff6-bd18-167343c5af16",
        }[name]
    )
    path = ctypes.c_wchar_p()
    if ctypes.windll.shell32.SHGetKnownFolderPath(
        ctypes.create_string_buffer(guid.bytes_le), 0, None, ctypes.byref(path)
    ):
        raise OSError
    try:
        return local_path(path.value)
    finally:
        ctypes.windll.ole32.CoTaskMemFree(path)


def roots(profile):
    try:
        parts = profile.root
        base = known_folder(profile.folder)
        if "*" in parts:
            split = parts.index("*")
            base = base.joinpath(*parts[:split])
            if not base.is_dir() or any(is_link(p.lstat()) for p in directories(base)):
                return []
            suffix = parts[split + 1 :]
            candidates = [base.joinpath(*suffix)]
            for index, folder in enumerate(base.iterdir()):
                if index >= 128:
                    break
                if not is_link(folder.lstat()) and folder.is_dir():
                    candidates.append(folder.joinpath(*suffix))
        else:
            candidates = [base.joinpath(*parts)]
        return [
            str(p) for p in candidates if p.is_dir() and not any(is_link(d.lstat()) for d in directories(p))
        ]
    except (OSError, ValueError):
        return []


def libraries():
    if os.name != "nt":
        return []
    import winreg

    folders = []
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
            base = local_path(winreg.QueryValueEx(key, "SteamPath")[0])
        folders.append(base)
        vdf = base / "steamapps" / "libraryfolders.vdf"
        if not is_link(vdf.lstat()) and vdf.stat().st_size <= 1024**2:
            text = vdf.read_text("utf-8-sig")
            for item in re.findall(r'"path"\s+"([^"]+)"', text)[:32]:
                folders.append(local_path(item.replace("\\\\", "\\")))
    except (OSError, ValueError):
        pass
    return list(dict.fromkeys(folders))


def discover(profiles, manual, folders=None, processes=None):
    installed = {}
    try:
        from marvin.steam.activity import installations
    except ImportError:
        installations = None
    apps = {p.app_id: p.game_id for p in profiles.values()}
    games = {k: dict(game_id=k, title=p.title, installed=False, running=False) for k, p in profiles.items()}
    for root in libraries() if folders is None else folders:
        if not installations:
            break
        try:
            titles = {}
            for path, app in installations([root], titles).items():
                key = apps.get(app, f"steam:{app}")
                installed[path] = key
                games[key] = dict(
                    game_id=key,
                    title=profiles[key].title if key in profiles else titles.get(app, path.name)[:120],
                    installed=True,
                    running=False,
                )
        except (KeyError, ValueError, OSError):
            continue
    for key, path in manual.items():
        if (
            key in profiles
            and path.is_dir()
            and any((path / name).is_file() for name in profiles[key].binaries)
        ):
            installed[path] = key
            games[key]["installed"] = True
    live = set()
    for proc in (psutil.process_iter() if processes is None else processes) if installed else ():
        try:
            name = proc.name().lower()
            if "launcher" in name or name in {
                "steam.exe",
                "gameoverlayui.exe",
                "steamwebhelper.exe",
                "unitycrashhandler64.exe",
                "crashreporter.exe",
            }:
                continue
            exe = proc.exe()
            if not exe:
                continue
            path = Path(exe).resolve()
            key = next((installed[parent] for parent in path.parents if parent in installed), None)
            if not key or path.name.lower() != name:
                continue
            if key in profiles and name not in {n.lower() for n in profiles[key].binaries}:
                continue
            if key not in profiles and not any(p.name().lower() == "steam.exe" for p in proc.parents()):
                continue
            live.add((key, proc.pid, proc.create_time()))
            games[key]["running"] = True
        except (psutil.Error, OSError, ValueError):
            continue
    return games, live
