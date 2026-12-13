"""Read immutable acceptance artifacts from the official pull-request workflows."""
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import stat
import subprocess
import tempfile
from zipfile import BadZipFile, ZipFile

from pydantic import Field, PositiveInt

from marvin.core.config import Model, atomic_write
from marvin.updates.feed import REPO, check_space, digest

CI_STATUS = {"queued": "в очереди", "in_progress": "выполняется", "waiting": "ожидает",
             "failure": "ошибка", "cancelled": "отменена", "timed_out": "истекло время",
             "skipped": "пропущена", "action_required": "требуется действие"}

SHA = r"^[0-9a-f]{40}$"
PACKAGE = ".github/workflows/windows-package.yml"
GATE = ".github/workflows/runtime.yml"
MAX_ARCHIVE = 2 * 1024**3
MAX_UNPACKED = 5 * 1024**3


class Build(Model):
    pr: PositiveInt
    title: str
    head: str = Field(pattern=SHA)
    merge: str | None = Field(pattern=SHA)
    revision: str = Field(pattern=SHA)
    run: PositiveInt
    artifact: PositiveInt
    checksum: str = Field(pattern=r"^sha256:[a-f0-9]{64}$")
    size: int = Field(gt=0, le=MAX_ARCHIVE)
    name: str = Field(pattern=r"^Marvin-v[0-9.]+-acceptance\.[0-9]+-Windows-x64-attempt-[0-9]+$")
    date: str


