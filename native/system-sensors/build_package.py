"""Build one offline x64 MSI from the locked sensor host and the official signed driver setup."""
import hashlib
import json
import msilib as msi
from msilib import schema, sequence
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from uuid import UUID, uuid5
from xml.etree import ElementTree

from marvin.system.sensor_package import PRODUCT, UPGRADE, VERSION, SERVICE, PAWN_SHA256, UPGRADABLE, CURRENT


def notices(assets, folder, project):
    resolved = json.loads(assets.read_text(encoding="utf-8-sig"))
    roots = list(map(Path, resolved["packageFolders"]))
    parts = ["Marvin System Sensors · Third-party software",
             "PawnIO Setup 2.2.0 is redistributed unmodified. Official release and corresponding driver source:",
             "https://github.com/namazso/PawnIO.Setup/releases/tag/2.2.0", "https://github.com/namazso/PawnIO",
             "Signed library modules and source: https://github.com/namazso/PawnIO.Modules",
             "The official signed edition is installed using -install -silent."]
    for key, library in sorted(resolved["libraries"].items()):
        package, version = key.split("/")
        if package.startswith("Microsoft.NETFramework.") or library["type"] != "package":
            continue
        root = next(r/library["path"] for r in roots if (r/library["path"]).is_dir())
        spec = ElementTree.parse(next(root.glob("*.nuspec"))).getroot()
        meta = spec.find("{*}metadata")
        license = meta.find("{*}license")
        repo = meta.find("{*}repository")
        parts.extend([key, meta.findtext("{*}copyright") or meta.findtext("{*}authors"),
                      license.text, meta.findtext("{*}projectUrl") or ""])
        if repo is not None:
            parts.append(repo.get("url", "") + " " + repo.get("commit", ""))
        for f in sorted(root.glob("*")):
            if f.is_file() and f.name.upper() in {"LICENSE.TXT", "THIRD-PARTY-NOTICES.TXT"}:
                parts.append(f.read_text(encoding="utf-8-sig", errors="replace"))
    for name in ("MPL-2.0.txt", "DotNet-LICENSE.txt", "PawnIO-LICENSE.txt", "PawnIO-notice.txt", "PawnModules-LICENSE.txt"):
        parts.append((project/name).read_text(encoding="utf8"))
    (folder/"ThirdPartyNotices.txt").write_text("\n\n".join(parts), encoding="utf8")


