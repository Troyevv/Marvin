"""Own the official EDGPT-compatible client. Only its control plane uses the route."""

from datetime import datetime, timezone
import hmac
import http.client
import json
import os
import re
import secrets
import socket
import subprocess
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from .config import Route, atomic_write, load, read_key
from .connection_timing import mark, measure
from .models import now
from .tunnel_client import SOCKS_TESTED, check_cancelled, cli, digest, resolve, client_workspace

# Windows process creation flags from processthreadsapi.h.
CREATE_SUSPENDED = 0x00000004
CREATE_UNICODE_ENVIRONMENT = 0x00000400

if os.name == "nt":
    from pywintypes import error as NativeError
else:
    NativeError = OSError


def client_environment():
    # Whitelist OS essentials. In particular neither EDGPT profiles, MCP proxy
    # variables nor machine-wide proxy environment overrides cross this boundary.
    allowed = {
        "PATH",
        "SYSTEMROOT",
        "WINDIR",
        "SYSTEMDRIVE",
        "TEMP",
        "TMP",
        "TMPDIR",
        "HOME",
        "USERPROFILE",
        "LOCALAPPDATA",
        "APPDATA",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
    }
    return {k: v for k, v in os.environ.items() if k.upper() in allowed}


def init_client_profile(binary, settings, port, profile, *, cache=None):
    # Let the client generate its own schema. Publish a complete profile atomically
    # so a changed MCP port or tunnel ID cannot reuse stale EDGPT settings.
    directory = profile / "tunnel-profiles"
    directory.mkdir(exist_ok=True)
    with client_workspace(dir=directory) as staging:
        env = client_environment()
        env["TUNNEL_CLIENT_PROFILE_DIR"] = staging
        code, _ = cli(
            binary,
            [
                "init",
                "--profile",
                "marvin",
                "--tunnel-id",
                settings.tunnel_id,
                "--mcp-server-url",
                f"http://127.0.0.1:{port}/mcp",
                "--health-listen-addr",
                "127.0.0.1:0",
            ],
            env,
        )
        generated = Path(staging) / "marvin.yaml"
        if code or not generated.is_file():
            raise ValueError(
                f"Команда init не создала профиль Marvin (код {code}). Проверьте Tunnel ID и права записи в профиль."
            )
        if cache is not None:
            cache.append(generated.read_bytes())
        os.replace(generated, directory / "marvin.yaml")
    return directory


def launch_spec(settings, binary, key, health, directory):
    env = client_environment()
    env.update(
        CONTROL_PLANE_API_KEY=key,
        NO_PROXY="127.0.0.1,localhost,::1",
        TUNNEL_CLIENT_PROFILE_DIR=str(directory),
        HEALTH_URL_FILE=str(health),
    )
    args = [binary, "run", "--profile", "marvin", "--health.listen-addr", "127.0.0.1:0"]
    if settings.route.mode == "http":
        args.extend(["--control-plane.http-proxy", settings.route.url()])
    elif settings.route.mode == "socks5":
        env["HTTPS_PROXY"] = settings.route.url()
    return args, env


