"""Check ordinary imports, including deferred ones, in the installed server wheel."""

import ast
from importlib import import_module
from importlib.metadata import distribution
from importlib.util import resolve_name
import unittest


# These imports belong to Windows-only branches of shared files. Keep exceptions
# scoped to the importing module so the server cannot silently depend on them.
WINDOWS_ONLY = {
    "marvin.core.config": {"ntsecuritycon", "pywintypes", "win32api", "win32con", "win32crypt", "win32security"},
    "marvin.core.modules": {"marvin.core.catalog", "marvin.mcp.desktop_tools"},
    "marvin.core.operations": {"marvin.core.markers"},
    "marvin.core.storage": {"marvin.core.catalog", "marvin.dot.service"},
    "marvin.mcp.access": {"marvin.core.catalog"},
}


def check_imports(module, source):
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [resolve_name("." * node.level + (node.module or ""), module.__package__)]
        else:
            continue
        for name in names:
            if name in WINDOWS_ONLY.get(module.__name__, ()):
                continue
            dependency = import_module(name)
            if isinstance(node, ast.ImportFrom) and hasattr(dependency, "__path__"):
                for alias in node.names:
                    if alias.name != "*" and not hasattr(dependency, alias.name):
                        import_module(f"{name}.{alias.name}")


class WheelTests(unittest.TestCase):
    def test_every_packaged_module_and_its_deferred_imports(self):
        for path in distribution("marvin-server").files:
            if path.suffix != ".py":
                continue
            parts = path.with_suffix("").parts
            name = ".".join(parts[:-1] if path.stem == "__init__" else parts)
            with self.subTest(module=name):
                check_imports(import_module(name), path.read_text(encoding="utf-8"))

    def test_missing_lazy_import_is_detected(self):
        module = import_module("marvin.core.storage")
        for statement in ("import marvin.core.omitted", "from .omitted import Example",
                          "from . import omitted", "from marvin.core import omitted"):
            with self.subTest(statement=statement), self.assertRaisesRegex(ModuleNotFoundError, "marvin.core.omitted"):
                check_imports(module, "def deferred():\n    " + statement)
