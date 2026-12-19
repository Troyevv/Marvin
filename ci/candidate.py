"""Seal the build job's files and verify them against independent Actions outputs."""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.request import Request, urlopen
from xml.etree import ElementTree
from zipfile import ZipFile

MANIFEST = "candidate.json"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def expect(label, observed, expected):
    if observed != expected:
        raise ValueError(f"{label}: expected {expected!r}, observed {observed!r}")


def git(*args):
    return subprocess.check_output(["git", *args]).strip().decode("ascii")


def identity(revision, version, public_key, installable):
    if not re.fullmatch("[0-9a-f]{40}", revision) or not re.fullmatch(
            r"v[0-9]+\.[0-9]+\.[0-9]+(?:-(?:preview|acceptance)\.[0-9]+)?", version):
        raise ValueError(f"Invalid candidate {revision=} {version=}")
    key = base64.b64decode(public_key.strip(), validate=True) if installable else b""
    if installable:
        expect("Ed25519 key length", len(key), 32)
    channel = "Acceptance" if "-acceptance." in version else "Preview" if "-preview." in version else "Stable"
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())
    pr = event.get("pull_request")
    return dict(pr=pr["number"] if pr else None, head=pr["head"]["sha"] if pr else None,
                schema=1, repo=os.environ["GITHUB_REPOSITORY"], run=os.environ["GITHUB_RUN_ID"],
                workflow=os.environ["GITHUB_WORKFLOW_REF"], workflow_sha=os.environ["GITHUB_WORKFLOW_SHA"],
                event=os.environ["GITHUB_EVENT_NAME"], revision=revision, tree=git("rev-parse", revision+"^{tree}"),
                recipe=git("rev-parse", revision+":packaging"), version=version, channel=channel,
                lock=hashlib.sha256(subprocess.check_output(["git", "show", revision+":uv.lock"])).hexdigest(),
                target="windows-x64", key=hashlib.sha256(key).hexdigest() if key else None)


def members(archive):
    names = [name.removeprefix("./").replace("\\", "/") for name in archive.namelist()]
    expect("unique archive members", len(set(n.casefold() for n in names)), len(names))
    if any(n.startswith("/") or ".." in n.split("/") or ":" in n for n in names):
        raise ValueError("Unsafe member path")
    return dict(zip(names, archive.namelist()))


def inventory(root, source, *, final=False):
    version, revision = source["version"], source["revision"]
    portable = f"Marvin-{version}-Windows-x64.zip"
    names = {portable, "REVISION.txt", "SHA256SUMS.txt"}
    if source["key"]:
        channel = "preview" if source["channel"] == "Preview" else "stable"
        package = root / f"MarvinApp-{version[1:]}-{channel}-full.nupkg"
        names.update([f"MarvinApp-{channel}-Setup.exe", package.name])
    extra = {MANIFEST} if (root / MANIFEST).exists() else set()
    if final:
        extra.update(["release-notes.md", "release-notes-v1.json"])
        if source["key"]:
            extra.update(["marvin-update.json", "marvin-update.json.sig", "release-notes-v1.json.sig"])
    expect("file set", sorted(p.name for p in root.iterdir()), sorted(names | extra))
    files = {}
    for name in sorted(names):
        path = root / name
        if not path.is_file() or path.is_symlink() or not path.stat().st_size:
            raise ValueError(f"Expected regular non-empty file: {name}")
        files[name] = digest(path)
    expect("REVISION.txt", (root / "REVISION.txt").read_text(encoding="ascii").strip(), revision)
    expected = [f"{files[n]}  {n}" for n in (portable, "REVISION.txt")]
    expect("SHA256SUMS.txt", (root / "SHA256SUMS.txt").read_text(encoding="ascii").splitlines(), expected)
    with ZipFile(root / portable) as bundle:
        items = members(bundle)
        for name, value in (("REVISION.txt", revision), ("VERSION.txt", version)):
            expect(f"ZIP/{name}", bundle.read(items[name]).decode().strip(), value)
        if not bundle.getinfo(items["Marvin.exe"]).file_size:
            raise ValueError("ZIP/Marvin.exe is empty")
    if source["key"]:
        with ZipFile(package) as bundle:
            items = members(bundle)
            spec, = [n for n in items if "/" not in n and n.endswith(".nuspec")]
            meta = ElementTree.fromstring(bundle.read(items[spec])).find("{*}metadata")
            expect("nuspec product", meta.findtext("{*}id"), "MarvinApp")
            expect("nuspec version", meta.findtext("{*}version"), version[1:])
            marker, = [n for n in items if re.fullmatch(r"lib/[^/]+/VERSION.txt", n)]
            prefix = marker.removesuffix("VERSION.txt")
            for name, value in (("REVISION.txt", revision), ("VERSION.txt", version)):
                expect(f"nupkg/{name}", bundle.read(items[prefix+name]).decode().strip(), value)
            key = base64.b64decode(bundle.read(items[prefix+"update-key.txt"]).strip(), validate=True)
            expect("nupkg public key", hashlib.sha256(key).hexdigest(), source["key"])
    return files


