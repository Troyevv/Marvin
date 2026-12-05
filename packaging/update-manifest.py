"""Sign a Windows update; the private key is supplied only to the release step."""
import argparse
import base64
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from zipfile import ZipFile

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from marvin import release_notes as notes


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("version")
    parser.add_argument("revision")
    parser.add_argument("notes", type=Path)
    args = parser.parse_args()
    key = Ed25519PrivateKey.from_private_bytes(base64.b64decode(os.environ["MARVIN_SIGNING_KEY"].strip(), validate=True))
    package, = args.directory.glob("*-full.nupkg")
    with ZipFile(package) as bundle:
        version_file, = [n for n in bundle.namelist() if re.fullmatch(r"lib/[^/]+/VERSION.txt", n)]
        prefix = version_file.removesuffix("VERSION.txt")
        if bundle.read(version_file).decode().strip() != args.version or bundle.read(prefix + "REVISION.txt").decode().strip() != args.revision:
            raise ValueError("Package identity mismatch")
        if base64.b64decode(bundle.read(prefix + "update-key.txt").strip(), validate=True) != key.public_key().public_bytes_raw():
            raise ValueError("Key does not match packaged trust root")
        unpacked = sum(i.file_size for i in bundle.infolist())
    with package.open("rb") as stream:
        checksum = hashlib.file_digest(stream, "sha256").hexdigest()
    history = notes.document(notes.decode(args.notes.read_bytes()), "marvin", args.version)
    notes.require(history["revision"] == args.revision)
    changes = notes.legacy_summary(history)
    data = dict(protocol=1, product="MarvinApp", platform="windows-x64", version=args.version,
                revision=args.revision, channel="Preview" if "-preview." in args.version else "Stable",
                filename=package.name, size=package.stat().st_size, unpacked=unpacked, sha256=checksum, changes=changes)
    raw = json.dumps(data, ensure_ascii=False, indent=2).encode()
    if len(raw) > 65536:
        raise ValueError("Release notes exceed the client manifest limit")
    (args.directory / "marvin-update.json").write_bytes(raw)
    (args.directory / "marvin-update.json.sig").write_bytes(base64.b64encode(key.sign(raw)))
    # Optional independently installed MSI. Sign only the receipt of the exact
    # artifact tested by the trusted release workflow, outside the app ZIP.
    helper = args.directory / "MarvinFileIndex-manifest.json"
    if helper.exists():
        receipt = helper.read_bytes()
        info = json.loads(receipt)
        msi = args.directory / "MarvinFileIndex-x64.msi"
        with msi.open("rb") as stream:
            file_digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if (info["product"], info["protocol"], info["revision"], info["filename"], info["size"], info["sha256"]) != (
            "MarvinFileIndex", 1, args.revision, msi.name, msi.stat().st_size, file_digest
        ):
            raise ValueError("Independent component does not match the tested revision")
        helper.with_suffix(".json.sig").write_bytes(base64.b64encode(key.sign(receipt)))
    history["manifest"] = hashlib.sha256(raw).hexdigest()
    content = notes.encode(history)
    (args.directory / notes.ASSET).write_bytes(content)
    (args.directory / (notes.ASSET + ".sig")).write_bytes(base64.b64encode(key.sign(content)))


if __name__ == "__main__":
    main()
