"""Build the independent, offline x64 MSI on a Windows CPython 3.12 runner."""
import argparse
import hashlib
import json
import msilib as msi
from msilib import schema, sequence
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from uuid import UUID, uuid5

PRODUCT = "MarvinFileIndex"
UPGRADE = UUID("7dd04268-ad63-4b86-9c50-0d39f511e901")


def guid(label):
    return "{" + str(uuid5(UPGRADE, label)).upper() + "}"


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def build(executable, output, revision, version):
    if not msi.AMD64 or executable.name != PRODUCT + ".exe" or not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ValueError("Expected an x64 build and exact source revision")
    if not re.fullmatch(r"1\.\d{1,3}\.\d{1,5}", version):
        raise ValueError("Invalid helper version")
    image = executable.read_bytes()
    if not 0 < len(image) <= 16 * 1024**2:
        raise ValueError("Unexpected image size")
    ident = dict(product=PRODUCT, protocol=1, version=version, revision=revision,
                 size=len(image), sha256=hashlib.sha256(image).hexdigest())
    output.mkdir(parents=True, exist_ok=True)
    package = output / (PRODUCT + "-x64.msi")
    if package.exists():
        raise FileExistsError(package)
    # Two builds with the same version but a different identity cannot replace
    # one another as a minor update. Publish a higher version for a real upgrade.
    code = guid(f"{version}:{revision}:{ident['sha256']}")
    db = msi.init_database(str(package), schema, "Marvin File Index", code, version, "Marvin")
    family = "{" + str(UPGRADE).upper() + "}"
    msi.add_data(db, "Property", [
        ("ALLUSERS", "1"), ("ARPNOMODIFY", "1"), ("UpgradeCode", family),
        ("SecureCustomProperties", "OLDERINDEX;CURRENTORNEWERINDEX"),
    ])
    msi.add_data(db, "LaunchCondition", [
        ("VersionNT64 >= 603 AND ALLUSERS = \"1\"", "A 64-bit per-machine installation is required."),
        ("Installed OR NOT CURRENTORNEWERINDEX", "The same or a newer engine is installed. Uninstall explicitly or use a newer version."),
    ])
    # msidbUpgradeAttributesOnlyDetect=2; VersionMinInclusive=256.
    msi.add_data(db, "Upgrade", [
        (family, None, version, None, 0, None, "OLDERINDEX"),
        (family, version, None, None, 258, None, "CURRENTORNEWERINDEX"),
    ])
    msi.add_data(db, "Directory", [
        ("TARGETDIR", None, "SourceDir"), ("ProgramFiles64Folder", "TARGETDIR", "."),
        ("IndexDir", "ProgramFiles64Folder", "MVINDEX|" + PRODUCT),
    ])
    msi.add_data(db, "Feature", [("Index", None, "Marvin File Index", None, 1, 1, None, 0)])
    # Fixed files only. No executable custom action, service, driver or shell
    # registration. Program Files supplies the machine directory ACL.
    with TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        identity = tmp / (PRODUCT + ".identity.json")
        write_json(identity, ident)
        items = [
            ("IndexExe", "MVINDEX.EXE|" + executable.name, executable),
            ("IndexId", "INDEXID.JSN|" + identity.name, identity),
        ]
        cabinet = tmp / "index.cab"
        for serial, (key, name, payload) in enumerate(items, 1):
            msi.add_data(db, "Component", [(key, guid(key), "IndexDir", 256, None, key)])
            msi.add_data(db, "FeatureComponents", [("Index", key)])
            msi.add_data(db, "File", [
                (key, key, name, payload.stat().st_size, version if key == "IndexExe" else None, None, 512, serial),
            ])
        msi.FCICreate(str(cabinet), [(str(path), key) for key, _, path in items])
        msi.add_stream(db, cabinet.name, str(cabinet))
    msi.add_data(db, "Media", [(1, len(items), None, "#index.cab", None, None)])
    actions = {k: (c, n) for k, c, n in sequence.InstallExecuteSequence}
    actions.update(FindRelatedProducts=(None, 25), LaunchConditions=(None, 100),
                   RemoveExistingProducts=("OLDERINDEX", 1501))
    msi.add_data(db, "InstallExecuteSequence", [(name, *row) for name, row in actions.items()])
    db.Commit()
    del db
    # _msi closes and finalizes the compound file when the process exits. The
    # packaging wrapper hashes the MSI from the NEXT process after this returns.


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("executable", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("revision")
    parser.add_argument("version")
    args = parser.parse_args()
    build(args.executable, args.output, args.revision, args.version)
