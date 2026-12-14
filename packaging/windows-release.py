"""Plan and publish verified Windows releases from merged main PRs."""

import argparse
import base64
from datetime import datetime, timezone
import hashlib
import json
import os
import re
import subprocess
import sys
import tomllib
from collections import defaultdict
from pathlib import Path, PurePosixPath
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from marvin import release_notes as notes

SHA = re.compile(r"[0-9a-f]{40}")
BASE_VERSION = re.compile(r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}")
RELEASE_VERSION = re.compile(r"v" + BASE_VERSION.pattern + r"(?:-preview\.[1-9][0-9]*)?")
CI_PACKAGING = {
    "packaging/windows-acceptance.ps1",
    "packaging/windows-smoke.py",
    "packaging/windows-release.py",
}
DEPENDENCIES = {"pyproject.toml", "uv.lock"}
def command(*args, missing_ok=False):
    result = subprocess.run(args, capture_output=True, encoding="utf-8", check=False)
    if result.returncode:
        if missing_ok and re.search(r"\(HTTP 404\)", result.stderr):
            return None
        raise RuntimeError(f"{args[0]} {args[1]} failed: {result.stderr.strip()}")
    return result.stdout


def api(endpoint, *args, missing_ok=False):
    result = command("gh", "api", endpoint, *args, missing_ok=missing_ok)
    return json.loads(result) if result else None


def api_items(endpoint):
    rows = command("gh", "api", endpoint, "--paginate", "--jq", ".[]")
    return [json.loads(line) for line in rows.split("\n") if line]


def project_at(revision):
    return tomllib.loads(command("git", "show", f"{revision}:pyproject.toml"))


def supplied_paths(project):
    wheel = project.get("tool", {}).get("hatch", {}).get("build", {}).get("targets", {}).get("wheel", {})
    return set(wheel.get("force-include", {}))


def change_kind(name, included):
    if any(name == path or name.startswith(path + "/") for path in included):
        return "resources"
    path = PurePosixPath(name)
    if path.suffix.lower() in {".md", ".markdown", ".mdx", ".rst", ".adoc"}:
        return None
    if name in DEPENDENCIES or (len(path.parts) == 1 and path.match("requirements*.txt")):
        return "dependencies"
    if name == "LICENSE" or (path.parts[0] in {"native", "packaging"} and name not in CI_PACKAGING):
        return "packaging"
    if path.parts[0] in {"migrations", "src"}:
        return path.parts[0]
    if path.parts[0] in {"assets", "resources"}:
        return "resources"
    return None


def functional_changes(files, included):
    changes = defaultdict(set)
    for file in files:
        for key in ("filename", "previous_filename"):
            if key in file:
                name = file[key]
                if kind := change_kind(name, included):
                    changes[kind].add(name)
    return changes


def fragments_at(revision):
    for path in command("git", "ls-tree", "-r", "--name-only", revision, "--", "changes").splitlines():
        item = notes.fragment(notes.decode(command("git", "show", f"{revision}:{path}").encode()))
        component, slug = item["id"].split(".")
        notes.require(path == f"changes/{component}/{slug}.json" and component in notes.COMPONENTS)
        yield item


def compose(repo, number, revision, version, path):
    releases = api_items(f"repos/{repo}/releases?per_page=100")
    existing = [r for r in releases if not r["draft"] and r["tag_name"] == version]
    if existing:
        ensure_tag(repo, version, revision, False)
        return False
    ancestors = set(command("git", "rev-list", "--first-parent", revision).splitlines())
    history, structured = {}, []
    dates = {version: datetime.now(timezone.utc).date().isoformat()}
    for row in releases:
        tag = row["tag_name"]
        if row["draft"] or not RELEASE_VERSION.fullmatch(tag):
            continue
        marker = re.match(r"<!-- marvin-windows-release ([0-9a-f]{40}) -->", row["body"] or "")
        asset = next((a for a in row["assets"] if a["name"] == notes.ASSET), None)
        if not marker or marker[1] not in ancestors:
            if asset:
                raise ValueError("A later revision already owns published fragments")
            continue
        dates[tag] = row["published_at"][:10]
        if asset:
            algorithm, digest = asset["digest"].split(":")
            notes.require(algorithm == "sha256" and notes.HASH.fullmatch(digest))
            structured.append((row["published_at"], row["id"], tag))
            history[tag] = digest
        else:
            history[tag] = None
    previous = None
    if structured:
        _, _, tag = max(structured)
        raw = command("gh", "release", "download", tag, "--repo", repo, "--pattern", notes.ASSET, "--output", "-").encode()
        notes.require(notes.checksum(raw) == history[tag])
        previous = notes.document(notes.decode(raw), "marvin", tag)
        notes.require(all(history.get(v) == h and v in history for v, h in previous["history"].items()))
        notes.require(set(v for _, _, v in structured) == {tag} | {v for v,h in previous["history"].items() if h})
    doc = notes.assemble("marvin", version, revision, fragments_at(revision), history, previous, dates)
    path.with_name(notes.ASSET).write_bytes(notes.encode(doc))
    path.write_text(release_notes(number, repo, revision, doc), encoding="utf-8")
    return True


