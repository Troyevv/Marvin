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
import threading
from zipfile import BadZipFile, ZipFile

from pydantic import Field, PositiveInt

from marvin.core.config import Model, atomic_write
from marvin.updates.feed import REPO, check_space, digest, github_proxy

from . import checklist

CI_STATUS = {"success": "пройден", "pending": "ожидает", "requested": "запрошен", "queued": "в очереди", "in_progress": "выполняется", "waiting": "ожидает",
             "failure": "ошибка", "cancelled": "отменена", "timed_out": "истекло время",
             "skipped": "пропущена", "action_required": "требуется действие"}

SHA = r"^[0-9a-f]{40}$"
PACKAGE = ".github/workflows/windows-package.yml"
GATE = ".github/workflows/runtime.yml"
ZIP_IDLE_SECONDS = 600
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
    expires: str | None = Field(default=None, exclude=True)

    @property
    def version(self):
        return self.name.split("-")[2]

    @property
    def release(self):
        return self.name.removeprefix("Marvin-v").split("-Windows-")[0]

    @property
    def attempt(self):
        return int(self.name.rsplit("-", 1)[1])

    @property
    def identity(self):
        return self.pr, self.head, self.revision, self.name.rsplit("-attempt-", 1)[0], self.checksum


class SelectionChanged(ValueError):
    pass


class GithubError(ValueError):
    """Only sanitized CLI status can be shown to the user."""


class Cancelled(Exception):
    pass


class Transfer:
    """One explicit preparation. Only report bytes written to the temporary ZIP."""
    def __init__(self, total, progress):
        self.total, self.progress = total, progress
        self.received = 0
        self.reported = 0
        self.cancelled = threading.Event()
        self.process = None

    def cancel(self):
        self.cancelled.set()
        process = self.process
        if process:
            try:
                process.kill()
            except OSError:
                pass

    def check(self):
        if self.cancelled.is_set():
            raise Cancelled()

    def write(self, block):
        self.check()
        if self.received + len(block) > self.total:
            raise ValueError("Размер ZIP превышает заявленный в Actions.")
        size = self.file.write(block)
        self.received += size
        if not self.reported or self.received == self.total or self.received - self.reported >= 256 * 1024:
            self.reported = self.received
            self.progress(self.received, self.total)
        return size


def receive_zip(child, transfer):
    """Bound silence, not total time. The same pipe is used for both Windows tokens."""
    activity = threading.Event()
    stalled = False

    def stop_if_idle():
        nonlocal stalled
        while activity.wait(ZIP_IDLE_SECONDS):
            activity.clear()
            if transfer.process is None:
                return
        stalled = True
        child.kill()

    transfer.process = child
    guard = threading.Thread(target=stop_if_idle)
    guard.start()
    try:
        transfer.check()
        # read1 returns available bytes even if the buffer is far from full.
        while block := child.stdout.read1(256 * 1024):
            activity.set()
            transfer.write(block)
        code = child.wait()
    except BaseException:
        child.kill()
        raise
    finally:
        transfer.process = None
        activity.set()
        guard.join()
    transfer.check()
    if stalled:
        raise GithubError("Загрузка прервана. От GitHub 10 минут не поступали данные. Проверьте сеть и прокси.")
    return subprocess.CompletedProcess([], code, None, b"")


