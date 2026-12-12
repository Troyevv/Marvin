"""Validate the PR's author-owned metadata without installing the application."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from marvin import release_notes as notes


def validated_fragments():
    fragments = {}
    for path in sorted(Path("changes").rglob("*")):
        if path.is_dir():
            continue
        if path.is_symlink() or path.suffix != ".json" or path.stat().st_size > 8192:
            raise ValueError(f"{path}: ожидается небольшой обычный JSON-файл")
        item = notes.fragment(notes.decode(path.read_bytes()))
        component, slug = item["id"].split(".")
        if component not in notes.COMPONENTS or path != Path("changes", component, slug + ".json"):
            raise ValueError(f"{path}: путь, ID и компонент должны совпадать")
        fragments[path] = item
    return fragments


def check(pr, tested_merge):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ci"))
    from pr_base import tested_base
    base = tested_base(pr, tested_merge)
    changed = subprocess.check_output(["git", "diff", "--name-only", "-z", base, tested_merge, "--", "changes"])
    paths = {Path(os.fsdecode(p)) for p in changed.split(b"\0") if p}
    added = []
    for path, item in validated_fragments().items():
        if path in paths:
            if item["pr"] != pr["number"]:
                raise ValueError(f"{path}: проверьте номер PR")
            added.append(path)
    internal = re.search(r"^Без пользовательских изменений\s*[—:-]\s*(\S[^\r\n]*)$", pr.get("body") or "", re.M)
    if bool(added) == bool(internal):
        raise ValueError("Добавьте пользовательские фрагменты или укажите «Без пользовательских изменений — причина»")
    return base


if __name__ == "__main__":
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())
    if "pull_request" in event:
        base = check(event["pull_request"], os.environ.get("TESTED_MERGE"))
        with open(os.environ["GITHUB_OUTPUT"], "a") as output:
            print("tested_base=" + base, file=output)
    else:
        validated_fragments()
