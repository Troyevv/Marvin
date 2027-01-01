"""Owner-only, fixed files, no archive paths or scripts from the game directory."""
from contextlib import contextmanager, ExitStack
import hashlib
import json
import logging
from pathlib import Path
import re
import secrets
import shutil
import stat
from uuid import uuid4
from xml.etree import ElementTree

import psutil

from marvin.system.file_scope import FileScope, is_link, directory_lock

BUNDLE = Path(__file__).parent
DLL = "MarvinX4.dll"
MOD = "marvin_x4"
BUILD = "27093066"
FILES = ("content.xml", "ui.xml", "NOTICE.txt", "LICENSE-x4-mcp.txt", "LICENSE-x4-llm-copilot.txt",
         "ui/json.lua", "ui/transport.lua", "ui/game.lua", "md/MarvinX4.xml")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def write_json(path, value):
    tmp = path.with_name(uuid4().hex + ".tmp")
    with tmp.open("x", encoding="utf-8") as file:
        json.dump(value, file)
    tmp.replace(path)


def regular(path):
    info = path.lstat()
    if is_link(info) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("x4_conflict")


def contents(mod):
    # Reject foreign files, junctions and renamed subdirectories before replacing anything.
    result = {}
    for folder in (mod, mod/"ui", mod/"md"):
        if is_link(folder.lstat()) or not folder.is_dir():
            raise ValueError("x4_conflict")
        for path in folder.iterdir():
            if path in (mod/"ui", mod/"md"):
                continue
            regular(path)
            name = path.relative_to(mod).as_posix()
            if name not in (*FILES, "ui/pair.lua", DLL) or path.stat().st_size > 1024**2:
                raise ValueError("x4_conflict")
            result[name] = digest(path.read_bytes())
    if set(result) != {*FILES, "ui/pair.lua", DLL}:
        raise ValueError("x4_conflict")
    return result


def payload(pair):
    manifest = json.loads((BUNDLE / "manifest.json").read_text("utf8"))
    data = {name:(BUNDLE / "mod" / name).read_bytes() for name in FILES}
    data[DLL] = (BUNDLE/DLL).read_bytes()
    if ({k:digest(v) for k,v in data.items()} != manifest["sha256"]
            or manifest["wire"] != 1 or manifest["mod_id"] != MOD):
        raise ValueError("x4_bundle")
    data["ui/pair.lua"] = f'MarvinX4Pair = "{pair}"\n'.encode()
    return data


def verified_installation(root, identity):
    # #304, 31a1c4d9: SHA-256 of json.dumps(manifest["sha256"], sort_keys=True).
    # Never execute, export or reuse another profile's pairing secret.
    mod = root/"extensions"/MOD
    try:
        hashes = contents(mod)
        pair = (mod/"ui/pair.lua").read_bytes()
        files = {k:v for k,v in hashes.items() if k != "ui/pair.lua"}
        manifest = json.loads((BUNDLE/"manifest.json").read_text("utf8"))
        if files == manifest["sha256"]:
            version = manifest["version"]
        elif digest(json.dumps(files, sort_keys=True).encode()) == (
                "5a4d5ee5e6fb98871129853b226f7470cee07a0e832674b111b5f47039733b2d"):
            version = "1.1.0"
        elif digest(json.dumps(files, sort_keys=True).encode()) == (
                "3e5d015e5d36d43d452b83fd6cd9589de0214d734993d8e166378855f28b0c01"):
            version = "1.1.1"
        elif digest(json.dumps(files, sort_keys=True).encode()) == (
                "70b8d7e73bceb69ec79098f8b7d3ced3b5760b29e5020e4363ac58f8ce3c7320"):
            version = "1.1.2"
        elif digest(json.dumps(files, sort_keys=True).encode()) == (
                "d6d18a4dc5ef90aeef7024ff51267646bec0ca8261c2752eb4d08c3b208f9cb2"):
            version = "1.1.3"
        elif digest(json.dumps(files, sort_keys=True).encode()) == (
                "199ef302fe55d18e4611a29cdc97cab7600721a607c25227ce830874178a66e1"):
            version = "1.1.4"
        else:
            raise ValueError("x4_conflict")
        if not re.fullmatch(rb'MarvinX4Pair = "[0-9a-f]{64}"\n', pair) or digest(pair) != hashes["ui/pair.lua"]:
            raise ValueError("x4_conflict")
    except FileNotFoundError:
        raise ValueError("x4_conflict") from None
    return dict(root=str(root), identity=identity, hashes=hashes, version=version, wire=1)


