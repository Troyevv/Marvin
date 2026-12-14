"""Development profile selection and explicit, offline, portable profile seeds."""

from marvin.core.language import tr

from contextlib import closing, contextmanager
from hashlib import sha256
import os
from hashlib import file_digest
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from typing import Literal

import pysqlite3 as sql
from pydantic import Field
from PySide6.QtCore import QLockFile

from .core import language
from .core.catalog import CATALOG
from .core.config import (
    Model,
    Route,
    Settings,
    atomic_write,
    load,
    prepare_profile,
    save,
)
from .core.storage import Store, snapshot
from .mcp.policy import PolicyFiles
from .ui.preferences import Preferences


def profile_home():
    return (
        Path(os.environ.get("LOCALAPPDATA", Path.home() / ".local" / "share"))
        / "Marvin"
    )


def legacy_profile():
    checkout = os.path.normcase(str(Path(__file__).resolve().parent))
    return profile_home() / ("dev-" + sha256(os.fsencode(checkout)).hexdigest()[:12])


def git_output(checkout, *args):
    try:
        p = subprocess.run(
            ["git", "-C", str(checkout), *args],
            capture_output=True,
            timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except FileNotFoundError:
        return None
    if p.returncode:
        return None
    return os.fsdecode(p.stdout.rstrip(b"\r\n"))


def branch_profile(checkout):
    checkout = Path(checkout).resolve()
    common = git_output(
        checkout, "rev-parse", "--path-format=absolute", "--git-common-dir"
    )
    if common:
        ref = git_output(checkout, "symbolic-ref", "--quiet", "HEAD")
        if not ref:
            commit = git_output(checkout, "rev-parse", "--verify", "HEAD")
            if not commit:
                raise ValueError(
                    tr("dev_profiles", "Could not identify development revision. Specify --profile.")
                )
            ref = "detached-" + commit
        identity = os.path.normcase(str(Path(common).resolve()))
    else:
        if any((p / ".git").exists() for p in (checkout, *checkout.parents)):
            raise ValueError(
                tr("dev_profiles", "Could not identify Git branch. Check Git or specify --profile.")
            )
        return legacy_profile()
    label = (
        re.sub(r"[^a-zA-Z0-9_-]+", "-", ref.removeprefix("refs/heads/")).strip("-")[:48]
        or "branch"
    )
    digest = sha256(os.fsencode(identity) + b"\x00" + os.fsencode(ref)).hexdigest()[:20]
    return profile_home() / "dev" / (label + "-" + digest)


def overlap(a, b):
    return a.is_relative_to(b) or b.is_relative_to(a)


def dev_destination(path):
    path = Path(path).resolve()
    if any(overlap(path, (profile_home() / name).resolve()) for name in ("user", "installed", "updates")):
        raise ValueError(
            tr("dev_profiles", "Installed Marvin profile reserved. Choose a separate development profile.")
        )
    return path


class Seed(Model):
    language: Literal["ru", "en"] = "ru"
    version: Literal[1] = 1
    route: Route
    appearance: Preferences | None = None
    permanent_grants: dict[str, str]
    modules: dict[str, bool]
    edgpt_sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


def file_hash(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


@contextmanager
def new_directory(destination):
    if os.path.lexists(destination):
        raise ValueError(
            tr("dev_profiles", "Directory exists. Choose a new directory: {0}").format(destination)
        )
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        dir=destination.parent, prefix=".marvin-profile-"
    ) as work:
        staged = Path(work) / "profile"
        prepare_profile(staged)
        yield staged
        if os.path.lexists(destination):
            raise ValueError(tr("dev_profiles", "Another instance already created the profile"))
        staged.rename(destination)


def existing(source, filename):
    path = source / filename
    if os.path.lexists(path):
        resolved = path.resolve(strict=True)
        if resolved != path or not path.is_file() or path.stat().st_nlink != 1:
            raise ValueError(
                tr("dev_profiles", "Profile file is not an independent regular file: ") + filename
            )
        return path
    return None


def edgpt_version(db):
    schema = CATALOG.schemas.get("edgpt")
    if schema is None:
        raise ValueError(tr("dev_profiles", "Install EDGPT to transfer the archive."))
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if db.execute("PRAGMA application_id").fetchone()[0] != schema[0] or version < 1:
        raise ValueError(
            tr("dev_profiles", "Copy contains an invalid EDGPT database ID or version")
        )
    return version


def export_seed(source, destination):
    source = Path(source).resolve(strict=True)
    destination = dev_destination(destination)
    if overlap(source, destination) or not existing(source, "core.sqlite"):
        raise ValueError(tr("dev_profiles", "Specify a Marvin profile and a new separate backup directory"))
    lock = QLockFile(str(source / "runtime.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(0):
        raise ValueError(
            tr("dev_profiles", "Close Marvin using the source profile before making a consistent copy.")
        )
    try:
        for name in (
            "settings.json",
            "access-policy.json",
            "access-policy.modules.json",
        ):
            existing(source, name)
        with closing(
            sql.connect((source / "core.sqlite").as_uri() + "?mode=ro", uri=True)
        ) as core:
            if (
                core.execute("PRAGMA application_id").fetchone()[0]
                != CATALOG.schemas["core"][0]
            ):
                raise ValueError(tr("dev_profiles", "No Marvin Core database in source directory"))
            modules = {}
            if core.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='module_policy'"
            ).fetchone():
                modules = {
                    name: bool(enabled)
                    for name, enabled in core.execute(
                        "SELECT name,enabled FROM module_policy"
                    )
                    if name in CATALOG.modules and name != "core" and enabled in (0, 1)
                }
        policy = PolicyFiles(source / "access-policy.json", CATALOG.bindings)
        with new_directory(destination) as staged:
            db_path = existing(source, "edgpt.sqlite")
            checksum = None
            if db_path:
                with closing(
                    sql.connect(db_path.as_uri() + "?mode=ro", uri=True)
                ) as db:
                    edgpt_version(db)
                    snapshot(db, staged / "edgpt.sqlite")
                checksum = file_hash(staged / "edgpt.sqlite")
            appearance = existing(source, "appearance.json")
            seed = Seed(
                language=language.resolve(source),
                modules=modules,
                route=load(source).route,
                appearance=Preferences.model_validate_json(appearance.read_bytes())
                if appearance
                else None,
                permanent_grants={
                    g: CATALOG.bindings[g] for g in sorted(policy.allowed)
                },
                edgpt_sha256=checksum,
            )
            atomic_write(
                staged / "dev-seed.json", seed.model_dump_json(indent=2).encode()
            )
    finally:
        lock.unlock()


def initialize_from_seed(source, destination):
    source = Path(source).resolve(strict=True)
    destination = dev_destination(destination)
    if overlap(source, destination):
        raise ValueError(
            tr("dev_profiles", "Keep the backup and new profile in separate directories")
        )
    manifest = existing(source, "dev-seed.json")
    if not manifest:
        raise ValueError(
            tr("dev_profiles", "A consistent copy from --export-dev-seed is required")
        )
    seed = Seed.model_validate_json(manifest.read_bytes())
    db = existing(source, "edgpt.sqlite")
    if bool(db) != bool(seed.edgpt_sha256):
        raise ValueError(tr("dev_profiles", "EDGPT backup contents changed"))
    with new_directory(destination) as staged:
        if db:
            copied = staged / "edgpt.sqlite"
            shutil.copyfile(db, copied)
            if file_hash(copied) != seed.edgpt_sha256:
                raise ValueError(tr("dev_profiles", "EDGPT backup checksum mismatch"))
            with closing(sql.connect(copied.as_uri() + "?mode=ro", uri=True)) as reader:
                if edgpt_version(reader) > len(CATALOG.schemas["edgpt"][1]):
                    raise ValueError(
                        tr("dev_profiles", "EDGPT archive created by a newer version. Choose a compatible branch or earlier backup.")
                    )
            with closing(Store(staged, "edgpt")) as store:
                store.verify()
        with closing(Store(staged, "core")) as core:
            core.run(
                lambda db: db.executemany(
                    "INSERT INTO module_policy(name,enabled) VALUES(?,?)",
                    [
                        (n, int(v))
                        for n, v in seed.modules.items()
                        if n in CATALOG.modules and n != "core"
                    ],
                )
            )
        save(staged, Settings(route=seed.route))
        language.save(staged, seed.language)
        if seed.appearance:
            atomic_write(
                staged / "appearance.json",
                seed.appearance.model_dump_json(indent=2).encode(),
            )
        grants = {
            g
            for g, binding in seed.permanent_grants.items()
            if CATALOG.bindings.get(g) == binding
        }
        PolicyFiles(staged / "access-policy.json", CATALOG.bindings).save(grants)
    return sorted(seed.permanent_grants.keys() - grants)
