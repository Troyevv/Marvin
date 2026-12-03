"""Validate the PR's author-owned metadata without installing the application."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from marvin import release_notes as notes


def check(pr):
    base, head = (pr[k]["sha"] for k in ("base", "head"))
    changed = subprocess.check_output(["git", "diff", "--name-only", "-z", f"{base}...{head}", "--", "changes"])
    paths = {Path(p.decode()) for p in changed.split(b"\0") if p}
    added = []
    for path in sorted(Path("changes").rglob("*")):
        if path.is_dir():
            continue
        if path.is_symlink() or path.suffix != ".json" or path.stat().st_size > 8192:
            raise ValueError(f"{path}: ожидается небольшой обычный JSON-файл")
        item = notes.fragment(notes.decode(path.read_bytes()))
        component, slug = item["id"].split(".")
        if component not in notes.COMPONENTS or path != Path("changes", component, slug + ".json"):
            raise ValueError(f"{path}: путь, ID и компонент должны совпадать")
        if path in paths:
            if item["pr"] != pr["number"]:
                raise ValueError(f"{path}: проверьте номер PR")
            added.append(path)
    internal = re.search(r"^Без пользовательских изменений\s*[—:-]\s*(\S[^\r\n]*)$", pr.get("body") or "", re.M)
    if bool(added) == bool(internal):
        raise ValueError("Добавьте пользовательские фрагменты или укажите «Без пользовательских изменений — причина»")


if __name__ == "__main__":
    check(json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())["pull_request"])