def build_id(root):
    manifest = root.parent.parent / "appmanifest_392160.acf"
    try:
        regular(manifest)
        if manifest.stat().st_size < 1024**2 and root.parent.name.lower() == "common":
            fields = dict(re.findall(r'"(buildid|appid|installdir)"\s+"([^"]+)"', manifest.read_text("utf-8-sig")))
            if fields.get("appid") == "392160" and fields.get("installdir") == root.name:
                return fields.get("buildid")
    except (OSError, ValueError):
        pass
    return None


def closed():
    if any((p.info["name"] or "").casefold() == "x4.exe" for p in psutil.process_iter(["name"])):
        raise ValueError("x4_running")


def absent(root):
    return not any(path.exists() or path.is_symlink() or path.is_junction()
                   for path in (root/"extensions"/MOD, root/DLL))


def discard_stage(stage, hashes):
    # A failed switch can leave a paired DLL and its staging directory behind.
    # Preserve foreign or modified content even in the private staging area.
    if stage.exists() and contents(stage) == hashes:
        shutil.rmtree(stage)
    dll = stage.with_suffix(".dll")
    if dll.exists():
        regular(dll)
        if dll.stat().st_size <= 1024**2 and digest(dll.read_bytes()) == hashes[DLL]:
            dll.unlink()