class WindowsChild:
    """Assign a suspended process before its first instruction. Runtime death closes the job."""

    def __init__(self, args, env, cwd):
        import win32api
        import win32job
        import win32process

        self.job = win32job.CreateJobObject(None, "Local\\MarvinTunnel-" + uuid4().hex)
        info = win32job.QueryInformationJobObject(
            self.job, win32job.JobObjectExtendedLimitInformation
        )
        info["BasicLimitInformation"]["LimitFlags"] |= (
            win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        )
        win32job.SetInformationJobObject(
            self.job, win32job.JobObjectExtendedLimitInformation, info
        )
        from .ordinary import create_process
        process, thread, self.pid, _ = create_process(
            args[0],
            subprocess.list2cmdline(args),
            None,
            None,
            False,
            subprocess.CREATE_NO_WINDOW | CREATE_SUSPENDED | CREATE_UNICODE_ENVIRONMENT,
            env,
            str(cwd),
            win32process.STARTUPINFO(),
        )
        try:
            win32job.AssignProcessToJobObject(self.job, process)
            win32process.ResumeThread(thread)
            self.process = process
        except BaseException:
            win32api.TerminateProcess(process, 1)
            raise
        finally:
            thread.Close()

    def poll(self):
        import win32event
        import win32process

        if win32event.WaitForSingleObject(self.process, 0) == win32event.WAIT_TIMEOUT:
            return None
        return win32process.GetExitCodeProcess(self.process)

    def stop(self):
        import win32event

        self.job.Close()
        if (
            win32event.WaitForSingleObject(self.process, 5000)
            == win32event.WAIT_TIMEOUT
        ):
            raise RuntimeError("tunnel_stop_timeout")
        self.process.Close()


def component(port, name):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=0.6)
    try:
        conn.request("GET", "/health/" + name)
        reply = conn.getresponse()
        data = json.loads(reply.read(32768))
        status = data.get("status")
        state = data.get("state", "")
        if (
            data.get("component") == name
            and status in ("ok", "degraded", "error", "unknown", "warning")
            and re.fullmatch("[a-z_]{1,40}", state)
        ):
            code = (data.get("details") or {}).get("http_status")
            return status + "/" + state, code if isinstance(
                code, int
            ) and 400 <= code <= 599 else None
    except (OSError, ValueError, http.client.HTTPException, AttributeError, TypeError):
        pass
    finally:
        conn.close()
    return "unknown", None


