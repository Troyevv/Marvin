"""Check the Marvin wheel against its declared input tree before installing it."""
import sys
import tomllib
from pathlib import Path
from zipfile import ZipFile


def verify(wheel, source):
    package = source / "src"
    expected = {path.relative_to(package).as_posix() for path in (package / "marvin").rglob("*") if path.is_file()}
    config = tomllib.loads((source / "pyproject.toml").read_text(encoding="utf-8"))
    assets = config["tool"]["hatch"]["build"]["targets"]["wheel"]["force-include"]
    expected.update(assets.values())
    with ZipFile(wheel) as bundle:
        members = [name for name in bundle.namelist() if not name.endswith("/")]
        packaged = {name for name in members if ".dist-info/" not in name}
        if packaged != expected or len(members) != len(set(members)):
            raise ValueError("Wheel contents differ from the release revision")
        private = {"settings.json", "auth.json", "access-policy.json", "onboarding.json", "instance.json", ".env"}
        for name in members:
            path = Path(name)
            if path.name.lower() in private or path.suffix.lower() in {".db", ".sqlite", ".dpapi", ".log", ".pem", ".key", ".pfx"}:
                raise ValueError("Unexpected profile material in release wheel")


if __name__ == "__main__":
    verify(Path(sys.argv[1]), Path(sys.argv[2]))
