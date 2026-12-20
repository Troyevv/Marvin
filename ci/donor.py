"""Pin one published Stable and authenticate its Portable against the signed nupkg."""
import json
import os
from pathlib import Path
import re
import subprocess
from zipfile import ZipFile

from marvin.updates.feed import REPO, MANIFEST, digest, signed_release, version_key


def select(releases, target):
    stable = [r for r in releases if not r["draft"] and not r["prerelease"]
              and re.fullmatch(r"v\d+\.\d+\.\d+", r["tag_name"])
              and (not target or version_key(r["tag_name"]) < version_key(target))]
    row = max(stable, key=lambda r: version_key(r["tag_name"]))
    version = row["tag_name"]
    if version_key(version) < version_key("v0.1.150"):
        raise ValueError("No supported Stable donor")
    names = [MANIFEST, MANIFEST + ".sig", f"Marvin-{version}-Windows-x64.zip",
             f"MarvinApp-{version[1:]}-stable-full.nupkg"]
    assets = {a["name"]: a["digest"] for a in row["assets"] if a["name"] in names}
    if set(assets) != set(names) or not all(re.fullmatch("sha256:[a-f0-9]{64}", d) for d in assets.values()):
        raise ValueError("Incomplete donor metadata")
    return dict(version=version, revision=row["target_commitish"], assets=assets)


def verify(root, pin, key):
    for name, checksum in pin["assets"].items():
        if "sha256:" + digest(root / name) != checksum:
            raise ValueError(f"Changed donor asset: {name}")
    release = signed_release((root / MANIFEST).read_bytes(), (root / (MANIFEST + ".sig")).read_bytes(), key)
    if (release.version != pin["version"] or release.channel != "Stable" or release.revision != pin["revision"]
            or pin["assets"][release.filename] != "sha256:" + release.sha256):
        raise ValueError("Signed donor identity mismatch")
    # The public manifest signs the nupkg, not the standalone ZIP.
    with ZipFile(root / release.filename) as package, ZipFile(root / f"Marvin-{release.version}-Windows-x64.zip") as portable:
        prefix = "lib/app/"
        expected = {p.removeprefix(prefix) for p in package.namelist() if p.startswith(prefix) and not p.endswith("/")}
        expected -= {"Squirrel.exe", "sq.version", "update-key.txt", "Marvin_ExecutionStub.exe"}
        entries = [p for p in portable.infolist() if not p.is_dir()]
        if (len(entries) != len(expected) or {p.filename for p in entries} != expected
                or portable.read("REVISION.txt").decode().strip() != release.revision
                or portable.read("VERSION.txt").decode().strip() != release.version):
            raise ValueError("Unexpected donor Portable inventory")
        for entry in entries:
            if portable.read(entry) != package.read(prefix + entry.filename):
                raise ValueError("Unsigned donor content: " + entry.filename)
        portable.extractall(root / "bundle-1")


if __name__ == "__main__":
    root = Path(os.environ["MARVIN_QA_RELEASES"])
    pin_file = Path(os.environ["RUNNER_TEMP"]) / "donor.json"
    if not pin_file.exists():
        if os.environ["GITHUB_RUN_ATTEMPT"] != "1":
            raise ValueError("Original donor pin unavailable")
        releases = json.loads(subprocess.check_output(["gh", "api", f"repos/{REPO}/releases?per_page=100"]))
        pin = select(releases, os.environ.get("TARGET"))
        pin_file.write_text(json.dumps(pin), encoding="utf-8")
    pin = json.loads(pin_file.read_bytes())
    print("Stable donor", pin, flush=True)
    subprocess.run(["gh", "release", "download", pin["version"], "-R", REPO, "-D", str(root),
                    *(item for name in pin["assets"] for item in ("-p", name))], check=True)
    verify(root, pin, os.environ["MARVIN_UPDATE_PUBLIC_KEY"])
    major, minor, patch, *_ = version_key(pin["version"])
    target = os.environ.get("TARGET") or f"v{major}.{minor}.{patch+1}"
    broken = f"v{major}.{minor}.{patch+2}-preview.1"
    if version_key(broken) <= version_key(target):
        broken = f"v{version_key(target)[0]+1}.0.0-preview.1"
    (root / "versions.json").write_text(json.dumps([pin["version"], target, broken]), encoding="ascii")