def successful_poll(port, result=None):
    """Both official health --require-control-plane-poll commands use this gauge."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=0.6)
    try:
        conn.request("GET", "/metrics")
        reply = conn.getresponse()
        if reply.status != 200:
            return None
        body = reply.read(512 * 1024)
        match = re.search(
            rb"^(?:[a-zA-Z0-9_]+_)?commands_poll_last_successful_timestamp_seconds(?:\{[^}]*\})?\s+([0-9.eE+-]+)\s*$",
            body,
            re.MULTILINE,
        )
        if match:
            stamp = float(match[1])
            if 0 < stamp <= time.time() + 2:
                if result is not None:
                    # The histogram is cumulative. Never claim a mean of several
                    # requests is the duration of the first one.
                    samples = re.findall(
                        rb"^(?:[a-zA-Z0-9_]+_)?commands_poll_latency_seconds_(count|sum)(?:\{[^}]*\})?\s+([0-9.eE+-]+)\s*$",
                        body, re.MULTILINE,
                    )
                    values = dict(samples)
                    if len(samples) == 2 and values.get(b"count") == b"1" and b"sum" in values:
                        latency = float(values[b"sum"])
                        if 0 <= latency < 86400:
                            result["first_poll_ms"] = round(latency * 1000, 3)
                return datetime.fromtimestamp(stamp, timezone.utc).isoformat()
    except (OSError, ValueError, http.client.HTTPException, OverflowError):
        pass
    finally:
        conn.close()
    return None


def readiness(port):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=0.6)
    try:
        conn.request("GET", "/readyz")
        status = conn.getresponse().status
        return {200: "ready", 503: "not_ready"}.get(status, "unknown")
    except (OSError, http.client.HTTPException):
        return "unknown"
    finally:
        conn.close()


def spawn(args, env, profile):
    if os.name == "nt":
        return WindowsChild(args, env, profile)
    return subprocess.Popen(
        args,
        env=env,
        cwd=profile,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def terminate(child):
    if os.name == "nt":
        child.stop()
    elif child.poll() is None:
        child.terminate()
        try:
            child.wait(timeout=2)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()


def verify_socks(binary, settings, directory, profile, cancel):
    # HTTPS_PROXY is an environment capability, absent from the CLI flag list.
    # Observe a greeting on loopback before giving this executable the actual key.
    with socket.socket() as listener, client_workspace(dir=profile) as tmp:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        listener.settimeout(0.25)
        probe = settings.model_copy(
            update={
                "route": Route(mode="socks5", port=listener.getsockname()[1]),
            }
        )
        args, env = launch_spec(
            probe, str(binary), "local-probe-only", Path(tmp) / "health", directory
        )
        env["CONTROL_PLANE_BASE_URL"] = "https://marvin-route-check.invalid"
        check_cancelled(cancel)
        child = spawn(args, env, tmp)
        try:
            until = time.monotonic() + 8
            while time.monotonic() < until:
                check_cancelled(cancel)
                code = child.poll()
                if code is not None:
                    raise ValueError(
                        f"локальная проверка SOCKS5 завершилась с кодом {code}"
                    )
                try:
                    peer, _ = listener.accept()
                except TimeoutError:
                    continue
                # A concurrent HTTP CONNECT probe may reach this listener first.
                # Only a complete SOCKS5 greeting confirms the selected transport.
                with peer:
                    peer.settimeout(1)
                    try:
                        with peer.makefile("rb") as stream:
                            if stream.read(1) != b"\x05":
                                continue
                            count = int.from_bytes(stream.read(1))
                            methods = stream.read(count)
                            if len(methods) == count and 0 in methods:
                                return
                    except OSError:
                        continue
        finally:
            terminate(child)
        raise ValueError("не подтверждена передача через HTTPS_PROXY по SOCKS5")


class Tunnel:
    """All methods are serialized by the runtime management dispatcher."""

    def __init__(self, profile, port, fallback_key):
        self.profile, self.port, self.fallback_key = profile, port, fallback_key
        self.child = None
        self.health = None
        self.previous_client = None
        self.generated_profile = None
        self.key_salt = secrets.token_bytes(32)
        self.key_tag = None
        self.observation_lock = threading.Lock()
        self.activity = None
        self.testing = False
        self.check_armed = False
        self.check_requests = set()
        self.check_result = None
        self.transport_tag = None
        self._command_generation = None
        self.user_disconnected = False
        self.last_request = None
        self.last_request_id = None
        self.last_outcome = None
        self.last_remote = None
        self.last_remote_tick = None
        self.error = None

        self.client = None
        self.stage = None
        self.notices = []

    def progress(self, stage, notices):
        self.stage = stage
        self.notices = list(notices)

    def same_client(self, settings, sealed):
        """Check the active file and both saved and submitted credentials, never their paths alone."""
        client, tag = self.client, self.key_tag
        if not client or not tag:
            return False
        try:
            if load(self.profile) != settings:
                return False
            configured = Path(settings.client_path).expanduser()
            if configured.is_absolute() and configured.resolve() != client.path:
                return False
            with measure("key"):
                saved = read_key(self.profile, settings.tunnel_id, self.fallback_key)
                if not hmac.compare_digest(tag, hmac.digest(self.key_salt, saved.encode(), "sha256")):
                    return False
                if sealed:
                    supplied = read_key(self.profile, settings.tunnel_id, self.fallback_key, sealed)
                    if not hmac.compare_digest(saved.encode(), supplied.encode()):
                        return False
            return client.sha256 == digest(client.path)
        except (ValueError, OSError):
            return False

    def prepare_profile(self, settings):
        # Only reuse bytes generated by the pinned client in this runtime. Never
        # trust a previous YAML on disk. Republish atomically even on a cache hit.
        client = self.client
        identity = (client.path, client.sha256, client.version, settings.tunnel_id, self.port)
        if self.generated_profile and self.generated_profile[0] == identity:
            directory = self.profile / "tunnel-profiles"
            directory.mkdir(exist_ok=True)
            with measure("profile_publish"):
                atomic_write(directory / "marvin.yaml", self.generated_profile[1])
            return directory
        generated = [] if client.sha256 in SOCKS_TESTED else None
        with measure("init"):
            directory = init_client_profile(client.path, settings, self.port, self.profile, cache=generated)
        self.generated_profile = (identity, generated[0]) if generated else None
        return directory

    def start(self, settings, cancel=None, sealed=None):
        self.stop()
        if not settings.connect_at_start:
            return
        if cancel is None:
            cancel = threading.Event()
        self.user_disconnected = False
        self.stage = "Проверка совместимости tunnel-client…"
        try:
            if not settings.tunnel_id:
                raise ValueError("Укажите Tunnel ID")
            with measure("key"):
                key = read_key(self.profile, settings.tunnel_id, self.fallback_key, sealed)
            self.client, self.notices = resolve(
                settings,
                self.profile,
                client_environment(),
                self.progress,
                cancel,
                self.previous_client,
            )
            self.previous_client = self.client
            mark("resolved")
            check_cancelled(cancel)
            self.stage = "Подготовка профиля tunnel-client…"
            directory = self.prepare_profile(settings)
            if (
                settings.route.mode == "socks5"
                and self.client.sha256 not in SOCKS_TESTED
            ):
                self.stage = "Проверка поддержки SOCKS5…"
                with measure("socks_probe"):
                    verify_socks(self.client.path, settings, directory, self.profile, cancel)
            check_cancelled(cancel)
            self.health = self.profile / ("health-" + uuid4().hex + ".url")
            args, env = launch_spec(
                settings, str(self.client.path), key, self.health, directory
            )
            # Private local hop. All callers allowed through this tunnel share this origin.
            tag = secrets.token_hex(32)
            env["MCP_EXTRA_HEADERS"] = "X-Marvin-Transport: " + tag
            self.stage = "Запуск tunnel-client…"
            if self.client.initial_poll:
                # Only the first empty poll is shortened. The client owns retries and deadlines.
                args.extend(["--control-plane.initial-poll-timeout", "1s"])
            mark("spawn_begin")
            child = spawn(args, env, self.profile)
            with self.observation_lock:
                self.child = child
                self.key_tag = hmac.digest(self.key_salt, key.encode(), "sha256")
                self.transport_tag = tag
                # Independent, non-secret scope for immutable plans. Never persist the tag.
                self._command_generation = uuid4().hex
            mark("spawned")
        except InterruptedError:
            return
        except (ValueError, RuntimeError) as exc:
            self.error = str(exc)
        except (NativeError, OSError, subprocess.SubprocessError) as exc:
            self.error = f"Ошибка запуска tunnel-client ({type(exc).__name__})"

        finally:
            self.stage = None

    def current_transport(self, tag):
        return bool(
            isinstance(tag, str)
            and tag.isascii()
            and self.transport_tag
            and secrets.compare_digest(tag, self.transport_tag)
        )

    def command_generation(self, headers):
        """Authenticate the local hop before assigning a command to this tunnel."""
        tags = headers.getlist("x-marvin-transport")
        with self.observation_lock:
            if len(tags) == 1 and self.current_transport(tags[0]) and self._command_live():
                return self._command_generation
        return None

    def _command_live(self):
        try:
            return not self.testing and self.child is not None and self.child.poll() is None
        except (NativeError, OSError):
            return False

    def command_current(self, generation):
        with self.observation_lock:
            return bool(generation and generation == self._command_generation and self._command_live())

    def begin_check(self):
        with self.observation_lock:
            self.check_requests.clear()
            self.check_result = None
            self.check_armed = True

    def request_received(self, tag, request_id, tool=None):
        with self.observation_lock:
            if self.current_transport(tag):
                if self.check_armed and tool == "marvin_get_status":
                    self.check_requests.add(request_id)
                self.last_request = now()
                self.last_request_id = request_id
                self.last_outcome = "received"
                if self.activity:
                    self.activity.record("request", request_id, "received")
                self.last_remote_tick = time.monotonic()

    def request_finished(self, tag, request_id, outcome):
        with self.observation_lock:
            if not self.current_transport(tag):
                return
            if self.activity:
                self.activity.record("request", request_id, outcome)
            if request_id in self.check_requests:
                self.check_requests.discard(request_id)
                if self.check_result != "succeeded":
                    self.check_result = outcome
            if outcome == "succeeded":
                self.last_remote = now()
            if request_id == self.last_request_id:
                self.last_outcome = outcome

    def initial_status(self, settings, proxy="unknown"):
        return {
            "proxy": proxy,
            "configured": bool(settings.tunnel_id),
            "automatic": settings.connect_at_start,
            "admin_probe": "Ожидание запуска клиента",
            "process": "stopped",
            "pid": None,
            "stage": self.stage,
            "notice": "\n".join(self.notices),
            "client_version": self.client.version if self.client else None,
            "client_source": self.client.source if self.client else None,
            "control_plane": "unknown",
            "last_transport_poll": None,
            "control_http_status": None,
            "mcp_probe": "unknown",
            "client_readiness": "unknown",
            "error": self.error,
        }

    def status(self, settings, *, startup=False, proxy=None):
        route = settings.route
        if route.mode == "direct":
            proxy = "direct"
        elif proxy is None:
            try:
                with measure("proxy_tcp"), socket.create_connection((route.host, route.port), timeout=0.5):
                    proxy = "reachable"
            except OSError:
                proxy = "unreachable"
        result = self.initial_status(settings, proxy)
        if self.child:
            code = self.child.poll()
            if code is not None:
                result.update(
                    process="exited",
                    error=f"tunnel-client {self.client.version} завершился с кодом {code}. Проверьте Tunnel ID, ключ и выбранный маршрут, затем повторите подключение.",
                )
            else:
                result["process"] = "running"
                result["pid"] = self.child.pid
                try:
                    result["admin_probe"] = (
                        "Клиент ещё не опубликовал адрес диагностики"
                    )
                    url = urlsplit(self.health.read_text(encoding="utf-8-sig").strip())
                    if (
                        url.scheme == "http"
                        and url.hostname == "127.0.0.1"
                        and url.port
                    ):
                        mark("admin_available")
                        # The local probes are diagnostics, never evidence of a remote poll.
                        if not startup:
                            with measure("readyz"):
                                result["client_readiness"] = readiness(url.port)
                        with measure("control_health"):
                            result["control_plane"], result["control_http_status"] = component(url.port, "control-plane")
                        if result["control_plane"] == "unknown/starting":
                            # Newer clients wait for a local catalog before their first poll.
                            # Older clients may not expose either component.
                            oauth, _ = component(url.port, "oauth")
                            harpoon, _ = component(url.port, "harpoon")
                            result.update(oauth=oauth, harpoon=harpoon)
                            if oauth != "unknown" and not oauth.startswith("ok/"):
                                result["stage"] = "Опрос OpenAI не начался. Не завершена проверка OAuth локального MCP."
                            elif harpoon != "unknown" and not harpoon.startswith("ok/"):
                                result["stage"] = "Опрос OpenAI не начался. Не завершена регистрация каталога Harpoon."
                        if not startup:
                            with measure("mcp_health"):
                                result["mcp_probe"], _ = component(url.port, "mcp")
                        if not startup or result["control_plane"] == "unknown":
                            with measure("metrics"):
                                result["last_transport_poll"] = successful_poll(url.port, result)
                        result["admin_probe"] = (
                            "Диагностика отвечает"
                            if result["client_readiness"] != "unknown" or result["control_plane"] != "unknown"
                            or result["last_transport_poll"] else "Ожидаем ответ клиента"
                        )
                except (OSError, ValueError):
                    pass
        if not result["error"] and settings.connect_at_start:
            if proxy == "unreachable":
                result["error"] = (
                    f"Прокси {route.host}:{route.port} недоступен. Запустите прокси и проверьте порт в настройках."
                )
            elif result["control_http_status"] == 401:
                result["error"] = "OpenAI отклонил ключ (HTTP 401). Создайте новый ключ для туннеля и замените его в Marvin."
            elif result["control_http_status"] == 403:
                result["error"] = "Доступ запрещён (HTTP 403). Проверьте организацию, номер туннеля и права Read и Use."
            elif result["control_http_status"] == 429:
                result["error"] = (
                    "OpenAI ограничил частоту запросов (HTTP 429). Если ПК подключён к Marvin Server, "
                    "попросите ChatGPT выбрать этот ПК через marvin_list_devices в Marvin Server. "
                    "Для прямого подключения повторите проверку позднее."
                )
            elif (result["control_http_status"] or 0) >= 500:
                result["error"] = "Сервис OpenAI временно недоступен. Повторите проверку позднее."
            elif result["control_plane"].startswith(("degraded/", "error/")):
                result["error"] = (
                    "Диагностика control-plane сообщает об ошибке. Проверьте маршрут и параметры туннеля."
                )
            elif result["mcp_probe"].startswith(("degraded/", "error/")):
                result["error"] = (
                    "Клиент не смог подключиться к локальному MCP. Проверьте адрес и состояние runtime."
                )
        return self.describe(result)

    def describe(self, observed):
        result = dict(observed)
        health = result["control_plane"]
        with self.observation_lock:
            result.update(
                setup_check=self.check_result,
                setup_armed=self.check_armed,
                last_remote_call=self.last_remote,
                last_remote_request=self.last_request,
                last_remote_request_id=self.last_request_id,
                last_remote_outcome=self.last_outcome,
            )
            tick = self.last_remote_tick
        result["channel_source"] = "no_observation"
        polled = result.get("last_transport_poll")
        fresh = polled and time.time() - datetime.fromisoformat(polled).timestamp() < 90
        if result["process"] == "running" and result["proxy"] == "unreachable":
            channel = "degraded"
            result["channel_source"] = "proxy"
        elif result["process"] == "running" and (result.get("error") or result.get("control_http_status")):
            channel = "degraded"
            result["channel_source"] = "health"
        elif result["process"] == "running" and health.startswith("ok/"):
            channel = "connected"
            result["channel_source"] = "health"
        elif health.startswith(("error/", "degraded/", "warning/")):
            channel = "degraded"
            result["channel_source"] = "health"
        elif (
            result["process"] == "running"
            and fresh
            and result["proxy"] != "unreachable"
        ):
            channel = "connected"
            result["channel_source"] = "control_plane_poll"
        elif (
            result["process"] == "running"
            and tick is not None
            and time.monotonic() - tick < 120
        ):
            channel = "recent_activity"
            result["channel_source"] = "delivered_request"
        elif self.user_disconnected or result["process"] == "exited":
            channel = "disconnected"
            result["channel_source"] = "managed_transport"
        elif self.stage:
            channel = "connecting"
            result["channel_source"] = "startup"
        else:
            # Stopping our child is observable. Other clients reaching this
            # gateway cannot be attributed to OpenAI from loopback alone.
            channel = "unknown"
        if result.get("retry_seconds"):
            phase = "retrying"
        elif channel == "unknown" and not result.get("configured"):
            phase = "unconfigured"
        elif channel == "unknown" and result.get("automatic"):
            phase = "connecting"
        elif channel == "unknown" and result.get("configured"):
            phase = "disconnected"
        else:
            phase = channel
        result["phase"] = phase
        result["channel"] = channel
        return result

    def stop(self):
        with self.observation_lock:
            self.key_tag = None
            self.transport_tag = None
            self._command_generation = None
            self.check_requests.clear()
            self.check_armed = False
            self.check_result = None
            self.last_remote_tick = None
        if self.child:
            terminate(self.child)
            self.child = None
        if self.health:
            self.health.unlink(missing_ok=True)
        self.error = None
        self.client = None
        self.notices = []
        self.stage = None
