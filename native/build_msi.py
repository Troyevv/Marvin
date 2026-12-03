"""Build the offline x64 component package on the Windows CI runner (CPython 3.12)."""

import argparse
import msilib as msi
from msilib import schema, sequence
from pathlib import Path
from tempfile import TemporaryDirectory

PRODUCT = "{F45A4468-A1D6-4DC5-B269-671147BD6F8A}"
COMPONENT = "{9588DDD0-A8A7-4D13-8081-883119CD9D9C}"


def build(exe: Path, output: Path):
    if not msi.AMD64 or exe.name != "MarvinMarkerHelper.exe":
        raise ValueError("Expected the x64 CI helper")
    db = msi.init_database(
        str(output), schema, "Marvin Marker Helper", PRODUCT, "1.3.1", "Marvin"
    )
    msi.add_data(db, "Property", [("ALLUSERS", "1"), ("ARPNOMODIFY", "1"), ("ARPPRODUCTICON","MarvinIcon")])
    icon = Path(__file__).resolve().parents[1] / "src/marvin/ui/art/marvin.ico"
    msi.add_data(db, "Icon", [("MarvinIcon", msi.Binary(str(icon)))])
    msi.add_data(
        db,
        "Directory",
        [
            ("TARGETDIR", None, "SourceDir"),
            ("ProgramFiles64Folder", "TARGETDIR", "."),
            ("HelperDir", "ProgramFiles64Folder", "MARVINH|MarvinMarkerHelper"),
        ],
    )
    msi.add_data(
        db, "Feature", [("Helper", None, "Marvin Marker Helper", None, 1, 1, None, 0)]
    )
    msi.add_data(
        db, "Component", [("Helper", COMPONENT, "HelperDir", 256, None, "MarkerExe")]
    )
    msi.add_data(db, "FeatureComponents", [("Helper", "Helper")])
    msi.add_data(
        db,
        "File",
        [
            (
                "MarkerExe",
                "Helper",
                "MARKER.EXE|MarvinMarkerHelper.exe",
                exe.stat().st_size,
                None,
                None,
                512,
                1,
            )
        ],
    )
    msi.add_data(db, "InstallExecuteSequence", sequence.InstallExecuteSequence)
    with TemporaryDirectory() as tmp:
        cabinet = str(Path(tmp) / "markers.cab")
        msi.FCICreate(cabinet, [(str(exe), "MarkerExe")])
        msi.add_stream(db, "markers.cab", cabinet)
    msi.add_data(db, "Media", [(1, 1, None, "#markers.cab", None, None)])
    db.Commit()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("exe", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    build(args.exe, args.output)
