"""Own the official EDGPT-compatible client. Only its control plane uses the route."""

import http.client
import json
import os
import re
import socket
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from .config import Route, read_key
from .tunnel_client import check_cancelled, resolve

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


def launch_spec(settings, binary, key, health, port):
    env = client_environment()
    env.update(CONTROL_PLANE_API_KEY=key, NO_PROXY="127.0.0.1,localhost,::1")
    args = [
        binary,
        "run",
        "--control-plane.tunnel-id",
        settings.tunnel_id,
        "--mcp.server-url",
        f"http://127.0.0.1:{port}/mcp",
        "--mcp.oauth-discovery=disabled",
        "--health.listen-addr",
        "127.0.0.1:0",
        "--health.url-file",
        str(health),
    ]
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
        process, thread, self.pid, _ = win32process.CreateProcess(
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


def verify_socks(binary, settings, port, profile, cancel):
    # HTTPS_PROXY is an environment capability, absent from the CLI flag list.
    # Observe a greeting on loopback before giving this executable the actual key.
    with socket.socket() as listener, tempfile.TemporaryDirectory(dir=profile) as tmp:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        listener.settimeout(0.25)
        probe = settings.model_copy(
            update={
                "tunnel_id": "tunnel_" + "0" * 32,
                "route": Route(mode="socks5", port=listener.getsockname()[1]),
            }
        )
        args, env = launch_spec(
            probe, str(binary), "local-probe-only", Path(tmp) / "health", port
        )
        args.extend(["--control-plane.base-url", "https://marvin-route-check.invalid"])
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
                with peer:
                    peer.settimeout(2)
                    with peer.makefile("rb") as stream:
                        if stream.read(1) == b"\x05":
                            count = int.from_bytes(stream.read(1))
                            if count and 0 in stream.read(count):
                                return
                break
        finally:
            terminate(child)
        raise ValueError("не подтверждена передача через HTTPS_PROXY по SOCKS5")


class Tunnel:
    """All methods are serialized by the runtime management dispatcher."""

    def __init__(self, profile, port, fallback_key):
        self.profile, self.port, self.fallback_key = profile, port, fallback_key
        self.child = None
        self.health = None
        self.error = None

        self.client = None
        self.stage = None
        self.notices = []

    def progress(self, stage, notices):
        self.stage = stage
        self.notices = list(notices)

    def start(self, settings, cancel=None):
        self.stop()
        if not settings.connect_at_start:
            return
        if cancel is None:
            cancel = threading.Event()
        self.stage = "Проверка совместимости tunnel-client…"
        try:
            if not settings.tunnel_id:
                raise ValueError("Укажите Tunnel ID")
            key = read_key(self.profile, settings.tunnel_id, self.fallback_key)
            self.client, self.notices = resolve(
                settings,
                self.profile,
                client_environment(),
                self.progress,
                cancel,
                lambda path: verify_socks(
                    path, settings, self.port, self.profile, cancel
                ),
            )
            check_cancelled(cancel)
            self.health = self.profile / ("health-" + uuid4().hex + ".url")
            args, env = launch_spec(
                settings, str(self.client.path), key, self.health, self.port
            )
            self.child = spawn(args, env, self.profile)
        except InterruptedError:
            return
        except ValueError as exc:
            self.error = str(exc)
        except (NativeError, OSError, subprocess.SubprocessError) as exc:
            self.error = f"Ошибка запуска tunnel-client ({type(exc).__name__})"

        finally:
            self.stage = None

    def status(self, settings):
        route = settings.route
        proxy = "direct"
        if route.mode != "direct":
            try:
                with socket.create_connection((route.host, route.port), timeout=0.5):
                    proxy = "reachable"
            except OSError:
                proxy = "unreachable"
        result = {
            "proxy": proxy,
            "process": "stopped",
            "pid": None,
            "stage": self.stage,
            "notice": "\n".join(self.notices),
            "client_version": self.client.version if self.client else None,
            "client_source": self.client.source if self.client else None,
            "control_plane": "unknown",
            "control_http_status": None,
            "mcp_probe": "unknown",
            "error": self.error,
        }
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
                    url = urlsplit(self.health.read_text().strip())
                    if (
                        url.scheme == "http"
                        and url.hostname == "127.0.0.1"
                        and url.port
                    ):
                        result["control_plane"], result["control_http_status"] = (
                            component(url.port, "control-plane")
                        )
                        result["mcp_probe"], _ = component(url.port, "mcp")
                except (OSError, ValueError):
                    pass
        if not result["error"] and settings.connect_at_start:
            if proxy == "unreachable":
                result["error"] = (
                    f"Прокси {route.host}:{route.port} недоступен. Запустите прокси и проверьте порт в настройках."
                )
            elif result["control_http_status"] in (401, 403):
                result["error"] = (
                    f"OpenAI отклонил подключение (HTTP {result['control_http_status']}). Проверьте ключ и доступ к указанному Tunnel ID."
                )
            elif result["control_plane"].startswith(("degraded/", "error/")):
                result["error"] = (
                    "Нет связи с OpenAI. Проверьте соединение, Tunnel ID и ключ туннеля."
                )
            elif result["mcp_probe"].startswith(("degraded/", "error/")):
                result["error"] = (
                    "Клиент не смог подключиться к локальному MCP. Проверьте адрес и состояние runtime."
                )
        return result

    def stop(self):
        if self.child:
            terminate(self.child)
            self.child = None
        if self.health:
            self.health.unlink(missing_ok=True)
        self.error = None
        self.client = None
        self.notices = []
        self.stage = None
