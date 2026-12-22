"""Ordinary socket entry point and shared process supervision for Linux jobs."""

import os
from pathlib import Path
import selectors
import signal
import socket
import subprocess
import time

from pydantic import Field

from marvin.core.config import Model

LIMIT = 32768
SOCKET = "/run/marvin-shell.sock"


class Command(Model, frozen=True):
    command: str = Field(min_length=1, max_length=16384)
    cwd: str = Field(min_length=1, max_length=4096, pattern="^/")
    timeout_seconds: int = Field(ge=1, le=7200)


class Output(Model):
    status: str
    exit_code: int | None = None
    signal: int | None = None
    stdout: str = ""
    stderr: str = ""
    stdout_truncated: bool = False
    stderr_truncated: bool = False


def execute(control, command, *, script_fd=None, admin_fd=None):
    # Only the privileged entry point can supply the reviewed script descriptor.
    if admin_fd is not None:
        # Fixed, packaged interpreter and module. Request bytes are only JSON on stdin.
        import sys
        argv = [sys.executable, "-IB", "-m", "marvin.server.managed"]
        env = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C.UTF-8", "HOME": "/root"}
    elif script_fd is None:
        argv = ["/bin/sh", "-c", command.command]
        env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8", "HOME": "/var/lib/marvin-shell"}
    else:
        argv = ["/bin/sh", f"/proc/self/fd/{script_fd}", *command.args]
        env = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C.UTF-8", "HOME": "/root"}
    # Child receives neither the socket nor the service environment.
    try:
        process = subprocess.Popen(
            argv, cwd="/" if admin_fd is not None else command.cwd, env=env, pass_fds=() if script_fd is None else (script_fd,),
            stdin=admin_fd if admin_fd is not None else subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            start_new_session=True,
        )
    except (ValueError, OSError):
        return Output(status="launch_failed")
    deadline = time.monotonic() + command.timeout_seconds
    buffers = {"stdout": bytearray(), "stderr": bytearray()}
    status = "exited"
    code = None
    with process, selectors.DefaultSelector() as poll:
        try:
            poll.register(control, selectors.EVENT_READ, "stop")
            for name in buffers:
                pipe = getattr(process, name)
                os.set_blocking(pipe.fileno(), False)
                poll.register(pipe, selectors.EVENT_READ, name)
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    status = "timeout"
                    break
                for key, _ in poll.select(min(0.1, remaining)):
                    if key.data == "stop":
                        status = "cancelled"
                        break
                    block = os.read(key.fd, 65536)
                    if not block:
                        poll.unregister(key.fd)
                    else:
                        buf = buffers[key.data]
                        buf.extend(block[:LIMIT + 1 - len(buf)])
                if status == "cancelled":
                    break
                # Keep the leader unreaped until the group has been signalled.
                if os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT):
                    break
        finally:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            code = process.wait()
        result = Output(status=status)
        if status == "exited":
            if code < 0:
                result.signal = -code
            else:
                result.exit_code = code
        for name, buf in buffers.items():
            # Include the final bytes written just before exit. Detached pipe
            # holders cannot keep this loop alive.
            tail = getattr(process, name).read(LIMIT + 1 - len(buf))
            if tail:
                buf.extend(tail)
            setattr(result, name, buf[:LIMIT].decode("utf-8", "replace"))
            setattr(result, name + "_truncated", len(buf) > LIMIT)
        return result


def serve(control, group):
    control.settimeout(5)
    control.sendall(group.encode() + b"\n")
    with control.makefile("rb") as stream:
        line = stream.readline(65537)
        if not line.endswith(b"\n") or len(line) > 65536:
            return
        command = Command.model_validate_json(line)
        output = execute(control, command)
        control.sendall(output.model_dump_json().encode() + b"\n")


if __name__ == "__main__":
    # StandardInput=socket, Accept=yes. PID 1 kills remaining descendants
    # (including setsid) on service exit, even after a broken connection.
    import pwd

    if not os.geteuid() or pwd.getpwuid(os.geteuid()).pw_name != "marvin-shell":
        raise SystemExit(1)
    group = Path("/proc/self/cgroup").read_text().strip().removeprefix("0::")
    with socket.socket(fileno=0) as connection:
        try:
            serve(connection, group)
        except (ValueError, OSError):
            raise SystemExit(1) from None
