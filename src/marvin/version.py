"""Public version embedded by the Windows packager."""

from importlib.metadata import PackageNotFoundError, version
from pathlib import Path


def application_version():
    try:
        return Path(__file__).with_name("VERSION.txt").read_text(encoding="ascii").strip()
    except FileNotFoundError:
        try:
            return "v" + version("marvin")
        except PackageNotFoundError:
            return "dev"
