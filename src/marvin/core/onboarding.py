"""Profile-owned first-run progress. Secrets and access decisions have their own owners."""
import base64
import os
import platform
import sys
from uuid import uuid4
from contextvars import ContextVar
from pathlib import Path
from typing import Literal

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from pydantic import BaseModel, ConfigDict, Field

from marvin.dev_profiles import profile_home

from .connection_timing import measure
from .models import now
from .config import Settings, atomic_write, key_path, load, save

project_preview = ContextVar("project_preview", default=False)

Step = Literal["welcome", "account", "key", "connecting", "plugin", "test", "ready"]
Mode = Literal["new", "active", "paused", "local", "connected", "existing"]


class Progress(BaseModel):
    model_config = ConfigDict(extra="allow", strict=True)
    version: Literal[1] = 1
    step: Step = "welcome"
    mode: Mode = "existing"
    last_chat_check: str = ""


class Onboarding:
    def __init__(self, profile: Path, *, first_open=False):
        self.path = profile / "onboarding.json"
        self.installed = user_profile(profile)
        self.system = f"{platform.system()} {platform.release()} · {platform.machine()}"
        self.unsupported_windows = os.name == "nt" and (
            sys.getwindowsversion().major < 10 or platform.machine().lower() not in {"amd64", "x86_64"}
        )
        self.problem = ""
        self.revision = 0
        self.local_ready = False
        self.auto_open = not bool(os.environ.get("MARVIN_UPDATE_PROBE"))
        self.progress = Progress()
        try:
            self.progress = Progress.model_validate_json(self.path.read_bytes())
        except FileNotFoundError:
            if first_open and not any(profile.glob("*.sqlite")) and not any(
                (profile / name).exists() for name in ("settings.json", "access-policy.json", "appearance.json")
            ):
                self.save("welcome", "new")
        except (OSError, ValueError):
            self.problem = "Не удалось прочитать ход настройки. Настройки подключения и данные доступны отдельно."

    def save(self, step: Step, mode: Mode):
        if self.problem:
            raise ValueError(self.problem)
        proposed = self.progress.model_copy(update={"step": step, "mode": mode})
        if mode == "connected":
            proposed.last_chat_check = now()
        atomic_write(self.path, proposed.model_dump_json().encode())
        self.progress = proposed
        self.revision += 1

    def restart(self):
        if self.problem:
            atomic_write(self.path.with_name(f"onboarding.previous-{uuid4().hex}.json"), self.path.read_bytes())
            self.problem = ""
        self.save("welcome", "active")

    def view(self):
        return {"revision": self.revision, "auto_open": self.auto_open, "step": self.progress.step, "mode": self.progress.mode, "problem": self.problem,
                "last_chat_check": self.progress.last_chat_check, "local_ready": self.local_ready, "system": self.system,
                "installed": self.installed, "unsupported_windows": self.unsupported_windows}

    async def probe(self, port):
        async with httpx.AsyncClient(trust_env=False, timeout=4) as http:
            async with streamable_http_client(f"http://127.0.0.1:{port}/mcp", http_client=http) as (reader, writer, _):
                async with ClientSession(reader, writer) as session:
                    with measure("gateway_initialize"):
                        await session.initialize()
                    with measure("gateway_tools"):
                        catalog = await session.list_tools()
                    return any(tool.name == "marvin_get_status" for tool in catalog.tools)


def user_profile(profile):
    if os.name != "nt":
        return False
    root = profile_home()
    return profile.resolve() in {(root / "user").resolve(), (root / "installed/user").resolve()}


class ConnectionCommit(BaseModel):
    """Written after the candidate is verified. Startup can finish either file write."""
    settings: Settings
    sealed_key: str = Field(default="", max_length=16384)

    def publish(self, profile):
        if self.sealed_key:
            atomic_write(key_path(profile, self.settings.tunnel_id), base64.b64decode(self.sealed_key, validate=True))
        if load(profile) != self.settings:
            save(profile, self.settings)
        (profile / "connection-commit.json").unlink(missing_ok=True)


def recover_connection(profile):
    path = profile / "connection-commit.json"
    if path.exists():
        ConnectionCommit.model_validate_json(path.read_bytes()).publish(profile)