def release_notes(number, repo, revision, doc):
    link = f"https://github.com/{repo}/pull/{number}"
    commit = f"https://github.com/{repo}/commit/{revision}"
    lines = [f"<!-- marvin-windows-release {revision} -->", "", "## Изменения", *notes.markdown(doc)]
    if "-preview." not in doc["version"]:
        # Give Stable readers the original Preview notes without republishing fragments.
        stable = max((v for v in doc["history"] if "-preview." not in v), key=notes.version_key, default=None)
        origins = {doc["owners"][i][0] for i in doc["active"]}
        for v in sorted(origins, key=notes.version_key):
            if "-preview." in v and (not stable or notes.version_key(v) > notes.version_key(stable)):
                lines.append(f"- [Изменения из {v}](https://github.com/{repo}/releases/tag/{v})")
    if len(lines) == 3:
        lines.extend(["", "Новых пользовательских изменений для этого выпуска нет."])
    lines.extend([
        "",
        f"Изменения вошли с [PR #{number}]({link}).",
        f"Коммит сборки [{revision}]({commit}).",
        "",
        "## Запуск и ограничения",
        "",
        "- Распакуйте ZIP целиком и запустите `Marvin.exe`. Python входит в архив.",
        "- Переносимая сборка предназначена для Windows x64.",
        "- Если в выпуске есть Setup.exe, установите его один раз для последующих обновлений в приложении.",
        "- `SHA256SUMS.txt` содержит контрольные суммы ZIP и `REVISION.txt`.",
    ])
    return "\n".join(lines) + "\n"


def merged_pr_for_push(repo, revision):
    if not SHA.fullmatch(revision):
        raise ValueError("Invalid push SHA")
    rows = api_items(f"repos/{repo}/commits/{revision}/pulls?per_page=100")
    matches = {
        str(pr["number"]) for pr in rows
        if pr.get("merged_at") and pr["base"]["ref"] == "main"
        and pr["base"]["repo"]["full_name"].casefold() == repo.casefold()
        and pr.get("merge_commit_sha") == revision
    }
    if len(matches) > 1:
        raise ValueError("More than one merged main PR matches this SHA")
    return next(iter(matches), None)


