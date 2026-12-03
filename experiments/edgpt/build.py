"""Build the measured portable archive from a clean uv CPython prefix and locked wheels."""
import ast
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
DEPS = {"pydantic", "pydantic-core", "pysqlite3", "psutil", "annotated-types",
        "typing-extensions", "typing-inspection"}


def build(prefix, output):
    output.mkdir(parents=True, exist_ok=True)
    stage = output / "stage"
    runtime = stage / "runtime"
    shutil.copytree(prefix.resolve(), runtime, ignore=shutil.ignore_patterns("__pycache__"))
    exe = runtime / ("python.exe" if os.name == "nt" else "bin/python3.12")
    package = stage / "lib"
    lock = tomllib.loads((REPO / "uv.lock").read_text())
    requirements = output / "requirements.txt"
    requirements.write_text("\n".join(
        f"{p['name']}=={p['version']} " + " ".join("--hash=" + w["hash"] for w in p["wheels"])
        for p in lock["package"] if p["name"] in DEPS
    ))
    subprocess.run(["uv", "pip", "install", "--python", str(exe), "--target", str(package),
                    "--no-deps", "--only-binary=:all:", "--require-hashes", "-r", str(requirements)], check=True)
    src = REPO / "src/marvin"
    app = package / "marvin"
    shutil.copytree(src / "edgpt", app / "edgpt", ignore=shutil.ignore_patterns("__pycache__"))
    core = app / "core"
    core.mkdir()
    for name in ("config", "models", "storage", "contract", "observations", "__init__"):
        shutil.copyfile(src / "core" / (name + ".py"), core / (name + ".py"))
    shutil.copyfile(src / "__init__.py", app / "__init__.py")
    # Keep the original module lifecycle and event bus; omit unrelated provider imports.
    source = (src / "core/modules.py").read_text("utf-8")
    classes = [ast.get_source_segment(source, node) for node in ast.parse(source).body
               if isinstance(node, ast.ClassDef) and node.name in {"Module", "EventBus"}]
    (core / "modules.py").write_text("from __future__ import annotations\nimport asyncio\n" +
                                      "\n\n".join(classes), encoding="utf-8")
    (core / "catalog.py").write_text("from .contract import Catalog\nfrom marvin.edgpt.descriptor import DESCRIPTOR\nCATALOG = Catalog([DESCRIPTOR])\n")
    shutil.copyfile(HERE / "actor.py", stage / "actor.py")
    ui = stage / "ui"
    ui.mkdir()
    for name in ("GameplayCard.qml", "GameplayDial.qml"):
        source = (src / "ui/qml" / name).read_text("utf-8")
        (ui / name).write_text(source.replace('import "."', 'import "."\nimport Marvin.PilotUi 1.0'), encoding="utf-8")
    shutil.copyfile(REPO / "LICENSE", stage / "LICENSE")
    (stage / "module.json").write_text(json.dumps({"id": "edgpt", "experimental": True,
        "worker": "actor.py", "ui": "ui/GameplayCard.qml", "python": str(exe.relative_to(stage).as_posix())}))
    archive = output / "edgpt-pilot.mvmod"
    groups = {}
    with zipfile.ZipFile(archive, "x", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for path in sorted(stage.rglob("*")):
            if path.is_file():
                relative = path.relative_to(stage)
                z.write(path, relative.as_posix())
                group = relative.parts[0]
                groups[group] = groups.get(group, 0) + path.stat().st_size
    install = output / "installed"
    with zipfile.ZipFile(archive) as z:
        z.extractall(install)
        if os.name != "nt":
            for item in z.infolist():
                (install / item.filename).chmod(stat.S_IMODE(item.external_attr >> 16))
    with archive.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    (output / "package.json").write_text(json.dumps({"zip_bytes": archive.stat().st_size,
        "installed_bytes": sum(groups.values()), "groups_bytes": groups, "sha256": digest}, indent=2))


if __name__ == "__main__":
    build(Path(sys.argv[1]), Path(sys.argv[2]).resolve())
