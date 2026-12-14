"""Private Runtime settings. Backup of a database cannot restore an API key."""

import base64
from typing import Literal
from uuid import uuid4

from pydantic import Field, model_validator

from marvin.core.config import atomic_write, protect_key, unprotect_key
from marvin.pr_testing.isolation import is_test_profile

from .fx import Preferences
from .models import AppId, Country, Model, NewsType


class Profile(Model):
    steam_id: str = Field(repr=False, pattern=r"^76561[0-9]{12}$")
    country: Country = "KZ"
    language: Literal["russian", "english", "german", "japanese"] = "russian"
    library: bool = False
    wishlist: bool = False
    store: bool = False
    news: bool = False
    interests: tuple[AppId, ...] = Field((), max_length=100)
    folders: tuple[str, ...] = Field((), max_length=16)
    activity: bool = False
    alerts: bool = False
    notify_news: tuple[NewsType, ...] = ()
    fx: Preferences = Preferences()

    @model_validator(mode="after")
    def valid(self):
        if not 76561197960265728 < int(self.steam_id) < 76561202255233024:
            raise ValueError("invalid_account")
        if self.activity and not self.folders:
            raise ValueError("missing_library")
        return self

    @property
    def region(self):
        return self.country + "." + self.language


class Connection(Model):
    profile: Profile
    scope: str
    generation: str = Field(default_factory=lambda: uuid4().hex)
    configured: float
    sealed: str | None = Field(None, repr=False)

    def secret(self):
        if not self.sealed:
            return None
        return unprotect_key(base64.b64decode(self.sealed, validate=True))


def settings_path(root):
    return root / ("steam-lab.dpapi" if is_test_profile(root) else "steam.dpapi")


def save(root, connection):
    path = settings_path(root)
    if connection is None:
        path.unlink(missing_ok=True)
    else:
        atomic_write(path, protect_key(connection.model_dump_json()))


def load(root):
    path = settings_path(root)
    if path.exists():
        return Connection.model_validate_json(unprotect_key(path.read_bytes()))
