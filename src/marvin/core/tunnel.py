"""Own the official EDGPT-compatible client. Only its control plane uses the route."""

import http.client
import json
import os
import re
import shutil
import socket
import subprocess
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from .config import read_key

# Windows process creation flags from processthreadsapi.h.
CREATE_SUSPENDED = 0x00000004
CREATE_UNICODE_ENVIRONMENT = 0x00000400

if os.name == "nt":
    from pywintypes import error as NativeError
else:
    NativeError = OSError


def launch_spec(settings, binary, key, health, port):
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
    env = {k: v for k, v in os.environ.items() if k.upper() in allowed}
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
            return status + "/" + state
    except (OSError, ValueError, http.client.HTTPException, AttributeError, TypeError):
        pass
    finally:
        conn.close()
    return "unknown"


class Tunnel:
    """All methods are serialized by the runtime management dispatcher."""

    def __init__(self, profile, port, fallback_key):
        self.profile, self.port, self.fallback_key = profile, port, fallback_key
        self.child = None
        self.health = None
        self.error = None

    def start(self, settings):
        self.stop()
        if not settings.connect_at_start:
            return
        try:
            if not settings.tunnel_id:
                raise ValueError("Укажите Tunnel ID")
            binary = shutil.which(settings.client_path)
            if not binary:
                raise ValueError("Укажите путь к официальному tunnel-client")

            binary = str(Path(binary).resolve())
            self.health = self.profile / ("health-" + uuid4().hex + ".url")
            args, env = launch_spec(
                settings,
                binary,
                read_key(self.profile, settings.tunnel_id, self.fallback_key),
                self.health,
                self.port,
            )
            version = subprocess.run(
                [binary, "--version"],
                check=False,
                env={k: v for k, v in env.items() if k != "CONTROL_PLANE_API_KEY"},
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=3,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if version.returncode or not re.match(
                rb"^0\.0\.21(?:\+|\s|$)", version.stdout
            ):
                raise ValueError("Требуется проверенный tunnel-client 0.0.21")
            if os.name == "nt":
                self.child = WindowsChild(args, env, self.profile)
            else:
                self.child = subprocess.Popen(
                    args,
                    env=env,
                    cwd=self.profile,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
        except ValueError as exc:
            self.error = str(exc)
        except (NativeError, OSError, subprocess.SubprocessError) as exc:
            self.error = f"Ошибка запуска tunnel-client ({type(exc).__name__})"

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
            "control_plane": "unknown",
            "mcp_probe": "unknown",
            "error": self.error,
        }
        if self.child:
            code = self.child.poll()
            if code is not None:
                result.update(
                    process="exited", error=f"tunnel-client завершился с кодом {code}"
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
                        result.update(
                            control_plane=component(url.port, "control-plane"),
                            mcp_probe=component(url.port, "mcp"),
                        )
                except (OSError, ValueError):
                    pass
        return result

    def stop(self):
        if self.child:
            if os.name == "nt":
                self.child.stop()
            elif self.child.poll() is None:
                self.child.terminate()
                try:
                    self.child.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    self.child.kill()
                    self.child.wait()
            self.child = None
        if self.health:
            self.health.unlink(missing_ok=True)
        self.error = None