def prepare(repo, number, event_sha):
    if not number and event_sha:
        number = merged_pr_for_push(repo, event_sha)
        if number is None:
            print(f"No merged main PR matches {event_sha}; skipping release")
            return {"eligible": "false"}
    if not re.fullmatch(r"[1-9][0-9]*", number):
        raise ValueError("A positive PR number is required")
    pr = api(f"repos/{repo}/pulls/{number}")
    if not pr["merged"] or pr["base"]["ref"] != "main":
        raise ValueError("The PR must be merged into main")
    revision = pr["merge_commit_sha"]
    if not SHA.fullmatch(revision or "") or event_sha and event_sha != revision:
        raise ValueError("Unexpected merge SHA")
    if command("git", "rev-parse", "--is-shallow-repository").strip() != "false":
        raise ValueError("Release planning requires the complete main history")
    history = command("git", "rev-list", "--first-parent", "refs/remotes/origin/main").splitlines()
    if revision not in history:
        raise ValueError("The merge SHA is not on main's first-parent history")

    project = project_at(revision)
    included = supplied_paths(project) | supplied_paths(project_at(f"{revision}^1"))
    files = api_items(f"repos/{repo}/pulls/{number}/files?per_page=100")
    if len(files) != pr["changed_files"]:
        raise ValueError("GitHub returned an incomplete PR diff")
    changes = functional_changes(files, included)
    if not changes:
        print(f"PR #{number} does not change the Windows distribution")
        return {"eligible": "false"}

    base = project["project"]["version"]
    if not BASE_VERSION.fullmatch(base):
        raise ValueError("Expected a numeric major.minor.patch in pyproject.toml")
    channel = os.environ.get("RELEASE_CHANNEL", "Stable")
    if channel not in {"Stable", "Preview"}:
        raise ValueError("Expected Stable or Preview")
    # Both channels share a unique SemVer core per merge, even with an unchanged project version.
    sequence = len(history) - history.index(revision)
    major, minor, patch = map(int, base.split("."))
    version = f"v{major}.{minor}.{patch + sequence}"
    if channel == "Preview":
        version += f"-preview.{sequence}"
    print(f"PR #{number}: {version} at {revision}")
    return {"eligible": "true", "revision": revision, "version": version, "number": number}


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verified_assets(directory, version, revision):
    archive = directory / f"Marvin-{version}-Windows-x64.zip"
    revision_file = directory / "REVISION.txt"
    sums = directory / "SHA256SUMS.txt"
    if revision_file.read_text(encoding="ascii").strip() != revision:
        raise ValueError("REVISION.txt does not match the merge SHA")
    with ZipFile(archive) as bundle:
        # bsdtar uses ./ for members archived from the root directory.
        members = {name.removeprefix("./"): name for name in bundle.namelist()}
        for key, expected in (("REVISION.txt", revision), ("VERSION.txt", version)):
            if bundle.read(members[key]).decode("ascii").strip() != expected:
                raise ValueError(f"Embedded {key} does not match")
        if bundle.getinfo(members["Marvin.exe"]).file_size == 0:
            raise ValueError("Windows executable is empty")
    expected = [f"{digest(path)}  {path.name}" for path in (archive, revision_file)]
    if sums.read_text(encoding="ascii").splitlines() != expected:
        raise ValueError("SHA256SUMS.txt does not match the files")
    return [archive, revision_file, sums]


def find_release(repo, version):
    releases = api_items(f"repos/{repo}/releases?per_page=100")
    matches = [release for release in releases if release["tag_name"] == version]
    if len(matches) > 1:
        raise ValueError(f"Multiple releases claim {version}")
    return matches[0] if matches else None


def ensure_tag(repo, version, revision, may_create):
    endpoint = f"repos/{repo}/git/ref/tags/{version}"
    tag = api(endpoint, missing_ok=True)
    if not tag and may_create:
        tag = api(
            f"repos/{repo}/git/refs", "--method", "POST",
            "-f", f"ref=refs/tags/{version}", "-f", f"sha={revision}",
        )
    if not tag or tag["object"]["type"] != "commit" or tag["object"]["sha"] != revision:
        raise ValueError(f"{version} must point to {revision}")


