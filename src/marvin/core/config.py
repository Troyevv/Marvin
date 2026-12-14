"""Versioned profile settings. Only the runtime replaces settings.json."""

from marvin.core.language import tr

import ipaddress
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)


class Route(Model):
    mode: Literal["direct", "http", "socks5"] = "direct"
    host: str = "127.0.0.1"
    port: int = Field(1080, ge=1, le=65535)

    @field_validator("host")
    @classmethod
    def valid_host(cls, value):
        try:
            return str(ipaddress.ip_address(value))
        except ValueError:
            if len(value) > 253 or not all(
                re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label)
                for label in value.split(".")
            ):
                raise ValueError(tr("core.config", "Enter an IP address or host name without scheme or path"))
            return value

    def url(self):
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"{self.mode}://{host}:{self.port}"


class CodexRoute(Route):
    mode: Literal["inherit", "direct", "http", "socks5"] = "inherit"
    port: int = Field(9090, ge=1, le=65535)

    def resolve(self, inherited):
        return inherited if self.mode == "inherit" else Route(**self.model_dump())


class Settings(Model):
    version: Literal[1] = 1
    tunnel_id: str = Field("", pattern=r"^(?:tunnel_[a-zA-Z0-9_-]{1,128})?$")
    client_path: str = Field("tunnel-client", min_length=1, max_length=1024)
    route: Route = Field(default_factory=Route)
    connect_at_start: bool = False


def atomic_write(path: Path, data: bytes):
    fd, name = tempfile.mkstemp(dir=path.parent, prefix="." + path.name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


class StoredRoute(Route):
    model_config = ConfigDict(extra="allow")


class StoredSettings(Settings):
    model_config = ConfigDict(extra="allow")
    route: StoredRoute = Field(default_factory=StoredRoute)


def load(profile: Path):
    try:
        stored = StoredSettings.model_validate_json((profile / "settings.json").read_bytes())
    except FileNotFoundError:
        return Settings()
    data = stored.model_dump(include=set(Settings.model_fields))
    data["route"] = stored.route.model_dump(include=set(Route.model_fields))
    if stored.tunnel_id and "connect_at_start" not in stored.model_fields_set:
        data["connect_at_start"] = True
    return Settings.model_validate(data)


def save(profile: Path, settings: Settings):
    path = profile / "settings.json"
    data = settings.model_dump()
    if path.exists():
        previous = path.read_bytes()
        stored = StoredSettings.model_validate_json(previous)
        data = (stored.model_extra or {}) | data
        data["route"] = (stored.route.model_extra or {}) | data["route"]
        atomic_write(profile / "settings.previous.json", previous)
    atomic_write(path, json.dumps(data, ensure_ascii=False, indent=2).encode())


def repair_settings(profile, confirm, revoke):
    """An interactive owner can recover configuration independently of profile data."""
    path = profile / "settings.json"
    try:
        load(profile)
        return
    except ValueError:
        damaged = path.read_bytes()
    try:
        backup = (profile / "settings.previous.json").read_bytes()
        StoredSettings.model_validate_json(backup)
    except (FileNotFoundError, ValueError):
        backup = None
    action = (tr("core.config", "Restore previous connection settings while disconnected?") if backup is not None
              else tr("core.config", "Start Marvin locally and set up the connection again?"))
    previous = json.loads(backup) if backup is not None else {}
    if previous.get("tunnel_id"):
        action += tr("core.config", " Previous connection permissions will be revoked for safety. You can grant them again.")
    if not confirm(tr("core.config", "Could not read connection settings. ") + action +
                   tr("core.config", " The damaged file will be kept. History and module settings remain in the profile.")):
        raise ValueError(tr("core.config", "Connection recovery deferred."))
    atomic_write(profile / f"settings.damaged-{uuid4().hex}.json", damaged)
    if previous.get("tunnel_id"):
        revoke()
    previous["connect_at_start"] = False
    atomic_write(path, json.dumps(previous).encode())


def prepare_profile(profile: Path):
    profile.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name != "nt":
        if profile.stat().st_uid != os.getuid():
            raise PermissionError(tr("core.config", "Profile belongs to another user"))
        profile.chmod(0o700)
        return
    import ntsecuritycon
    import win32api
    import win32con
    import win32security as sec

    token = sec.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
    sid = sec.GetTokenInformation(token, sec.TokenUser)[0]
    acl = sec.ACL()
    acl.AddAccessAllowedAceEx(sec.ACL_REVISION, 3, ntsecuritycon.FILE_ALL_ACCESS, sid)
    sec.SetNamedSecurityInfo(
        str(profile),
        sec.SE_FILE_OBJECT,
        sec.DACL_SECURITY_INFORMATION | sec.PROTECTED_DACL_SECURITY_INFORMATION,
        None,
        None,
        acl,
        None,
    )


def key_path(profile, tunnel_id):
    return profile / ("key-" + tunnel_id + ".dpapi")


def protect_key(key):
    if os.name != "nt":
        raise ValueError(tr("core.config", "Set CONTROL_PLANE_API_KEY before starting in this environment"))
    import win32crypt

    import pywintypes

    try:
        return win32crypt.CryptProtectData(key.encode(), "Marvin", None, None, None, 1)
    except (pywintypes.error, OSError) as exc:
        raise ValueError(
            tr("core.config", "Tunnel key — could not protect or save the key in this Windows profile.")
        ) from exc


def remember_key(profile, tunnel_id, key):
    if key:
        atomic_write(key_path(profile, tunnel_id), protect_key(key))


def read_key(profile, tunnel_id, fallback, sealed=None):
    path = key_path(profile, tunnel_id)
    if os.name == "nt" and (sealed or path.exists()):
        import win32crypt

        import pywintypes

        try:
            return win32crypt.CryptUnprotectData(
                sealed or path.read_bytes(), None, None, None, 1
            )[1].decode()
        except (pywintypes.error, OSError, UnicodeError) as exc:
            raise ValueError(
                tr("core.config", "Tunnel key — Windows could not open this user’s saved key.")
            ) from exc
    if not fallback:
        raise ValueError(tr("core.config", "Enter tunnel key in Settings"))
    return fallback
