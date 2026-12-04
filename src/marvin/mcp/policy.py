"""Portable v1 grants and versioned, locally reviewed module grants for one profile."""

import hashlib
import os
from uuid import uuid4
from pathlib import Path

from pydantic import ConfigDict, Field

from marvin.core.config import Model, atomic_write

# Frozen contract understood by every unpatched reader from R1.4 onward.
PORTABLE = ("read", "image", "write", "message", "jobs", "operations", "edgpt_read")


# Historical semantics of published builds. Unknown extensions require a local decision.
LEGACY_BINDINGS = {
    "read": "core/1/read", "image": "desktop/1/capture", "write": "core/1/write",
    "message": "core/1/write", "jobs": "core/1/write", "operations": "system/1/control",
    "edgpt_read": "edgpt/1/read", "codex": "codex/1/delegate",
    "desktop_metadata": "desktop/1/read", "desktop_capture": "desktop/1/capture",
    "dot_read": "dot/1/read", "dot_publish": "dot/1/write", "dot_notify": "dot/1/notify",
    "dot_events": "dot/1/disclose", "dot_image": "dot/1/capture",
}


class GrantPolicy(Model):
    model_config = ConfigDict(extra="allow")
    version: int = Field(default=1, strict=True, ge=1, le=1)
    allowed: list[str] = Field(default_factory=list)


class PortableIdentities(Model):
    # Earlier v3 writers preserve unknown fields but cannot update this binding.
    base_revision: str
    grant_ids: dict[str, str]


class ModulePolicy(Model):
    model_config = ConfigDict(extra="allow")
    grant_ids: dict[str, str] = Field(default_factory=dict)
    portable_identities: PortableIdentities | None = None
    bindings: dict[str, str] = Field(default_factory=dict)
    version: int = Field(strict=True, ge=2, le=3)
    base_revision: str | None
    allowed: list[str]
    inactive: list[str]


def read_base(path):
    try:
        with path.open("rb") as stream:
            raw = stream.read()
            stat = os.fstat(stream.fileno())
    except FileNotFoundError:
        return None, None
    # An old runtime can replace even identical JSON on "revoke all". Bind module
    # approvals to the particular replacement, not just its list of common grants.
    revision = f"{stat.st_ino}:{stat.st_mtime_ns}:{hashlib.sha256(raw).hexdigest()}"
    return raw, revision


class PolicyFiles:
    def __init__(self, path: Path, known):
        self.path = path
        self.module_path = path.with_name("access-policy.modules.json")
        self.raw, self.revision = read_base(path)
        legacy = (
            GrantPolicy.model_validate_json(self.raw)
            if self.raw is not None
            else GrantPolicy()
        )
        self.base_extras = legacy.model_extra or {}
        self.legacy = set(legacy.allowed)
        try:
            self.saved = ModulePolicy.model_validate_json(self.module_path.read_bytes())
        except FileNotFoundError:
            self.saved = None

        self.bindings = dict(known)
        known = self.known = set(self.bindings)
        legacy_known = {g for g in known if LEGACY_BINDINGS.get(g) == self.bindings[g]}
        self.allowed = self.legacy & legacy_known
        self.inactive = self.legacy - legacy_known
        self.needs_migration = bool(self.inactive or self.legacy.difference(PORTABLE))
        if self.saved is not None:
            self.inactive.update(self.saved.inactive)
            extensions = set(self.saved.allowed)
            bindings = LEGACY_BINDINGS if self.saved.version == 2 else self.saved.bindings
            self.inactive.update(g for g in extensions if g not in known or bindings.get(g) != self.bindings[g])
            if self.revision is None or self.saved.base_revision != self.revision:
                # The old writer has no way to distinguish a global revoke from a
                # regular edit. Retain the names and require fresh local consent.
                self.inactive.update(extensions | self.legacy.difference(PORTABLE))
            else:
                self.allowed.update(extensions & known)
            self.inactive.update(extensions - known)
            self.needs_migration |= bool(extensions & self.inactive)
        self.allowed.difference_update(self.inactive)
        # Bind even a portable grant's durable identity to the exact base revision.
        # A legacy writer may revoke and reissue the same name between two starts.
        self.grant_ids = (
            {g: key for g, key in self.saved.grant_ids.items() if g in self.allowed and key}
            if self.saved and self.revision is not None and self.saved.base_revision == self.revision
            else {}
        )

        if self.saved and (portable := self.saved.portable_identities):
            if self.saved.base_revision == self.revision == portable.base_revision:
                self.grant_ids.update({g: key for g, key in portable.grant_ids.items()
                                       if key and g in self.allowed and g in PORTABLE and g in self.legacy})

    def save(self, allowed, reviewed=None, *, materialize_identity=None):
        allowed = set(allowed)
        if not allowed <= self.known or (
            reviewed is not None and reviewed not in self.known
        ):
            raise ValueError("invalid_policy")
        inactive = self.inactive - {reviewed}
        allowed.difference_update(inactive)
        base = [grant for grant in PORTABLE if grant in allowed and self.bindings[grant] == LEGACY_BINDINGS[grant]]
        extensions = allowed.difference(base)
        portable_bytes = GrantPolicy(allowed=base, **self.base_extras).model_dump_json().encode()
        # The legacy writers use indented JSON. Normalize before binding any
        # active module grant so their rewrite is detectable even on a volume
        # with coarse timestamps and no stable file index.
        replace_base = (
            self.raw is None
            or set(base) != self.legacy
            or (bool(extensions) and self.raw != portable_bytes)
        )
        if self.legacy.difference(PORTABLE):
            backup = self.path.with_name("access-policy.before-v2.json")
            if not backup.exists():
                atomic_write(backup, self.raw)
        if replace_base:
            if self.saved is not None or extensions or inactive:
                # Write intent without authorizing anything new. A crash before
                # either subsequent rename leaves every extension recoverable but inert.
                staged = ModulePolicy(
                    version=3,
                    **(self.saved.model_extra or {} if self.saved else {}),
                    base_revision=None,
                    allowed=[],
                    inactive=sorted(
                        inactive | extensions | self.legacy.difference(PORTABLE)
                    ),
                )
                atomic_write(
                    self.module_path, staged.model_dump_json(indent=2).encode()
                )
            atomic_write(self.path, portable_bytes)
            _, self.revision = read_base(self.path)
        # The v3 field grant_ids belongs exclusively to extension grants. Old
        # runtimes reconstruct it on ANY policy edit, including a session grant.
        # Keep portable UUIDs in an optional independently revision-bound field.
        portable_ids = {g: self.grant_ids[g] for g in base if g in self.grant_ids}
        if materialize_identity in base and materialize_identity not in portable_ids:
            portable_ids[materialize_identity] = uuid4().hex
        if self.saved is not None or extensions or inactive or portable_ids:
            final = ModulePolicy(
                version=3,
                    **(self.saved.model_extra or {} if self.saved else {}),
                base_revision=self.revision,
                grant_ids={g: self.grant_ids.get(g) or uuid4().hex for g in extensions},
                portable_identities=(PortableIdentities(base_revision=self.revision, grant_ids=portable_ids)
                                     if portable_ids else None),
                allowed=sorted(extensions),
                bindings={g: self.bindings[g] for g in extensions},
                inactive=sorted(inactive),
            )
            if replace_base or final != self.saved:
                atomic_write(self.module_path, final.model_dump_json(indent=2).encode())
        return allowed
