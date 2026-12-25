"""Owner panel deployment of the stock Yidhar plug-in and its portable CLI."""

from functools import cache
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import ZipFile

import psutil

from marvin.system.file_scope import directory_lock, directories, filesystem_errors, is_link
from .. import discovery
from ..x4_live.install import digest, regular, write_json
from ..x4_live.runtime import choices
from .pipe import BUILD, check_build

KIT = Path(__file__).with_name("yidhar.zip")
SHA256 = "c59092de228b4ec587763f1836b11e2b499e48a21c537e8eaefdd4fabb355083"
PLUGIN = "plugins/stellaris-mcp/"
FILES = ("stl.exe", "LICENSE", PLUGIN+"stellaris_bridge.dll", PLUGIN+"stl-plugin.json",
         PLUGIN+"defaults/stellaris_mcp.ini")
ERRORS = {
    "unsupported_version": "Для Yidhar 0.8.3 нужна Stellaris 4.6.2 Windows x64. Автосохранения доступны отдельно.",
    "running": "Закройте Stellaris и дождитесь завершения запуска.",
    "kit": "Комплект Yidhar повреждён. Проверьте сборку Marvin.",
    "conflict": "Файлы Yidhar изменены. Установка и запуск остановлены, чужие файлы сохранены.",
    "game": "Укажите папку с stellaris.exe и launcher-settings.json.",
    "mods": "Проверьте набор модов в Paradox Launcher и повторите запуск.",
}


@cache
def payload():
    blob = KIT.read_bytes()
    if digest(blob) != SHA256:
        raise ValueError("kit")
    with ZipFile(BytesIO(blob)) as archive:
        files = {name: archive.read(name) for name in FILES}
    manifest = json.loads(files[PLUGIN+"stl-plugin.json"])
    if (manifest["version"] != "0.8.3" or manifest["id"] != "stellaris-mcp"
            or manifest["game"]["exe_timestamps"] != [f"0x{BUILD:08X}"]):
        raise ValueError("kit")
    return files


def folder(path):
    if any(is_link(part.lstat()) for part in directories(path) if part.exists() or part.is_symlink()):
        raise ValueError("conflict")


def check_game(root):
    folder(root)
    exe, settings = root/"stellaris.exe", root/"launcher-settings.json"
    if not exe.is_file() or not settings.is_file():
        raise ValueError("game")
    regular(exe)
    regular(settings)
    check_build(exe)
    cfg = json.loads(settings.read_text("utf-8-sig"))
    if (not isinstance(cfg, dict) or not isinstance(cfg.get("gameDataPath", ""), str)
            or str(cfg.get("exePath") or "stellaris.exe").replace(chr(92), "/").lower()
            not in ("./stellaris.exe", "stellaris.exe")):
        raise ValueError("game")
    raw = cfg.get("gameDataPath") or "%USER_DOCUMENTS%/Paradox Interactive/Stellaris"
    data = Path(raw.replace("%USER_DOCUMENTS%", str(discovery.known_folder("Documents"))))
    if not data.is_absolute():
        raise ValueError("game")
    return data


def verify(kit):
    folder(kit)
    for name, data in payload().items():
        file = kit/name
        folder(file.parent)
        if not file.is_file():
            raise ValueError("conflict")
        regular(file)
        if file.stat().st_size != len(data) or file.read_bytes() != data:
            raise ValueError("conflict")


def playset(data_dir):
    # Match the order selected in the game. stl preserves disabled DLCs when omitted.
    path = data_dir/"dlc_load.json"
    mods = []
    if path.exists():
        regular(path)
        doc = json.loads(path.read_text("utf-8-sig"))
        mods = doc.get("enabled_mods", []) if isinstance(doc, dict) else None
        if not isinstance(mods, list) or not all(isinstance(m, str) for m in mods):
            raise ValueError("mods")
    return dict(version=1, active="marvin", playsets=[dict(id="marvin", name="Marvin",
        mods=[dict(id=m, enabled=True) for m in mods], plugins=[dict(id="stellaris-mcp", enabled=True)])])