def build(folder, output, assets):
    if not msi.AMD64 or hashlib.file_digest((folder/"PawnIO_setup.exe").open("rb"), "sha256").hexdigest() != PAWN_SHA256:
        raise ValueError("Expected the unmodified signed PawnIO 2.2.0 installer on x64")
    assert (folder/"LibreHardwareMonitorLib.dll").is_file()
    notices(assets, folder, Path(__file__).parent)
    output.mkdir(parents=True, exist_ok=True)
    dest = output / (SERVICE+".msi")
    db = msi.init_database(str(dest), schema, "Marvin System Sensors", PRODUCT, VERSION, "Marvin")
    summary = db.GetSummaryInformation(1)
    summary.SetProperty(msi.PID_PAGECOUNT, 500)  # MsiLockPermissionsEx
    summary.Persist()
    add = lambda table, rows: msi.add_data(db, table, rows)
    add("Property", [("ALLUSERS","1"), ("ARPNOMODIFY","1"), ("UpgradeCode",UPGRADE),
                     ("SecureCustomProperties","OLDER;NEWER;PAWN_VERSION")])
    add("Directory", [("TARGETDIR",None,"SourceDir"),("ProgramFiles64Folder","TARGETDIR","."),
                      ("SensorsDir","ProgramFiles64Folder","MVSENSOR|"+SERVICE)])
    add("Feature", [("Sensors",None,"Marvin System Sensors",None,1,1,None,0)])
    add("Upgrade", [(UPGRADE,None,VERSION,None,1,None,"OLDER"), (UPGRADE,VERSION,None,None,2,None,"NEWER")])
    def matches(versions):
        return " OR ".join(f'PAWN_VERSION = "{v}"' for v in versions)

    add("LaunchCondition", [
        (f"Installed OR NOT PAWN_VERSION OR {matches(UPGRADABLE + CURRENT)}",
         "Incompatible PawnIO. Review the shared driver separately before installing Sensors."),
        ("NOT NEWER","A newer Marvin System Sensors is already installed."),
                            ("VersionNT64 >= 603","Windows x64 is required.")])
    entries = []
    files = sorted(p for p in folder.iterdir() if p.suffix.lower() in {".dll",".config",".exe",".txt"})
    for i, path in enumerate(files, 1):
        ident = "SensorHost" if path.name == SERVICE+".exe" else "DriverSetup" if path.name == "PawnIO_setup.exe" else f"File{i}"
        comp = ident+"Component"
        guid = "{" + str(uuid5(UUID(UPGRADE.strip("{}")),path.name)).upper() + "}"
        add("Component", [(comp,guid,"SensorsDir",256,None,ident)])
        add("FeatureComponents", [("Sensors",comp)])
        add("File", [(ident,comp,f"F{i:04}.BIN|{path.name}",path.stat().st_size,None,None,512,i)])
        entries.append((str(path),ident))
    add("ServiceInstall",[("SensorService",SERVICE,"Marvin · аппаратные датчики",16,3,32769,
                           None,None,None,None,None,"SensorHostComponent","Read-only CPU and board sensors")])
    add("ServiceControl",[("StopSensors",SERVICE,2+32+128,None,1,"SensorHostComponent")])
    # Non-administrators receive only query, start and user-defined control on this service.
    # Neither the driver ACL nor its signature policy is modified.
    db.OpenView("DROP TABLE `LockPermissions`").Execute(None)
    db.OpenView("CREATE TABLE `MsiLockPermissionsEx` (`MsiLockPermissionsEx` CHAR(72) NOT NULL, "
                "`LockObject` CHAR(72) NOT NULL, `Table` CHAR(32) NOT NULL, `SDDLText` CHAR(255) NOT NULL, "
                "`Condition` CHAR(255) PRIMARY KEY `MsiLockPermissionsEx`)").Execute(None)
    add("MsiLockPermissionsEx",[("SensorServiceAcl","SensorService","ServiceInstall",
        "D:P(A;;GA;;;SY)(A;;GA;;;BA)(A;;LCRPCR;;;IU)",None)])
    add("RemoveFile", [("Snapshot","SensorHostComponent","OBSERV~1.JSO|observation.json","SensorsDir",2),
                       ("Temp","SensorHostComponent","OBSERV~1.TMP|observation.tmp","SensorsDir",2)])
    # Skip the vendor installer on repair or if an equal or later driver is present.
    add("RegLocator", [("PawnSignature",2,r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\PawnIO","DisplayVersion",18)])
    add("AppSearch",[("PAWN_VERSION","PawnSignature")])
    add("CustomAction",[("SignedDriver",18+1024+2048,"DriverSetup","-install -silent")])
    seq = {name:(condition,order) for name,condition,order in sequence.InstallExecuteSequence}
    seq.update({"FindRelatedProducts":(None,25), "AppSearch":(None,50), "LaunchConditions":(None,100),
                "RemoveExistingProducts":("OLDER",1501), "StopServices":(None,1900), "DeleteServices":(None,2000),
                "SignedDriver":(f"NOT Installed AND (NOT PAWN_VERSION OR {matches(UPGRADABLE)})",5750),
                "InstallServices":(None,5800)})
    add("InstallExecuteSequence", [(k,*v) for k,v in seq.items()])
    with TemporaryDirectory() as tmp:
        cab = str(Path(tmp)/"sensors.cab")
        msi.FCICreate(cab, entries)
        msi.add_stream(db,"sensors.cab",cab)
    add("Media", [(1,len(files),None,"#sensors.cab",None,None)])
    db.Commit()
    del db



if __name__ == "__main__":
    build(*map(Path,sys.argv[1:]))