def github(path, output=None):
    gh = shutil.which("gh.exe" if os.name == "nt" else "gh")
    if not gh:
        raise ValueError("Для доступа к Actions artifacts требуется GitHub CLI (gh).")
    from marvin.core.ordinary import elevated
    if elevated():
        raise PermissionError("ordinary_token_required")
    args = [gh, "api", "--hostname", "github.com", f"repos/{REPO}/{path}"]
    # gh uses Go's per-request proxy lookup, including on the signed redirect.
    # Preserve CLI authentication, but never let inherited exclusions bypass the route.
    proxy = github_proxy()
    env = {k: v for k, v in os.environ.items()
           if k.upper() not in {"HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "GH_HTTP_UNIX_SOCKET"}}
    if proxy:
        env.update(HTTP_PROXY=proxy, HTTPS_PROXY=proxy, ALL_PROXY=proxy)
    else:
        env["NO_PROXY"] = "*"
    if output is not None:
        output.check()
        process = subprocess.Popen(args, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        with process as child:
            result = receive_zip(child, output)
    else:
        result = subprocess.run(
            args, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    if result.returncode:
        # gh diagnostics may include authenticated download URLs.
        status = re.search(rb"HTTP (\d{3})", result.stderr)
        detail = f" (HTTP {status[1].decode()})" if status else ""
        raise GithubError(f"GitHub CLI не получил ответ{detail}. Проверьте сеть, прокси, вход gh и доступ к Actions.")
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


# Keep availability independent of the run conclusion. The ZIP can be published
# before the gate, or inherited when only unrelated jobs were rerun.
READ_ERRORS = (OSError, ValueError, subprocess.TimeoutExpired, KeyError, TypeError, AttributeError)
WAITING = {"queued", "waiting", "pending", "requested", "in_progress"}


def state(run):
    status = run.get("status")
    if status == "completed":
        return run.get("conclusion") if run.get("conclusion") in CI_STATUS else "unknown"
    return status if status in WAITING else "unknown"


def pr_state(pr):
    if pr.get("state") == "closed":
        return "merged" if pr.get("merged") or pr.get("merged_at") else "closed"
    if pr.get("state") == "open":
        return "draft" if pr.get("draft") else "open"
    return "unknown"


def official(pr):
    return ((pr.get("head") or {}).get("repo") or {}).get("full_name") == REPO


ACCEPTANCE = ".github/workflows/r18-acceptance.yml"
QUALIFIER = "portable / Acceptance Gate · PR Testing"
CONTROLS = (GATE, PACKAGE, ACCEPTANCE, "ci/installed_candidate.py", "ci/analysis-test-account.ps1",
            "ci/candidate.py", "packaging", "src/marvin/pr_testing", "src/marvin/updates",
            "src/marvin/ui/qml/PrTesting.qml", "src/marvin/_windows_launcher.py", ".gitattributes")


def trusted_tree(pr, build):
    # Compare the exact two immutable trees. Never take a candidate's own
    # statement about whether it changed the verifier as evidence.
    if (pr["number"] != build.pr or not official(pr) or pr["state"] != "open"
            or pr["head"]["sha"] != build.head or pr["merge_commit_sha"] != build.revision):
        raise ValueError("PR moved")
    base = pr["base"]
    if base["ref"] != "main" or base["repo"]["full_name"] != REPO or not re.fullmatch(SHA, base["sha"]):
        raise ValueError("Unknown base")
    merge = github(f"git/commits/{build.revision}")
    if merge["sha"] != build.revision or [p["sha"] for p in merge["parents"]] != [base["sha"], build.head]:
        raise ValueError("Stale merge")
    diff = github(f'compare/{base["sha"]}...{build.revision}')
    files = diff["files"]
    if not files or len(files) >= 300 or len(files) != pr["changed_files"]:
        raise ValueError("Incomplete diff")
    protected = []
    for item in files:
        name, previous = item["filename"], item.get("previous_filename", "")
        if not name or (item.get("status") == "renamed" and not previous):
            raise ValueError("Incomplete path")
        if any(path == p or path.startswith(p + "/") for path in (name, previous) for p in CONTROLS):
            if not re.fullmatch(SHA, item["sha"]) or item["status"] not in (
                    "added", "modified", "removed", "renamed", "copied", "changed"):
                raise ValueError("Incomplete protected change")
            protected.append((item["status"], previous, name, item["sha"]))
    return merge["tree"]["sha"], sorted(protected)


def admission(pr, run, build, row, jobs, assets):
    if (run["path"] != GATE or run["repository"]["full_name"] != REPO
            or run["head_branch"] != pr["head"]["ref"] or run["workflow_id"] != 438103892
            or not any(w["path"] == f"{REPO}/{ACCEPTANCE}@{build.revision}"
                       and w["sha"] == build.revision and w["ref"] == f"refs/pull/{build.pr}/merge"
                       for w in run["referenced_workflows"])):
        return "Не подтверждён источник проверки"
    checks = [j for j in jobs if j["name"] == QUALIFIER]
    if not checks:
        if state(run) in WAITING:
            return "Ожидается проверка Setup и возврата"
        return "Нет проверки Setup и возврата. Нужна новая сборка PR"
    check, = checks
    producer, = (j for j in jobs if j["name"] == "package / package")
    for job in (producer, check):
        if job["run_id"] != build.run or job["head_sha"] != build.head:
            return "Проверка относится к другой сборке"
        if state(job) != "success":
            return "Проверка комплекта · " + CI_STATUS.get(state(job), "нет результата")
    row["job"] = str(int(check["id"]))
    steps = [s["name"] for s in check["steps"] if s["conclusion"] == "success"]
    if f"PR {build.pr} {build.head} {build.revision} portable {build.artifact} {build.checksum[7:]}" not in steps:
        return "Не совпадают ревизия или SHA-256 Portable"
    proof, = (s for s in steps if s.startswith("Candidate "))
    match = re.fullmatch(r"Candidate ([1-9]\d*) ([a-f0-9]{64}) manifest [a-f0-9]{64} tree ([a-f0-9]{40}) run (\d+)/(\d+)", proof)
    if not match or int(match[4]) != build.run or not build.attempt <= int(match[5]) <= run["run_attempt"]:
        return "Не подтверждена попытка проверки"
    # A partial rerun may inherit a successful job, but must never reuse
    # evidence after a new package or a failed qualification.
    if int(match[5]) != run["run_attempt"]:
        prior, = (j for j in pages(f"actions/runs/{build.run}/attempts/{match[5]}/jobs", "jobs")
                  if j["name"] == QUALIFIER)
        if state(prior) != "success" or any(prior[k] != check[k] for k in ("started_at", "completed_at", "steps")):
            return "Устаревшая проверка"
    candidate, = (a for a in assets if a["name"] == f"candidate-v{build.release}-attempt-{build.attempt}")
    if str(candidate["id"]) != match[1] or candidate["digest"] != "sha256:" + match[2]:
        return "Изменился комплект установки"
    from datetime import UTC, datetime
    for asset in (candidate, next(a for a in assets if a["id"] == build.artifact)):
        origin = asset["workflow_run"]
        if (asset["expired"] is not False or datetime.fromisoformat(asset["expires_at"]) <= datetime.now(UTC)
                or origin["id"] != build.run or origin["head_sha"] != build.head
                or not re.fullmatch("sha256:[0-9a-f]{64}", asset["digest"])
                or not producer["started_at"] <= asset["created_at"] <= producer["completed_at"]
                or producer["completed_at"] > check["started_at"]):
            return "Архив просрочен или изменился"
    tree, protected = trusted_tree(pr, build)
    if tree != match[3]:
        return "Изменилось дерево слияния"
    if protected:
        # Only expose an offer after every other gate passed. No decision in
        # the catalogue, cached Build, PR body or acceptance history.
        base = pr["base"]["sha"]
        bound = [REPO, build.model_dump(), base, tree, protected, proof, check["id"]]
        fingerprint = hashlib.sha256(json.dumps(bound, sort_keys=True).encode()).hexdigest()
        paths = []
        for status, old, new, _ in protected:
            names = " → ".join(json.dumps(path, ensure_ascii=not path.isprintable())
                               for path in (old, new) if path)
            paths.append(f"{status}  {names}")
        row["ownerReview"] = dict(fingerprint=fingerprint, paths="\n".join(paths),
                                  artifact=str(build.artifact),
                                  url=f"https://github.com/{REPO}/compare/{base}...{build.revision}")
        return "Нужна независимая проверка защищённых изменений"
    return ""


def package_for(pr, run, revision, jobs, assets):
    number = run["run_number"]
    pattern = re.compile(rf"Marvin-v[0-9.]+-acceptance\.{number}-Windows-x64-attempt-([1-9][0-9]*)")
    candidates = []
    for item in assets:
        match = pattern.fullmatch(item["name"])
        if match and int(match[1]) <= run["run_attempt"]:
            candidates.append((int(match[1]), item))
    attempt = max((a for a, _ in candidates), default=0)
    latest = [item for a, item in candidates if a == attempt]
    if len(latest) > 1:
        return "unknown", None
    item = latest[0] if latest else None
    # GitHub may renumber an inherited packaging job to the latest attempt.
    # Its original execution interval still identifies which archive it made.
    if not item or attempt != run["run_attempt"] or state(run) != "success":
        job = next((j for j in jobs
                    if j["name"] in ("package / package", "package")), None)
        if job:
            if job.get("run_id", run["id"]) != run["id"] or job.get("head_sha", run["head_sha"]) != run["head_sha"]:
                return "unknown", None
            result = state(job)
            if result in WAITING:
                return "waiting", None
            if result in {"failure", "timed_out"}:
                return "failed", None
            if result == "skipped":
                return "missing", None
            if result != "success":
                return "unknown", None
            if item and attempt < run["run_attempt"] and not (
                job.get("started_at") and job.get("completed_at")
                and job["started_at"] <= item["created_at"] <= job["completed_at"]
            ):
                return "missing", None
        elif state(run) in WAITING and not item:
            return "waiting", None
        elif state(run) != "success" or item:
            return "unknown", None
    if not item:
        return "missing", None
    if item.get("expired") is True:
        return "expired", None
    source = item.get("workflow_run") or {}
    if (item.get("expired") is not False or source.get("id", run["id"]) != run["id"]
            or source.get("head_sha", run["head_sha"]) != run["head_sha"]):
        return "unknown", None
    try:
        build = Build(pr=pr["number"], title=pr["title"], head=run["head_sha"],
                      merge=revision if run["path"] == GATE else None, revision=revision,
                      run=run["id"], artifact=item["id"], checksum=item.get("digest"),
                      size=item["size_in_bytes"], name=item["name"], date=item["created_at"], expires=item.get("expires_at"))
    except ValueError:
        return "invalid", None
    return "ready", build


def selection(pr):
    head = pr["head"]["sha"]
    number = pr["number"]
    row = dict(pr=number, title=pr["title"], head=head, merge=None, currentMerge=pr.get("merge_commit_sha"),
               branch=pr["head"].get("ref"), prState=pr_state(pr), ci="unknown", package="unknown",
               freshness="unknown", acceptance="unreviewed", build=None, cached=False, ready=False,
               canLaunch=False, reason="Нет запуска PR с подтверждённой ревизией")
    if not official(pr) or not isinstance(head, str) or not re.fullmatch(SHA, head):
        return row
    runs = {}
    try:
        for run in pages(f"actions/runs?event=pull_request&head_sha={head}", "workflow_runs"):
            path = run["path"]
            if (path in (PACKAGE, GATE) and run["event"] == "pull_request" and run["head_sha"] == head
                    and (run.get("head_repository") or {}).get("full_name") == REPO
                    and any(p["number"] == number and p["head"]["sha"] == head for p in run["pull_requests"])
                    and (path not in runs or run["id"] > runs[path]["id"])):
                runs[path] = run
        gate = runs.get(GATE)
        if not gate:
            return row
        ci = state(gate)
        row.update(ci=ci, run=gate["id"], attempt=gate["run_attempt"], updated=gate.get("updated_at"))
        workflows = [wf for wf in gate.get("referenced_workflows") or []
                     if wf["path"].startswith(f"{REPO}/{PACKAGE}@")]
        if workflows:
            wf = workflows[0]
            revision = wf.get("sha") or ""
            if (len(workflows) != 1 or wf.get("ref") != f"refs/pull/{number}/merge"
                    or not re.fullmatch(SHA, revision) or not wf["path"].endswith("@" + revision)):
                row["reason"] = "Не удалось подтвердить ревизию упаковки"
                return row
            run = gate
            row["merge"] = revision
        else:
            # Older PRs used a separate head workflow.
            run = runs.get(PACKAGE)
            revision = head
        if run:
            row.update(packageRun=run["id"], packageAttempt=run["run_attempt"])
            assets = list(pages(f'actions/runs/{run["id"]}/artifacts', "artifacts"))
            jobs = list(pages(f'actions/runs/{run["id"]}/jobs?filter=latest', "jobs"))
            package, build = package_for(pr, run, revision, jobs, assets)
            merge_job = next((j for j in jobs if j["name"] == "PR gate"), None)
            row["mergeStatus"] = CI_STATUS.get(state(merge_job) if merge_job else ci, "нет результата")
        else:
            package, build = ("waiting" if ci in WAITING else "missing"), None
    except READ_ERRORS:
        row["reason"] = "Данные Actions недоступны. Обновите список."
        return row

    row["package"] = package
    row["reason"] = {
        "failed": "сбой упаковки", "missing": "ZIP недоступен", "expired": "срок хранения ZIP истёк",
        "invalid": "неверные данные ZIP или SHA-256", "unknown": "сборка не подтверждена",
        "ready": "ZIP готов", "waiting": "ожидание сборки"
    }[package]
    if not build:
        if package in {"failed", "missing", "expired"}:
            row["freshness"] = "none"
        return row
    freshness = "current"
    if build.merge and build.merge != row["currentMerge"]:
        freshness = "previous" if row["currentMerge"] else "unknown"
        row["reason"] += " · " + ("прежняя ревизия" if row["currentMerge"] else "актуальность не подтверждена")
    ready = False
    if ci not in WAITING | {"failure", "success", "timed_out"}:
        row["reason"] = "Нет актуального запуска"
    elif not build.merge:
        row["reason"] = "Нужна новая проверка объединённой ревизии"
    elif freshness == "current" and row["prState"] in ("open", "draft"):
        try:
            reason = admission(github(f"pulls/{number}"), run, build, row, jobs, assets)
            ready = not reason
            row["reason"] = reason or "Подтверждён · ZIP готов"
        except (StopIteration, *READ_ERRORS):
            row["reason"] = "Свидетельство допуска неполно или недоступно"
    row.update(build=build.model_dump(), artifactAttempt=build.attempt, expires=build.expires,
               freshness=freshness, ready=ready, canLaunch=ready)
    return row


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


def cached_row(build, pr=None):
    status = pr_state(pr or {})
    previous = pr and (pr["head"]["sha"] != build.head or
                       build.merge and pr.get("merge_commit_sha") and pr["merge_commit_sha"] != build.merge)
    label = {"closed": "PR закрыт", "merged": "PR слит", "unknown": "Статус PR неизвестен"}.get(status, "Локальный архив")
    return dict(pr=build.pr, title=build.title, head=build.head, merge=build.merge, cached=True,
                build=build.model_dump(), prState=status, ci="unknown", package="cached",
                acceptance="unreviewed", freshness="previous" if previous else "unknown",
                artifactAttempt=build.attempt, canLaunch=False, ready=False,
                reason=label + (" · прежняя ревизия" if previous else " · актуальность не подтверждена"))


def catalog(root):
    saved = cached_builds(root)
    rows = []
    try:
        opened = list(pages("pulls?state=open"))
    except READ_ERRORS:
        if not saved:
            raise ValueError("GitHub недоступен. Проверьте подключение и вход gh.") from None
        return [cached_row(build) for build in saved]
    by_pr = {}
    for build in saved:
        by_pr.setdefault(build.pr, {})[build.identity] = build
    for pr in opened:
        if not official(pr):
            continue
        row = selection(pr)
        row["checklist"] = checklist.items(pr.get("body"))
        local = by_pr.pop(pr["number"], {})
        if row["build"]:
            match = local.pop(Build.model_validate(row["build"]).identity, None)
            if match:
                row["cached"] = True
                row["package"] = "cached"
                row["reason"] = row["reason"].replace("ZIP готов", "ZIP в кеше")
        rows.append(row)
        rows.extend(cached_row(item, pr) for item in local.values())
    # Pagination, a missing PR or a failed lookup never prove closure.
    for number, local in by_pr.items():
        try:
            pr = github(f"pulls/{number}")
            if pr["number"] != number or not official(pr):
                pr = None
        except READ_ERRORS:
            pr = None
        rows.extend(cached_row(item, pr) for item in local.values())
    return rows


def recheck(build, approval=None):
    pr = github(f"pulls/{build.pr}")
    if pr["number"] != build.pr or not official(pr):
        raise SelectionChanged("Не удалось подтвердить источник PR. Обновите список.")
    current = selection(pr)
    review = current.get("ownerReview")
    if approval is not None:
        from .session import require_owner_panel
        require_owner_panel()
        if not review or approval != review["fingerprint"]:
            raise SelectionChanged("Подтверждение утратило силу. Обновите список и заново сверьте изменения.")
    elif not current["ready"]:
        raise SelectionChanged("Готовность сборки не подтверждена. Обновите список.")
    if Build.model_validate(current["build"]) != build:
        raise SelectionChanged("Сборка изменилась или её готовность не подтверждена. Обновите список.")

    return checklist.items(pr.get("body"))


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


def copy_stream(source, destination, transfer, payload=None):
    while block := source.read(1024**2):
        if transfer:
            transfer.check()
        destination.write(block)
        if payload is not None:
            payload.update(block)


def unpack(build, cached, target, transfer=None):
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
            copy_stream(source, nested, transfer)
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
                # Canonical stream: UTF-8 relative path and raw file bytes, each
                # framed by an unsigned 64-bit big-endian length. No ZIP metadata.
                payload = hashlib.sha256()
                for entry in sorted(entries, key=lambda member: member.filename):
                    if transfer:
                        transfer.check()
                    dest = target / entry.filename
                    if entry.is_dir():
                        dest.mkdir(parents=True, exist_ok=True)
                    else:
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        with bundle.open(entry) as source, dest.open("xb") as out:
                            name = entry.filename.encode("utf-8")
                            payload.update(len(name).to_bytes(8, "big") + name)
                            payload.update(entry.file_size.to_bytes(8, "big"))
                            copy_stream(source, out, transfer, payload)
                return payload.hexdigest()


def payload_digest(directory):
    # Rebuild the same framed stream used during extraction, including extra files.
    payload = hashlib.sha256()
    for path in sorted(directory.rglob("*"), key=lambda p: p.relative_to(directory).as_posix()):
        if path.is_symlink() or path.is_junction():
            raise SelectionChanged("Недопустимая ссылка в Portable")
        if not path.is_dir():
            name = path.relative_to(directory).as_posix().encode()
            payload.update(len(name).to_bytes(8, "big") + name)
            payload.update(path.stat().st_size.to_bytes(8, "big"))
            with path.open("rb") as stream:
                while data := stream.read(1024 * 1024):
                    payload.update(data)
    return payload.hexdigest()


def prepare(build, root, target, notify, *, cached_only=False, transfer=None):
    directory = root / "cache" / build.revision
    directory.mkdir(parents=True, exist_ok=True)
    cached = directory / (build.checksum[7:] + ".zip")
    if not cached.exists() or cached.stat().st_size != build.size or "sha256:" + digest(cached) != build.checksum:
        if cached_only:
            raise ValueError("Архив в кеше недоступен или не прошёл проверку SHA-256. Обновите список.")
        notify("Скачивание Portable ZIP из GitHub Actions")
        check_space(directory, build.size)
        with tempfile.NamedTemporaryFile(dir=directory, delete=False) as out:
            temp = Path(out.name)
        try:
            with temp.open("wb") as out:
                download = transfer or Transfer(build.size, lambda *_: None)
                download.file = out
                github(f"actions/artifacts/{build.artifact}/zip", download)
            if transfer:
                transfer.check()
            notify("Проверка SHA-256 архива")
            if temp.stat().st_size != build.size or "sha256:" + digest(temp) != build.checksum:
                raise ValueError("Скачанный артефакт не прошёл проверку SHA-256")
            if transfer:
                transfer.check()
            os.replace(temp, cached)
        finally:
            temp.unlink(missing_ok=True)
    if transfer:
        transfer.check()
    notify("Проверка ревизии и распаковка Portable ZIP")
    try:
        payload = unpack(build, cached, target, transfer)
    except (BadZipFile, KeyError, UnicodeDecodeError) as exc:
        raise ValueError("Portable ZIP повреждён или не содержит файлов выбранной сборки") from exc
    atomic_write(cached.with_suffix(".json"), build.model_dump_json().encode())
    return payload
