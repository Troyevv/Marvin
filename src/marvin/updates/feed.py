"""GitHub is a transport. Only the install's Ed25519 key authorizes an asset."""

from marvin.core.language import Notice, tr
import base64
import hashlib
import json
import re
import shutil
from pathlib import Path
from typing import Annotated, Literal

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from pydantic import BaseModel, ConfigDict, Field, model_validator

REPO = "Troyevv/Marvin"
VERSION = re.compile(r"v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-preview\.([1-9]\d*))?", re.ASCII)
MANIFEST = "marvin-update.json"
MARGIN = 256 * 1024**2


class UpdateError(ValueError):
    """Short diagnostic for the local update panel."""


def version_key(version):
    match = VERSION.fullmatch(version)
    if not match:
        raise UpdateError(Notice("updates.feed", "Invalid release version"))
    major, minor, patch, preview = match.groups()
    return int(major), int(minor), int(patch), preview is None, int(preview or 0)


class Release(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    protocol: Literal[1]
    product: Literal["MarvinApp"]
    platform: Literal["windows-x64"]
    version: Annotated[str, Field(max_length=48)]
    revision: Annotated[str, Field(pattern=r"^[0-9a-f]{40}$")]
    channel: Literal["Stable", "Preview"]
    filename: Annotated[str, Field(pattern=r"^MarvinApp-[a-zA-Z0-9.\-]+-full\.nupkg$", max_length=128)]
    size: Annotated[int, Field(gt=0, le=8 * 1024**3)]
    unpacked: Annotated[int, Field(gt=0, le=32 * 1024**3)]
    sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    changes: Annotated[list[Annotated[str, Field(min_length=1, max_length=1000)]], Field(min_length=1, max_length=40)]

    @model_validator(mode="after")
    def identity(self):
        if version_key(self.version)[3] != (self.channel == "Stable"):
            raise UpdateError(Notice("updates.feed", "Channel and version mismatch"))
        return self


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def signed_release(raw, signature, key):
    Ed25519PublicKey.from_public_bytes(base64.b64decode(key.strip(), validate=True)).verify(
        base64.b64decode(signature.strip(), validate=True), raw
    )
    return Release.model_validate_json(raw)


def check_space(directory, required):
    free = shutil.disk_usage(directory).free
    if free < required + MARGIN:
        raise UpdateError(Notice("updates.feed", "Insufficient space. Need {0} MiB, available {1} MiB.", (required + MARGIN) // 1048576, free // 1048576))


def github_url(request):
    host = request.url.host or ""
    if request.url.scheme != "https" or not (host in {"api.github.com", "github.com"} or host.endswith(".githubusercontent.com")):
        raise UpdateError(Notice("updates.feed", "Invalid release file address"))


def github_proxy():
    from marvin.core.config import load
    from .transaction import PROFILE

    try:
        route = load(PROFILE).route
    except (OSError, ValueError) as exc:
        raise UpdateError(Notice("updates.feed", "Could not read GitHub route. Check Marvin settings.")) from exc
    return None if route.mode == "direct" else route.url()


def client():
    return httpx.Client(proxy=github_proxy(), trust_env=False, follow_redirects=True, timeout=30,
                        headers={"User-Agent": "Marvin-Updater"},
                        event_hooks={"request": [github_url]})


def asset_url(tag, name):
    return f"https://github.com/{REPO}/releases/download/{tag}/{name}"


def small(http, url, limit, cache=None):
    data = bytearray()
    cached = cache.get(url) if cache is not None else None
    headers = {"If-None-Match": cached[0]} if cached else {}
    with http.stream("GET", url, headers=headers) as response:
        if response.status_code == 304 and cached:
            return cached[1]
        response.raise_for_status()
        for block in response.iter_bytes(32768):
            data.extend(block)
            if len(data) > limit:
                raise UpdateError(Notice("updates.feed", "Release metadata too large"))
        etag = response.headers.get("etag")
        if cache is not None and etag and (url in cache or len(cache) < 5):
            cache[url] = etag, bytes(data)
    return bytes(data)


def http_reason(response):
    """Only explicit API response evidence identifies exhausted primary quota."""
    if response.status_code in (403, 429) and response.request.url.host == "api.github.com":
        if response.headers.get("X-RateLimit-Remaining", "").strip() == "0":
            return "api_quota"
        if response.status_code == 429 or response.headers.get("Retry-After", "").isdigit():
            return "rate_limited"
    return "forbidden" if response.status_code == 403 else "http"


def discover(http, current, channel, key, cache=None):
    candidates = []
    for page in range(1, 1001):
        rows = json.loads(small(http, f"https://api.github.com/repos/{REPO}/releases?per_page=100&page={page}", 8 * 1024**2, cache))
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise UpdateError(Notice("updates.feed", "Invalid GitHub release list"))
        for row in rows:
            tag = row["tag_name"]
            if row["draft"] or not VERSION.fullmatch(tag) or version_key(tag) <= version_key(current):
                continue
            stable = version_key(tag)[3]
            if stable == row["prerelease"] or (channel == "Stable" and not stable):
                continue
            names = {a["name"] for a in row["assets"]}
            if {MANIFEST, MANIFEST + ".sig"} <= names:
                candidates.append((version_key(tag), tag, names))
        if len(rows) < 100:
            break
    else:
        raise UpdateError(Notice("updates.feed", "Release list exceeds verification limit"))
    if not candidates:
        return None
    _, tag, names = max(candidates, key=lambda item: item[0])
    raw = small(http, asset_url(tag, MANIFEST), 65536)
    sig = small(http, asset_url(tag, MANIFEST + ".sig"), 128)
    release = signed_release(raw, sig, key)
    if release.version != tag or release.filename not in names:
        raise UpdateError(Notice("updates.feed", "Release contents differ from manifest"))
    return release, raw, sig


def download(http, release, directory, progress, cancelled, *, verifying=None):
    check_space(directory, release.size + release.unpacked)
    target = directory / release.filename
    partial = target.with_suffix(".part")
    received = 0
    try:
        with partial.open("wb") as stream, http.stream("GET", asset_url(release.version, release.filename)) as response:
            response.raise_for_status()
            for chunk in response.iter_bytes(262144):
                if cancelled.is_set():
                    raise InterruptedError(tr("updates.feed", "Download cancelled"))
                received += len(chunk)
                if received > release.size:
                    raise UpdateError(Notice("updates.feed", "Package size differs from signed size"))
                stream.write(chunk)
                progress(received)
        if verifying:
            verifying()
        if received != release.size or digest(partial) != release.sha256:
            raise UpdateError(Notice("updates.feed", "Package SHA-256 or size mismatch"))
        partial.replace(target)
    finally:
        partial.unlink(missing_ok=True)
    return target
