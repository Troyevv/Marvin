"""Assemble sources for one SDK make invocation in a NEW directory; never run the game."""
import argparse
from pathlib import Path

MODULES = {"N02-A": "GRS1Cash", "N02-B": "GRS1Cash", "N03": "GRS1Relay", "N04": "GRS1Facility"}
root = Path(__file__).parent
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("case", choices=MODULES)
parser.add_argument("output", type=Path)
args = parser.parse_args()
name = MODULES[args.case]
args.output.mkdir(exist_ok=False)
mod = args.output / name
classes = mod / "Src" / name / "Classes"
classes.mkdir(parents=True)
config = mod / "Config"
config.mkdir()
(mod / "Script").mkdir()

def put(path, text, encoding="ascii"):
    path.write_bytes((text.strip().replace("\r\n","\n")+"\n").replace("\n","\r\n").encode(encoding))

put(mod / (name+".XComMod"), f"""[mod]
publishedFileId=0
Title={name}
Description=Isolated SDK probe
RequiresXPACK=true""")
put(config/"XComEditor.ini", "[ModPackages]\n+ModPackages="+name)
put(config/"XComEngine.ini", "[Engine.ScriptPackages]\n+NonNativePackages="+name)

for case in (["N02-A","N02-B"] if args.case=="N02-B" else [args.case]):
    for path in sorted((root / case).iterdir()):
        if path.suffix==".uc":
            put(classes/path.name, path.read_text(encoding="utf-8"))
        if path.suffix==".ini":
            put(config/path.name, path.read_text(encoding="utf-8"))
        if path.suffix in (".int",".rus"):
            loc = mod/"Localization"
            loc.mkdir(exist_ok=True)
            put(loc/path.name, path.read_text(encoding="utf-8"),"utf-16")
print(mod)