class Deployment:
    def __init__(self, profile, *, testing=False):
        self.profile = profile
        self.testing = testing
        name = "x4-test" if testing else "x4"
        self.path = profile/f"{name}-install.json"
        self.tx = profile/f"{name}-swap.json"

    def read(self):
        return json.loads(self.path.read_text("utf8")) if self.path.exists() else {}

    @contextmanager
    def target(self, folder, identity=None):
        scope = FileScope(self.profile)
        token = scope.select(str(folder))
        root = scope.current(token)[0]
        with directory_lock(root):
            info = root.stat()
            actual = [info.st_dev, info.st_ino]
            if identity and identity != [str(v) for v in actual]:
                raise ValueError("stale_target")
            regular(root/"X4.exe")
            extensions = root/"extensions"
            if extensions.exists() and (is_link(extensions.lstat()) or not extensions.is_dir()):
                raise ValueError("x4_conflict")
            yield root, [str(v) for v in actual]

    @staticmethod
    def verify(root, state):
        mod, dll = root/"extensions"/MOD, root/DLL
        if not state:
            if not absent(root):
                raise ValueError("x4_conflict")
            return
        regular(dll)
        if (contents(mod) != state["hashes"] or dll.stat().st_size > 1024**2
                or digest(dll.read_bytes()) != state["hashes"][DLL]):
            raise ValueError("x4_conflict")
        # A receipt pins the pairing and rollback files. Independently check the
        # version X4 actually displays, and pin the current kit to the shipped manifest.
        manifest = json.loads((BUNDLE/"manifest.json").read_text("utf8"))
        version = state["version"]
        if version == manifest["version"] and (
                {k:v for k,v in state["hashes"].items() if k != "ui/pair.lua"} != manifest["sha256"]):
            raise ValueError("x4_conflict")
        try:
            content = ElementTree.fromstring((mod/"content.xml").read_bytes())
        except ElementTree.ParseError:
            raise ValueError("x4_conflict") from None
        if (content.tag != "content" or content.get("id") != MOD or
                content.get("version") != version.replace(".", "")):
            raise ValueError("x4_conflict")

    def check(self, state):
        if not state.get("identity") or self.tx.exists():
            raise ValueError("stale_target")
        with self.target(state["root"], state["identity"]) as (root, _):
            if absent(root):
                raise ValueError("x4_missing")
            self.verify(root, state)

    def restore(self):
        txn = json.loads(self.tx.read_text("utf8"))
        before, after = txn["before"], txn["after"]
        state = before or after
        with self.target(state["root"], state["identity"]) as (root, _):
            closed()
            if self.read() == after and before != after:
                self.verify(root, after)
            else:
                saved = root / txn["saved"]
                if not re.fullmatch(r"\.marvin-x4-[0-9a-f]{32}", txn["saved"]):
                    raise ValueError("x4_conflict")
                for target, old in ((root/"extensions"/MOD, saved), (root/DLL, saved.with_suffix(".dll"))):
                    if before and not old.exists():
                        continue
                    if target.exists():
                        if target.name == DLL:
                            regular(target)
                            if digest(target.read_bytes()) != after["hashes"][DLL]:
                                raise ValueError("x4_conflict")
                            target.unlink()
                        else:
                            if contents(target) != after["hashes"]:
                                raise ValueError("x4_conflict")
                            shutil.rmtree(target)
                    if before:
                        old.rename(target)
                self.verify(root, before)
            if after and txn.get("stage"):
                if not re.fullmatch(r"\.marvin-x4-[0-9a-f]{32}", txn["stage"]):
                    raise ValueError("x4_conflict")
                discard_stage(root / txn["stage"], after["hashes"])
            self.tx.unlink()

    def change(self, folder, verb, authorize):
        log = logging.getLogger(__name__)
        profile = "testing" if self.testing else "stable"
        try:
            self._change(folder, verb, authorize)
        except Exception as exc:
            log.warning("X4 deployment %s %s failed (%s, errno=%s)", profile, verb,
                        type(exc).__name__, getattr(exc, "errno", None))
            raise
        log.info("X4 deployment %s %s verified", profile, verb)

    def _change(self, folder, verb, authorize):
        closed()
        if self.tx.exists():
            authorize()
            self.restore()
            return
        before = self.read()
        if self.testing and (verb == "recover" or (self.profile/"x4-swap.json").exists()):
            raise ValueError("x4_conflict")
        if before and Path(folder) != Path(before["root"]):
            raise ValueError("x4_conflict")
        with self.target(folder, before.get("identity")) as (root, ident), ExitStack() as cleanup:
            if self.testing:
                stable = self.profile/"x4-install.json"
                if stable.is_file():
                    recorded = json.loads(stable.read_text("utf8"))
                    if recorded and (recorded.get("identity") == ident or Path(recorded["root"]) == root):
                        raise ValueError("x4_conflict")
            recovering = verb == "recover"
            # A fully removed kit has no on-disk predecessor to swap or roll back.
            # Retain this profile's binding. Never reclaim a partial or foreign kit.
            binding = before
            if verb == "install" and before and absent(root):
                before = {}
            if recovering:
                if before:
                    raise ValueError("stale_target")
                before = verified_installation(root, ident)
                verb = "install"
            self.verify(root, before)
            if verb != "remove":
                if build_id(root) != BUILD:
                    raise ValueError("x4_build")
                try:
                    regular(root/"lua51_64.dll")
                except FileNotFoundError:
                    raise ValueError("x4_abi") from None
            if verb not in ("install", "remove", "rollback") or not before and verb != "install":
                raise ValueError("invalid_argument")
            mod, dll = root/"extensions"/MOD, root/DLL
            saved = root / (".marvin-x4-" + uuid4().hex)
            stage = root / (".marvin-x4-" + uuid4().hex)
            previous = before.get("previous")
            after = {}
            if verb == "rollback":
                if not previous or not re.fullmatch(r"\.marvin-x4-[0-9a-f]{32}", previous["folder"]):
                    raise ValueError("invalid_argument")
                backup = root / previous["folder"]
                if contents(backup) != previous["hashes"] or previous["wire"] != 1:
                    raise ValueError("x4_conflict")
                files = {name:(backup/name).read_bytes() for name in previous["hashes"]}
                if previous.get("rekey"):
                    files["ui/pair.lua"] = payload(secrets.token_hex(32))["ui/pair.lua"]
                version = previous["version"]
            elif verb == "install":
                files = payload(secrets.token_hex(32))
                version = json.loads((BUNDLE/"manifest.json").read_text())["version"]
            authorize()
            if verb != "remove":
                stage.mkdir()
                (stage/"ui").mkdir()
                (stage/"md").mkdir()
                for name, data in files.items():
                    with (stage/name).open("xb") as file:
                        file.write(data)
                hashes = contents(stage)
                if hashes != {name:digest(data) for name,data in files.items()}:
                    raise ValueError("x4_bundle")
                cleanup.callback(discard_stage, stage, hashes)
                with stage.with_suffix(".dll").open("xb") as file:
                    file.write(files[DLL])
                after = dict(root=str(root), identity=ident, hashes=hashes, version=version,
                             wire=1, enabled=True, focus=binding.get("focus", {}))
                if self.testing and binding.get("test_source"):
                    after["test_source"] = binding["test_source"]
                if before:
                    after["previous"] = dict(folder=saved.name, hashes=before["hashes"],
                                             wire=before["wire"], version=before["version"], rekey=recovering)
            mod.parent.mkdir(exist_ok=True)
            with directory_lock(mod.parent):
                self.verify(root, before)
                closed()
                authorize()
                write_json(self.tx, dict(before=before, after=after, saved=saved.name, stage=stage.name))
                try:
                    if before:
                        mod.rename(saved)
                        dll.rename(saved.with_suffix(".dll"))
                    if after:
                        stage.with_suffix(".dll").rename(dll)
                        stage.rename(mod)
                    self.verify(root, after)
                    write_json(self.path, after)
                    self.tx.unlink()
                except Exception:
                    self.restore()
                    raise
            if before:
                saved.with_suffix(".dll").unlink(missing_ok=True)
                if not after and contents(saved) == before["hashes"]:
                    shutil.rmtree(saved)
            if previous and re.fullmatch(r"\.marvin-x4-[0-9a-f]{32}", previous["folder"]):
                backup = root / previous["folder"]
                if backup.exists() and contents(backup) == previous["hashes"]:
                    shutil.rmtree(backup)
