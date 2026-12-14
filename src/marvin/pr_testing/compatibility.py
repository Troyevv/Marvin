"""Read the declarative Store limits of a verified Portable without executing it."""

from marvin.core.language import tr
import ast
from contextlib import closing
from pathlib import Path
import shutil
import tempfile

import pysqlite3 as sql

from marvin.core.storage import SCHEMAS
from marvin.updates import transaction as tx


class StorageError(ValueError):
    """Only locally constructed text with trusted store names and numbers."""


def module_name(name):
    return {"core": "Core", "system": "System", "dot": "Dot", "edgpt": "EDGPT", "codex": "Codex", "media": tr("pr_testing.compatibility", "Media")}.get(name, tr("pr_testing.compatibility", "Module"))


def schema_limit(package, name):
    # Store accepts versions up to len(migrations). The Manifest revision is
    # unrelated. Accept only the explicit tuple layout of shipped descriptors.
    source = package / name / ("schema.py" if name in {"core", "dot"} else "descriptor.py")
    variable = {"core": "CORE_SCHEMA", "system": "SYSTEM_SCHEMA"}.get(name, "SCHEMA")
    try:
        if source.stat().st_size > 1024**2:
            return None
        nodes = ast.parse(source.read_bytes()).body
    except (OSError, ValueError, SyntaxError, RecursionError):
        return None
    definitions = [n.value for n in nodes if isinstance(n, ast.Assign) and len(n.targets) == 1
                   and isinstance(n.targets[0], ast.Name) and n.targets[0].id == variable]
    if len(definitions) != 1:
        return None
    match definitions[0]:
        case ast.Tuple(elts=[ast.Constant(value=identity), ast.Tuple(elts=steps)]):
            if (type(identity) is int and steps
                    and all(isinstance(step, (ast.Tuple, ast.Name)) for step in steps)):
                return identity, len(steps)
    return None


def read_version(path):
    # immutable ignores WAL. Use it only for a standalone main file, so a
    # closed WAL-mode database cannot acquire new sidecars in the donor.
    wal = Path(str(path) + "-wal")
    shm = Path(str(path) + "-shm")
    tx.ordinary(path)
    if wal.exists():
        tx.ordinary(wal)
        if not shm.exists():
            # SQLite may need to rebuild the WAL index. Never do so in place.
            with tempfile.TemporaryDirectory() as tmp:
                copy = Path(tmp) / path.name
                shutil.copyfile(path, copy)
                shutil.copyfile(wal, str(copy) + "-wal")
                return inspect(copy)
        tx.ordinary(shm)
        return inspect(path)
    result = inspect(path, immutable=True)
    if wal.exists():
        if not shm.exists():
            raise StorageError(tr("pr_testing.compatibility", "Profile changed during check."))
        return inspect(path)
    return result


def inspect(path, immutable=False):
    uri = path.resolve().as_uri() + "?mode=ro" + ("&immutable=1" if immutable else "")
    with closing(sql.connect(uri, uri=True, timeout=2)) as db:
        db.execute("BEGIN")
        return (db.execute("PRAGMA application_id").fetchone()[0],
                db.execute("PRAGMA user_version").fetchone()[0])


def preflight(build, bundle):
    package = bundle / "python/Lib/site-packages/marvin"
    unknown = []
    for name in SCHEMAS:
        path = tx.PROFILE / (name + ".sqlite")
        if not path.exists():
            continue
        label = module_name(name)
        limit = schema_limit(package, name)
        if limit is None:
            unknown.append(label)
            continue
        try:
            identity, current = read_version(path)
        except (OSError, sql.Error, ValueError) as exc:
            raise StorageError(tr("pr_testing.compatibility", "Could not read {0} storage version. Check profile access.").format(label)) from exc
        expected, maximum = limit
        if current > maximum:
            raise StorageError(tr("pr_testing.compatibility", "Build {0} supports {1} up to version {2}. Your profile has version {3}. Select a newer build.").format(build.version, label, maximum, current))
        if identity != expected:
            # Includes legacy identities. Only the Store owner may migrate them.
            unknown.append(label)
    if unknown:
        return (tr("pr_testing.compatibility", "Could not verify storage compatibility ") + ", ".join(unknown)
                + tr("pr_testing.compatibility", ". We’ll check after starting on a copy. On failure, production Marvin will return."))
    return ""