def publish(repo, version, revision, notes_file, directory):
    if not RELEASE_VERSION.fullmatch(version) or not SHA.fullmatch(revision):
        raise ValueError("Unexpected release version or merge SHA")
    marker = f"<!-- marvin-windows-release {revision} -->"
    if not notes_file.read_text(encoding="utf-8").startswith(marker + "\n"):
        raise ValueError("Release notes do not match the merge SHA")
    assets = verified_assets(directory, version, revision)
    history_file = directory / notes.ASSET
    doc = notes.document(notes.decode(history_file.read_bytes()), "marvin", version)
    notes.require(doc["revision"] == revision)
    assets.append(history_file)
    preview = "-preview." in version
    if not preview and not (directory / "marvin-update.json").exists():
        raise ValueError("Stable requires a signed installable package")
    if (directory / "marvin-update.json").exists() or list(directory.glob("*.nupkg")):
        manifest = directory / "marvin-update.json"
        meta = json.loads(manifest.read_bytes())
        pkg, = directory.glob("*-full.nupkg")
        setup, = directory.glob("*-Setup.exe")
        if (meta["version"], meta["revision"], meta["sha256"], meta["size"], meta["filename"]) != (
            version, revision, digest(pkg), pkg.stat().st_size, pkg.name
        ):
            raise ValueError("Signed manifest does not match the release")
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        key = Ed25519PublicKey.from_public_bytes(
            base64.b64decode(os.environ["MARVIN_UPDATE_PUBLIC_KEY"].strip(), validate=True))
        english = directory / notes.ENGLISH
        for signed in (manifest, history_file, english):
            signature = signed.with_name(signed.name + ".sig").read_bytes()
            key.verify(base64.b64decode(signature, validate=True), signed.read_bytes())
        notes.require(doc["manifest"] == digest(manifest))
        translations = notes.decode(english.read_bytes())
        notes.validate_english(translations, doc)
        notes.require(translations == notes.english_resource(doc))
        assets += [english, directory / (notes.ENGLISH + ".sig")]
        with ZipFile(pkg) as archive:
            unpacked = sum(i.file_size for i in archive.infolist())
        if meta != dict(protocol=1, product="MarvinApp", platform="windows-x64",
                        channel="Preview" if preview else "Stable", version=version, revision=revision,
                        filename=pkg.name, size=pkg.stat().st_size, sha256=digest(pkg),
                        unpacked=unpacked, changes=notes.legacy_summary(doc)):
            raise ValueError("Signed release differs from package or history")
        assets += [setup, pkg, manifest, directory / "marvin-update.json.sig", directory / (notes.ASSET + ".sig")]
    release = find_release(repo, version)
    if release and (
        not (release["body"] or "").startswith(marker + "\n") or release["prerelease"] != preview
    ):
        raise ValueError(f"Existing release {version} is not owned by this build")
    ensure_tag(repo, version, revision, may_create=not release)
    if release and not release["draft"]:
        print(f"{version} is already published at {revision}")
        return
    if release is None:
        command(
            "gh", "release", "create", version, "--repo", repo,
            "--verify-tag", "--target", revision, "--title", f"Marvin {version}",
            "--notes-file", str(notes_file), "--draft", "--prerelease" if preview else "--prerelease=false", "--latest=false" if preview else "--latest",
        )

    elif release["body"].strip() != notes_file.read_text(encoding="utf-8").strip():
        command("gh", "release", "edit", version, "--repo", repo, "--notes-file", str(notes_file))
    # A failed upload leaves a draft. A retry can replace its incomplete set.
    command("gh", "release", "upload", version, "--repo", repo, "--clobber",
            *(str(path) for path in assets))
    draft = find_release(repo, version)
    expected = {path.name: f"sha256:{digest(path)}" for path in assets}
    if (not draft or not draft["draft"] or draft["prerelease"] != preview
            or (draft["body"] or "").strip() != notes_file.read_text(encoding="utf-8").strip()
            or {asset["name"]: asset["digest"] for asset in draft["assets"]} != expected):
        raise ValueError("The draft does not contain the verified release assets")
    ensure_tag(repo, version, revision, may_create=False)
    command(
        "gh", "release", "edit", version, "--repo", repo,
        "--draft=false", "--prerelease" if preview else "--prerelease=false", "--latest=false" if preview else "--latest",
    )
    print(f"Published {version} at {revision}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("prepare", "compose", "publish"))
    parser.add_argument("--notes", type=Path)
    parser.add_argument("--assets", type=Path)
    args = parser.parse_args()
    repo = os.environ["GITHUB_REPOSITORY"]
    if args.mode == "prepare":
        outputs = prepare(repo, os.environ["PR_NUMBER"], os.environ.get("EVENT_MERGE_SHA", ""))
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            for name, value in outputs.items():
                print(f"{name}={value}", file=output)
    elif args.mode == "compose":
        ready = compose(repo, os.environ["PR_NUMBER"], os.environ["REVISION"], os.environ["VERSION"], args.notes)
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            print("ready=" + str(ready).lower(), file=output)
    else:
        publish(repo, os.environ["VERSION"], os.environ["REVISION"], args.notes, args.assets)


if __name__ == "__main__":
    main()
