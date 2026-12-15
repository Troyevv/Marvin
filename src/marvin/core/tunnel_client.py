"""Resolve an EDGPT-compatible executable and install the vetted fallback per profile."""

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
from dataclasses import dataclass, replace
from pathlib import Path

import httpx

from .connection_timing import measure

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
    sha256: str = ""
    initial_poll: bool = False
    http_proxy: bool = False


def check_cancelled(cancel):
    if cancel.is_set():
        raise InterruptedError("Подключение отменено")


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
    version = "версия не сообщена"
    command = "--version"
    try:
        try:
            with measure("version"):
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
            with measure(command + "_help"):
                code, help_text = cli(path, [command, "--help"], env)
            if code:
                raise ValueError(f"команда {command} --help завершилась с кодом {code}")
            flags = set(
                re.findall(
                    r"^\s*(?:-\w,\s*)?(--[\w.-]+)(?=[\s=]|$)", help_text, re.MULTILINE
                )
            )
            missing = sorted(required - flags)
            if missing:
                raise ValueError(
                    f"в команде {command} отсутствуют параметры " + ", ".join(missing)
                )
    except InterruptedError:
        raise
    except subprocess.TimeoutExpired as exc:
        # A slow help invocation is not evidence that this executable lacks a flag.
        raise RuntimeError(
            f"{path.name} ({version}, {source}): истекло время проверки {command} --help. Повторите подключение."
        ) from exc
    except OSError as exc:
        cause = exc.__cause__ or exc
        code = getattr(cause, "winerror", None) or getattr(cause, "errno", None)
        reason = "Доступ запрещён" if isinstance(exc, PermissionError) else "Ошибка запуска"
        detail = f"WinError {code}" if code else type(exc).__name__
        raise ValueError(f"{path.name} ({version}, {source}), {command}. {reason} ({detail}).") from exc
    except (ValueError, subprocess.SubprocessError) as exc:
        raise ValueError(f"{path.name} ({version}, {source}): {exc}") from exc
    # The last help command is run. Keep only the capabilities we use.
    return Client(path, version, source, initial_poll="--control-plane.initial-poll-timeout" in flags,
                  http_proxy="--control-plane.http-proxy" in flags)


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
            "настройки",
        )
        return
    for folder in edgpt_dirs():
        yield folder / name, "EDGPT"
    for entry in os.get_exec_path():
        if Path(entry).is_absolute():
            yield Path(entry) / name, "PATH"


def digest(path):
    with measure("sha256"), path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def download(url, route, path, cancel, *, limit=LIMIT, timeout=120, report=None):
    def official(request):
        if request.url.scheme != "https" or request.url.host not in {
            "github.com",
            "release-assets.githubusercontent.com",
            "objects.githubusercontent.com",
        }:
            raise ValueError("недопустимый адрес перенаправления GitHub")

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
                    raise ValueError("превышен лимит времени или размера загрузки")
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
            f"GitHub Releases недоступен через маршрут {route.mode} ({code}). Проверьте доступ к GitHub, VPN и выбранный прокси."
        ) from exc


def install(dest, system, route, cancel):
    if system not in DIGESTS or platform.machine().lower() not in {"amd64", "x86_64"}:
        raise ValueError(
            "для этой платформы нет проверенной загрузки. Выберите официальный файл клиента."
        )
    archive_hash, binary_hash = DIGESTS[system]
    dest.parent.mkdir(parents=True, exist_ok=True)
    url = f"https://github.com/openai/tunnel-client/releases/download/{RELEASE}/tunnel-client-{RELEASE}-{system}-amd64.zip"
    with client_workspace(dir=dest.parent) as tmp:
        archive = Path(tmp) / "release.zip"
        download(url, route, archive, cancel)
        if digest(archive) != archive_hash:
            raise ValueError("контрольная сумма SHA-256 архива не совпала")
        staged = Path(tmp) / dest.name
        with zipfile.ZipFile(archive) as bundle:
            member = bundle.getinfo(dest.name)
            if not 0 < member.file_size <= LIMIT:
                raise ValueError("недопустимый размер файла клиента")
            with bundle.open(member) as src, staged.open("xb") as out:
                shutil.copyfileobj(src, out)
        if digest(staged) != binary_hash:
            raise ValueError("контрольная сумма SHA-256 программы не совпала")
        check_cancelled(cancel)
        staged.chmod(0o700)
        os.replace(staged, dest)


def resolve(settings, profile, env, progress, cancel, previous=None):
    def checked(path, source, sha):
        # Always rehash. A replacement can preserve path, file size and timestamp.
        if (previous and previous.path == path and previous.sha256 == sha
                and (settings.route.mode != "http" or previous.http_proxy)):
            return replace(previous, source=source)
        client = inspect_client(path, settings.route.mode, env, source)
        if digest(path) != sha:
            raise RuntimeError("Файл tunnel-client изменился при проверке. Повторите подключение.")
        return replace(client, sha256=sha)

    system = platform.system().lower()
    name = "tunnel-client.exe" if system == "windows" else "tunnel-client"
    managed = profile / "clients" / RELEASE / name
    reasons = []
    seen = set()
    external = () if settings.client_path == "@marvin" else candidates(settings.client_path, name)
    for path, source in external:
        check_cancelled(cancel)
        if not path.is_file():
            if source == "настройки":
                reasons.append(f"Указанный файл {path.name} не найден.")
            continue
        path = path.resolve()
        if path in seen or (path == managed.resolve() and source != "настройки"):
            continue
        seen.add(path)
        try:
            if system == "windows" and path.suffix.lower() != ".exe":
                raise ValueError("Выберите исполняемый файл .exe.")
            sha = digest(path)
            if path == managed.resolve() and (system not in DIGESTS or sha != DIGESTS[system][1]):
                raise ValueError("Контрольная сумма клиента Marvin не совпала.")
            return checked(path, source, sha), reasons
        except OSError:
            reasons.append("Не удалось прочитать файл tunnel-client.")
        except ValueError as exc:
            reasons.append(str(exc))
    if settings.client_path not in ("tunnel-client", "tunnel-client.exe", "@marvin"):
        raise ValueError(" ".join(reasons) or "Выбранный клиент недоступен.")
    progress("Проверка клиента Marvin…", reasons)
    source = "кэш Marvin"
    try:
        if not (
            managed.is_file()
            and system in DIGESTS
            and digest(managed) == DIGESTS[system][1]
        ):
            progress("Загрузка проверенного tunnel-client с GitHub…", reasons)
            check_cancelled(cancel)
            with measure("download_install"):
                install(managed, system, settings.route, cancel)
            source = "загрузка Marvin"
        check_cancelled(cancel)
        return checked(managed, source, DIGESTS[system][1]), reasons
    except InterruptedError:
        raise
    except (ValueError, OSError, zipfile.BadZipFile, KeyError) as exc:
        raise ValueError(f"Клиент Marvin: {exc}") from exc
