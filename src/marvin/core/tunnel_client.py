"""Resolve an EDGPT-compatible executable and install the vetted fallback per profile."""

from marvin.core.language import tr

from contextlib import contextmanager
import hashlib
import os
import platform
import re
import shutil
import ssl
import subprocess
import tempfile
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path

import httpx

# A trust anchor for automatic installation only. External clients are probed by CLI.
RELEASE = "v0.0.21"
DIGESTS = {
    "windows": (
        "2faf80ae62b58485fcef534cd3f78cd8b82e71cb04d14c2a5c73dbb4eb6c575a",
        "e0b2f25d08f24a4ddb7a04f3d43b62f88d4b18a5b20f2e478295cd8f353f21e5",
    ),
    "linux": (
        "9e91a539e3ae1c436d499f216a1d7514b3c86cc7779032f41b2a05821d74b03a",
        "4919b37dc9da3dc6e39a78e271a6b6984c11b6f16b481d603b976f538a9ed87d",
    ),
}
# Official binaries whose SOCKS5 wire behavior is exercised in the CI matrix.
# Other binaries are eligible; only their local handshake needs observation.
SOCKS_TESTED = {
    "7a686d9e156dfe461d9751de6d0e7296c14040a4b3638f1b1527a2fa153e2196",
    "83f08fb39b1c154747debd31b81b65dd4ee834cacf5a073b6301b2688699bc76",
    *(binary_hash for _, binary_hash in DIGESTS.values()),
}
LIMIT = 128 * 1024 * 1024


@dataclass(frozen=True)
class Client:
    path: Path
    version: str
    source: str


def check_cancelled(cancel):
    if cancel.is_set():
        raise InterruptedError(tr("core.tunnel_client", "Connection cancelled"))


@contextmanager
def client_workspace(*, dir):
    with tempfile.TemporaryDirectory(dir=dir) as tmp:
        yield tmp