def github(path, output=None):
    gh = shutil.which("gh.exe" if os.name == "nt" else "gh")
    if not gh:
        raise ValueError("Для доступа к Actions artifacts требуется GitHub CLI (gh).")
    from marvin.core.ordinary import OrdinaryChild, elevated
    args = [gh, "api", "--hostname", "github.com", f"repos/{REPO}/{path}"]
    timeout = 600 if output else 30
    if elevated():
        result = OrdinaryChild(args, None, Path(gh).parent).capture(timeout, output)
    else:
        result = subprocess.run(
            args, stdin=subprocess.DEVNULL, stdout=output or subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    if result.returncode:
        # gh diagnostics may include authenticated download URLs.
        status = re.search(rb"HTTP (\d{3})", result.stderr)
        detail = f" (HTTP {status[1].decode()})" if status else ""
        raise ValueError(f"GitHub CLI не получил ответ{detail}. Проверьте сеть, вход gh и доступ к Actions.")
    if output is None:
        return json.loads(result.stdout)


def pages(path, key=None):
    for page in range(1, 1001):
        separator = "&" if "?" in path else "?"
        result = github(f"{path}{separator}per_page=100&page={page}")
        rows = result[key] if key else result
        yield from rows
        if len(rows) < 100:
            break


def selection(pr):
    head = pr["head"]["sha"]
    merge = pr.get("merge_commit_sha")
    number = pr["number"]
    runs = {}
    for run in pages(f"actions/runs?event=pull_request&head_sha={head}", "workflow_runs"):
        path = run["path"]
        if path not in (PACKAGE, GATE) or path in runs:
            continue
        if (run["head_sha"] == head and (run.get("head_repository") or {}).get("full_name") == REPO
                and any(p["number"] == number and p["head"]["sha"] == head for p in run["pull_requests"])):
            runs[path] = run
    gate = runs.get(GATE)
    if not gate:
        return None, "Нет запуска PR с подтверждённой ревизией"
    # The consolidated gate builds github.sha. Use the merge actually tested,
    # even if GitHub has since regenerated refs/pull/N/merge against a new base.
    built_merge = next((wf.get("sha") for wf in gate.get("referenced_workflows", [])
                        if wf["path"].startswith(f"{REPO}/{PACKAGE}@")
                        and wf.get("ref") == f"refs/pull/{number}/merge"), None)
    run = gate if built_merge else runs.get(PACKAGE)
    for check in (gate, run):
        if check and check["conclusion"] != "success":
            state = CI_STATUS.get(check["conclusion"] or check["status"], "не пройдена")
            return None, f'{check["name"]} · {state}'
    if not run:
        return None, "Эта проверка не собирала Portable ZIP"
    revision = built_merge or head
    if not re.fullmatch(SHA, revision):
        return None, "Не удалось определить проверенную ревизию"
    pattern = re.compile(rf"^Marvin-v[0-9.]+-acceptance\.{run['run_number']}-Windows-x64-attempt-([1-9][0-9]*)$")
    # A successful partial rerun inherits artifacts from unchanged jobs of
    # the same run. The digest and embedded revision are checked before use.
    available = {}
    expired = False
    for item in pages(f'actions/runs/{run["id"]}/artifacts', "artifacts"):
        match = pattern.fullmatch(item["name"])
        if match and (attempt := int(match[1])) <= run["run_attempt"]:
            if item["expired"] or not item.get("digest"):
                expired = True
            else:
                available[attempt] = item
    if not available:
        return None, ("Истёк срок хранения или отсутствует SHA-256" if expired
                      else "Эта проверка не опубликовала Portable ZIP")
    item = available[max(available)]
    return Build(pr=number, title=pr["title"], head=head, merge=built_merge or merge, revision=revision,
                 run=run["id"], artifact=item["id"], checksum=item["digest"], size=item["size_in_bytes"],
                 name=item["name"], date=item["created_at"]), ""


def cached_builds(root):
    builds = []
    for path in (root / "cache").glob("*/*.json"):
        try:
            build = Build.model_validate_json(path.read_bytes())
            archive = root / "cache" / build.revision / (build.checksum[7:] + ".zip")
            if path == archive.with_suffix(".json") and archive.stat().st_size == build.size:
                builds.append(build)
        except (OSError, ValueError):
            continue
    return sorted(builds, key=lambda item: item.date, reverse=True)


def cached_row(build, reason):
    return dict(pr=build.pr, title=build.title, head=build.head, merge=build.merge,
                reason=reason, cached=True, build=build.model_dump())


def catalog(root):
    saved = cached_builds(root)
    rows = []
    try:
        for pr in pages("pulls?state=open"):
            if (pr["head"].get("repo") or {}).get("full_name") != REPO:
                continue
            build, reason = selection(pr)
            rows.append(dict(pr=pr["number"], title=pr["title"], head=pr["head"]["sha"],
                             merge=build.merge if build else pr.get("merge_commit_sha"), reason=reason,
                             build=build.model_dump() if build else None))
            rows.extend(cached_row(item, "Сохранённая сборка") for item in saved
                        if item.pr == pr["number"] and (not build or item.artifact != build.artifact))
    except (OSError, ValueError, subprocess.TimeoutExpired):
        if not saved:
            raise
        return [cached_row(item, "GitHub недоступен · ранее проверенная сборка") for item in saved]
    return rows


def safe_members(archive):
    entries = archive.infolist()
    if len(entries) > 100_000 or sum(e.file_size for e in entries) > MAX_UNPACKED:
        raise ValueError("Превышен размер распакованного Portable ZIP")
    names = set()
    for entry in entries:
        parts = entry.orig_filename.rstrip("/").split("/")
        if (any(p in ("", ".", "..") or re.search(r'[<>:"\\|?*\x00-\x1f]', p)
                or p.endswith((" ", ".")) or PureWindowsPath(p).is_reserved() for p in parts)
                or stat.S_ISLNK(entry.external_attr >> 16) or entry.filename.casefold() in names):
            raise ValueError("Недопустимый путь в Portable ZIP")
        names.add(entry.filename.casefold())
    return entries


def unpack(build, cached, target):
    """Extract only into a new private directory. Verify both nested archives."""
    if cached.stat().st_size != build.size or "sha256:" + digest(cached) != build.checksum:
        raise ValueError("SHA-256 артефакта не совпадает с GitHub Actions")
    filename = build.name.rsplit("-attempt-", 1)[0] + ".zip"
    with ZipFile(cached) as outer:
        entries = safe_members(outer)
        if ({e.filename for e in entries} != {filename, "REVISION.txt", "SHA256SUMS.txt"}
                or outer.getinfo("SHA256SUMS.txt").file_size > 1024 or outer.getinfo("REVISION.txt").file_size > 128):
            raise ValueError("Неверный состав артефакта")
        revision = outer.read("REVISION.txt")
        if revision.decode("ascii").strip() != build.revision:
            raise ValueError("Собранная ревизия не совпадает с выбранной")
        check_space(target.parent, outer.getinfo(filename).file_size)
        with tempfile.TemporaryFile(dir=target.parent) as nested, outer.open(filename) as source:
            shutil.copyfileobj(source, nested, 1024**2)
            nested.seek(0)
            expected = [f"{hashlib.file_digest(nested, 'sha256').hexdigest()}  {filename}",
                        f"{hashlib.sha256(revision).hexdigest()}  REVISION.txt"]
            if outer.read("SHA256SUMS.txt").decode("ascii").splitlines() != expected:
                raise ValueError("Контрольные суммы Portable ZIP не совпадают")
            with ZipFile(nested) as bundle:
                entries = safe_members(bundle)
                if (bundle.getinfo("REVISION.txt").file_size > 128 or bundle.read("REVISION.txt") != revision
                        or bundle.getinfo("Marvin.exe").file_size == 0):
                    raise ValueError("Неверная ревизия или отсутствует Marvin.exe")
                check_space(target.parent, sum(e.file_size for e in entries))
                target.mkdir()
                bundle.extractall(target, entries)


def prepare(build, root, target, notify):
    directory = root / "cache" / build.revision
    directory.mkdir(parents=True, exist_ok=True)
    cached = directory / (build.checksum[7:] + ".zip")
    if not cached.exists() or cached.stat().st_size != build.size or "sha256:" + digest(cached) != build.checksum:
        notify("Скачивание Portable ZIP из GitHub Actions")
        check_space(directory, build.size)
        with tempfile.NamedTemporaryFile(dir=directory, delete=False) as out:
            temp = Path(out.name)
        try:
            with temp.open("wb") as out:
                github(f"actions/artifacts/{build.artifact}/zip", out)
            if temp.stat().st_size != build.size or "sha256:" + digest(temp) != build.checksum:
                raise ValueError("Скачанный артефакт не прошёл проверку SHA-256")
            os.replace(temp, cached)
        finally:
            temp.unlink(missing_ok=True)
    notify("Проверка и распаковка Portable ZIP")
    try:
        unpack(build, cached, target)
    except (BadZipFile, KeyError, UnicodeDecodeError) as exc:
        raise ValueError("Portable ZIP повреждён или не содержит файлов выбранной сборки") from exc
    atomic_write(cached.with_suffix(".json"), build.model_dump_json().encode())