class Deployment:
    def __init__(self):
        self.launcher = None
        self.failed = False

    def busy(self):
        if self.launcher is not None and self.launcher.poll() is not None:
            self.failed = self.launcher.returncode != 0
            self.launcher = None
        return self.launcher is not None

    @staticmethod
    def location():
        return discovery.known_folder("LocalAppData")/"Marvin"/"Gaming"/"Stellaris"

    @staticmethod
    def game(service):
        paths = choices(service.manual, "stellaris", "281990", "stellaris.exe")
        if not paths:
            raise ValueError("game")
        return Path(paths[0])

    def panel(self, service):
        result = dict(installed=False, ready=False, busy=self.busy(), failed=self.failed, root="", error="")
        try:
            kit = self.location()/"kit"
            folder(kit)
            if kit.exists():
                verify(kit)
                result["installed"] = True
            root = self.game(service)
            result["root"] = str(root)
            check_game(root)
            result["ready"] = True
        except (OSError, ValueError) as exc:
            result["error"] = ERRORS.get(str(exc), "Проверьте комплект Yidhar и папку игры.")
        return result

    def command(self, service, cmd):
        generation = service.authorize()
        if cmd.game_id != "stellaris":
            raise ValueError("invalid_argument")
        try:
            with filesystem_errors():
                return self.change(service, cmd, lambda: service.authorize(generation=generation))
        except (OSError, ValueError) as exc:
            return dict(error=ERRORS.get(str(exc), "Проверьте доступ Gaming, папку игры и файлы Yidhar."))

    def change(self, service, cmd, authorize):
        if self.busy() or any((p.info["name"] or "").casefold() == "stellaris.exe"
                              for p in psutil.process_iter(["name"])):
            raise ValueError("running")
        base = self.location()
        kit = base/"kit"
        folder(kit)
        if cmd.action != "stellaris_remove":
            root = self.game(service)
            if str(root) != cmd.folder:
                raise ValueError("game")
            data = check_game(root)
        authorize()
        base.mkdir(parents=True, exist_ok=True)
        with directory_lock(base):
            if cmd.action == "stellaris_install":
                self.failed = False
                if kit.exists():
                    verify(kit)
                else:
                    with TemporaryDirectory(dir=base) as temp:
                        stage = Path(temp)/"kit"
                        for name, blob in payload().items():
                            file = stage/name
                            file.parent.mkdir(parents=True, exist_ok=True)
                            file.write_bytes(blob)
                        verify(stage)
                        authorize()
                        stage.rename(kit)
            elif cmd.action == "stellaris_remove":
                verify(kit)
                authorize()
                # Detach the complete kit first. Keep generated logs, config and any user files.
                old = base/("removed-" + uuid4().hex)
                kit.rename(old)
                for name in FILES:
                    (old/name).unlink()
                for path in (old/PLUGIN/"defaults", old/PLUGIN, old/"plugins", old):
                    if not any(path.iterdir()):
                        path.rmdir()
                self.failed = False
                return {}
            elif cmd.action == "stellaris_launch":
                verify(kit)
                state = base/"state"/"stellaris-launcher"
                folder(state)
                state.mkdir(parents=True, exist_ok=True)
                write_json(state/"playsets.json", playset(data))
                authorize()
                self.failed = False
                self.launcher = subprocess.Popen(
                    [str(kit/"stl.exe"), "--game", str(root), "launch", "--no-notice"], cwd=kit,
                    env=dict(os.environ, APPDATA=str(state.parent), STL_PLUGINS_DIR=str(kit/"plugins")),
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                raise ValueError("invalid_argument")
        reg = service.connections
        item = next((i for i in reg.items.values() if i.adapter == "stellaris_live"), None)
        if not item:
            return reg.configure(cmd.model_copy(update=dict(action="connect", adapter="stellaris_live")))
        return {"source_id": item.source}