def seal(root, source, attempt, tools):
    data = dict(source=source, attempt=attempt, tools=tools, sha256=inventory(root, source))
    path = root / MANIFEST
    path.write_text(json.dumps(data, sort_keys=True, indent=2), encoding="utf-8")
    print(path.read_text(encoding="utf-8"))
    return digest(path)


def verify(root, source, fingerprint, attempt, *, final=False):
    path = root / MANIFEST
    expect("manifest SHA-256", digest(path), fingerprint)
    document = json.loads(path.read_bytes())
    expect("provenance", document["source"], source)
    if not 1 <= document["attempt"] <= attempt:
        raise ValueError(f"Expected producer attempt 1..{attempt}, observed {document['attempt']}")
    expect("SHA-256", inventory(root, source, final=final), document["sha256"])
    print(json.dumps(document, sort_keys=True))
    return document


def check_origin(meta, artifact, source, attempt):
    expect("artifact ID", str(meta["id"]), artifact)
    expect("run", str(meta["workflow_run"]["id"]), source["run"])
    expect("repository ID", str(meta["workflow_run"]["repository_id"]), os.environ["GITHUB_REPOSITORY_ID"])
    expect("expired", meta["expired"], False)
    expect("artifact name", meta["name"], f"candidate-{source['version']}-attempt-{attempt}")


def main(action, root):
    env = os.environ
    source = identity(env["REVISION"], env["VERSION"], env.get("MARVIN_UPDATE_PUBLIC_KEY", ""),
                      env["INSTALLABLE"] == "true")
    attempt = int(env["GITHUB_RUN_ATTEMPT"])
    if action == "receive":
        expect("checkout", git("rev-parse", "HEAD"), source["revision"])
        if source["event"] in ("pull_request", "merge_group"):
            import tomllib
            base = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
            expect("PR version", source["version"], f"v{base}-acceptance.{env['GITHUB_RUN_NUMBER']}")
            expect("PR installer", env["INSTALLABLE"], "true")
    if action == "seal":
        expect("checkout", git("rev-parse", "HEAD"), source["revision"])
        tools = dict(image=env["ImageOS"], image_version=env["ImageVersion"], python=sys.version,
                     uv=subprocess.check_output(["uv", "--version"], text=True).strip(),
                     dotnet=subprocess.check_output(["dotnet", "--version"], text=True).strip(),
                     cmake=subprocess.check_output(["cmake", "--version"], text=True).splitlines()[0],
                     packages=json.loads(subprocess.check_output(["uv", "pip", "list", "--format=json"])))
        value = seal(root, source, attempt, tools)
        with open(env["GITHUB_OUTPUT"], "a") as out:
            print("fingerprint=" + value, file=out)
        return
    artifact = env["ARTIFACT_ID"]
    if not re.fullmatch("[1-9][0-9]*", artifact):
        raise ValueError(f"Expected immutable artifact ID, observed {artifact!r}")
    if action in ("publish", "final"):
        expect("repository", source["repo"], "Troyevv/Marvin")
        expect("workflow", source["workflow"], "Troyevv/Marvin/.github/workflows/windows-release.yml@refs/heads/main")
        if source["event"] not in ("push", "workflow_dispatch") or source["channel"] == "Acceptance":
            raise ValueError("Not a main release run")
    document = verify(root, source, env["FINGERPRINT"], attempt, final=action == "final")
    if action != "final":
        request = Request(f"https://api.github.com/repos/{source['repo']}/actions/artifacts/{artifact}",
                          headers={"Authorization": "Bearer " + env["GH_TOKEN"]})
        with urlopen(request, timeout=20) as response:
            check_origin(json.load(response), artifact, source, document["attempt"])


if __name__ == "__main__":
    try:
        main(sys.argv[1], Path(sys.argv[2]))
    except Exception as error:
        print(f"::error::stage={sys.argv[1]} artifact={os.getenv('ARTIFACT_ID')} "
              f"revision={os.getenv('REVISION')} version={os.getenv('VERSION')} {error}")
        raise
