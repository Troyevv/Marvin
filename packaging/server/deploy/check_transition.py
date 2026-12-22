"""Generate disposable guest inputs using the real 013 tree and the candidate artifact."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import qa_transition as qa


def run(*args):
    subprocess.run(args, check=True)


def extract(directory, dest):
    with tarfile.open(next(directory.glob("marvin-server-*.tar.gz"))) as source:
        source.extractall(dest, filter="data")


base, kit = map(Path, sys.argv[1:])
assert qa.digest(next(base.glob("marvin-server-*.tar.gz"))) == qa.ORIGINAL
old = Path("original")
new = Path("target")
extract(base, old)
extract(kit, new)
patch = Path("transition")
patch.mkdir()
plan = dict(before=qa.inventory(old), after=qa.inventory(new), files=[], executables=[],
            digest=(kit / "SHA256SUMS").read_text().splitlines()[1].split()[0])
for file in sorted(new.rglob("*")):
    if file.is_symlink() or not file.is_file():
        continue
    name = str(file.relative_to(new))
    previous = old / name
    if previous.exists() and qa.digest(previous) == qa.digest(file):
        continue
    plan["files"].append(name)
    if file.stat().st_mode & 0o111:
        plan["executables"].append(name)
    path = patch / "changed" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(file, path)
(patch / "transition.json").write_text(json.dumps(plan))
# Only the disposable QA signing key differs. The browser and tunnel credentials are generated in the VM.
code = Path(qa.__file__).read_text().replace(qa.PIN, qa.digest(Path("previous/marvin.pgp")))
(patch / "upgrade.py").write_text(code)
for name in ("SHA256SUMS", "release.json"):
    shutil.copyfile(kit / name, patch / name)
for name in ("marvin.pgp", "SHA256SUMS.sig"):
    shutil.copyfile(name, patch / name)
(patch / "UPDATE").write_text("".join(f"{qa.digest(p)}  {p.relative_to(patch)}\n"
                                      for p in sorted(patch.rglob("*")) if p.is_file()))
run("gpg", "--batch", "--detach-sign", patch / "UPDATE")