def cli(binary, args, env):
    from .ordinary import ordinary_access
    with ordinary_access():
        reply = subprocess.run(
            [str(binary), *args],
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=4,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    return reply.returncode, (reply.stdout + b"\n" + reply.stderr).decode(
        "utf8", errors="replace"
    )


def inspect_client(path, mode, env, source):
    version = tr("core.tunnel_client", "version unknown")
    command = "--version"
    try:
        try:
            code, output = cli(path, ["--version"], env)
        except subprocess.TimeoutExpired:
            code, output = 1, ""  # The version string is diagnostic only.
        if code == 0 and re.fullmatch(r"[A-Za-z0-9._+-]{1,80}", output.strip()):
            version = output.strip()
        elif code == 0 and (
            match := re.search(r"(?<![\w.])v?\d+\.\d+[.\w+-]*", output)
        ):
            version = match.group()[:80]
        run_flags = {"--profile", "--health.listen-addr"}
        if mode == "http":
            run_flags.add("--control-plane.http-proxy")
        for command, required in [
            (
                "init",
                {
                    "--profile",
                    "--tunnel-id",
                    "--mcp-server-url",
                    "--health-listen-addr",
                },
            ),
            ("run", run_flags),
        ]:
            code, help_text = cli(path, [command, "--help"], env)
            if code:
                raise ValueError(tr("core.tunnel_client", "command {0} --help exited with code {1}").format(command, code))
            flags = set(
                re.findall(
                    r"^\s*(?:-\w,\s*)?(--[\w.-]+)(?=[\s=]|$)", help_text, re.MULTILINE
                )
            )
            missing = sorted(required - flags)
            if missing:
                raise ValueError(
                    tr("core.tunnel_client", "missing options in command {0} ").format(command) + ", ".join(missing)
                )
    except InterruptedError:
        raise
    except subprocess.TimeoutExpired as exc:
        # A slow help invocation is not evidence that this executable lacks a flag.
        raise RuntimeError(
            tr("core.tunnel_client", "{0} ({1}, {2}): {3} --help check timed out. Reconnect.").format(path.name, version, source, command)
        ) from exc
    except OSError as exc:
        cause = exc.__cause__ or exc
        code = getattr(cause, "winerror", None) or getattr(cause, "errno", None)
        reason = tr("core.tunnel_client", "Access denied") if isinstance(exc, PermissionError) else tr("core.tunnel_client", "Startup error")
        detail = f"WinError {code}" if code else type(exc).__name__
        raise ValueError(f"{path.name} ({version}, {source}), {command}. {reason} ({detail}).") from exc
    except (ValueError, subprocess.SubprocessError) as exc:
        raise ValueError(f"{path.name} ({version}, {source}): {exc}") from exc
    return Client(path, version, source)


def edgpt_dirs():
    local = os.environ.get("LOCALAPPDATA")
    if os.name == "nt":
        import winreg

        # Inno Setup records the chosen per-user install location, including custom locations.
        key = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\{5E4518B7-B1AC-4F7D-A9B9-ED6FAF8A10D7}_is1"
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as entry:
                folder, _ = winreg.QueryValueEx(entry, "InstallLocation")
                if folder and Path(folder).is_absolute():
                    yield Path(folder) / "bin"
        except OSError:
            pass
    if local:
        yield Path(local) / "Programs" / "EDGPT" / "bin"


def candidates(configured, name):
    if configured not in ("tunnel-client", "tunnel-client.exe"):
        path = Path(configured).expanduser()
        yield (
            path
            if path.is_absolute()
            else Path(shutil.which(configured) or configured),
            tr("core.tunnel_client", "settings"),
        )
    for folder in edgpt_dirs():
        yield folder / name, "EDGPT"
    for entry in os.get_exec_path():
        if Path(entry).is_absolute():
            yield Path(entry) / name, "PATH"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def download(url, route, path, cancel, *, limit=LIMIT, timeout=120, report=None):
    def official(request):
        if request.url.scheme != "https" or request.url.host not in {
            "github.com",
            "release-assets.githubusercontent.com",
            "objects.githubusercontent.com",
        }:
            raise ValueError(tr("core.tunnel_client", "invalid GitHub redirect address"))

    proxy = None if route.mode == "direct" else route.url()
    until = time.monotonic() + timeout
    try:
        with (
            httpx.Client(
                proxy=proxy,
                verify=ssl.create_default_context(),
                trust_env=False,
                follow_redirects=True,
                timeout=8,
                event_hooks={"request": [official]},
            ) as client,
            client.stream("GET", url) as response,
            path.open("wb") as out,
        ):
            response.raise_for_status()
            length = response.headers.get("content-length", "")
            total = int(length) if length.isdecimal() else None
            for chunk in response.iter_bytes(64 * 1024):
                check_cancelled(cancel)
                if time.monotonic() > until or out.tell() + len(chunk) > limit:
                    raise ValueError(tr("core.tunnel_client", "download exceeded time or size limit"))
                out.write(chunk)
                if report:
                    report(out.tell(), total)
    except httpx.HTTPError as exc:
        code = (
            f"HTTP {exc.response.status_code}"
            if isinstance(exc, httpx.HTTPStatusError)
            else type(exc).__name__
        )
        raise ValueError(
            tr("core.tunnel_client", "GitHub Releases unavailable via {0} ({1}). Check GitHub access, VPN and selected proxy.").format(route.mode, code)
        ) from exc


def install(dest, system, route, cancel):
    if system not in DIGESTS or platform.machine().lower() not in {"amd64", "x86_64"}:
        raise ValueError(
            tr("core.tunnel_client", "no verified download for this platform. Choose an official client file.")
        )
    archive_hash, binary_hash = DIGESTS[system]
    dest.parent.mkdir(parents=True, exist_ok=True)
    url = f"https://github.com/openai/tunnel-client/releases/download/{RELEASE}/tunnel-client-{RELEASE}-{system}-amd64.zip"
    with client_workspace(dir=dest.parent) as tmp:
        archive = Path(tmp) / "release.zip"
        download(url, route, archive, cancel)
        if digest(archive) != archive_hash:
            raise ValueError(tr("core.tunnel_client", "archive SHA-256 mismatch"))
        staged = Path(tmp) / dest.name
        with zipfile.ZipFile(archive) as bundle:
            member = bundle.getinfo(dest.name)
            if not 0 < member.file_size <= LIMIT:
                raise ValueError(tr("core.tunnel_client", "invalid client file size"))
            with bundle.open(member) as src, staged.open("xb") as out:
                shutil.copyfileobj(src, out)
        if digest(staged) != binary_hash:
            raise ValueError(tr("core.tunnel_client", "executable SHA-256 mismatch"))
        check_cancelled(cancel)
        staged.chmod(0o700)
        os.replace(staged, dest)


def resolve(settings, profile, env, progress, cancel):
    system = platform.system().lower()
    name = "tunnel-client.exe" if system == "windows" else "tunnel-client"
    managed = profile / "clients" / RELEASE / name
    reasons = []
    seen = set()
    external = () if settings.client_path == "@marvin" else candidates(settings.client_path, name)
    for path, source in external:
        check_cancelled(cancel)
        if not path.is_file():
            if source == tr("core.tunnel_client", "settings"):
                reasons.append(tr("core.tunnel_client", "File {0} not found.").format(path.name))
            continue
        path = path.resolve()
        if path in seen or path == managed.resolve():
            continue
        seen.add(path)
        try:
            if system == "windows" and path.suffix.lower() != ".exe":
                raise ValueError(tr("core.tunnel_client", "Select an .exe file."))
            return inspect_client(path, settings.route.mode, env, source), reasons
        except ValueError as exc:
            reasons.append(str(exc))
    progress(tr("core.tunnel_client", "Checking Marvin client…"), reasons)
    source = tr("core.tunnel_client", "Marvin cache")
    try:
        if not (
            managed.is_file()
            and system in DIGESTS
            and digest(managed) == DIGESTS[system][1]
        ):
            progress(tr("core.tunnel_client", "Downloading verified tunnel-client from GitHub…"), reasons)
            check_cancelled(cancel)
            install(managed, system, settings.route, cancel)
            source = tr("core.tunnel_client", "Marvin download")
        check_cancelled(cancel)
        return inspect_client(managed, settings.route.mode, env, source), reasons
    except InterruptedError:
        raise
    except (ValueError, OSError, zipfile.BadZipFile, KeyError) as exc:
        raise ValueError(tr("core.tunnel_client", "Marvin client: {0}").format(exc)) from exc
