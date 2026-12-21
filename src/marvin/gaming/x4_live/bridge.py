#!/usr/bin/env python3
"""
Connection to the running game.

The game is the TCP client: the X4 extension dials out to us. That direction is
deliberate -- the game may restart, reload its UI or load a savegame at any
moment, and each of those recreates the Lua state. Having the game reconnect on
its own means none of those events need handling here beyond noticing that the
socket changed.

Adapted from arslanrakh/x4-mcp server/bridge.py (MIT, see mod/LICENSE-x4-mcp.txt).
One bounded exchange at a time. Never replace a live game on a second hello.
"""

from __future__ import annotations

import json
import socket
import threading
import time
from uuid import uuid4

import psutil


def game_pid(conn, root):
    peer = conn.getpeername()
    for entry in psutil.net_connections(kind="tcp4"):
        if (entry.laddr == peer and entry.raddr == conn.getsockname() and entry.pid
                and (root / "X4.exe").samefile(psutil.Process(entry.pid).exe())):
            return entry.pid
    raise ValueError("untrusted_peer")



class GameNotConnected(RuntimeError):
    """No live link to X4. Carries a message the agent can act on."""


class GameBridge:
    HEARTBEAT_STALE = 5.0     # seconds; beyond this the game is not ticking
    HELLO_TIMEOUT = 5.0       # seconds a new connection has to say hello
    HELLO_MAX = 4096     # bytes read while waiting for it

    def __init__(self, root, pair, verify=game_pid):
        self.root, self.pair, self.verify = root, pair, verify
        self.host, self.port = "127.0.0.1", 48765
        self.session = None
        self.pid = None
        self.ticks = 0
        self.busy = threading.Lock()
        self.conn: socket.socket | None = None
        self.seq = 0
        self.replies: dict[int, dict] = {}
        self.cv = threading.Condition()
        self.last_hb: float | None = None
        self.loaded = False
        self.loaded_at: float | None = None
        self.game_time: float | None = None
        self.paused = False
        self.connects = 0
        self.rejected = 0
        self.hello: dict | None = None
        self.bind_error: str | None = None
        self._stop = False
        self._listener = threading.Thread(target=self._serve, daemon=True)
        self._listener.start()

    # ------------------------------------------------------------------ link

    def _serve(self):
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.server = srv
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            srv.bind((self.host, self.port))
        except OSError:
            self.bind_error = "port_in_use"
            srv.close()
            return
        srv.listen(2)
        while not self._stop:
            try:
                conn, _ = srv.accept()
            except OSError:
                break
            with conn:
                try:
                    conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    self._adopt(conn)
                except (OSError, ValueError, RecursionError, psutil.Error):
                    self.rejected += 1

    def close(self):
        self._stop = True
        self.server.close()
        if self.conn:
            self.conn.close()

    def _await_hello(self, conn: socket.socket) -> tuple[dict, bytes] | None:
        """The first line, if it is the game's hello; None for anything else."""
        buf = b""
        deadline = time.monotonic() + self.HELLO_TIMEOUT
        try:
            while b"\n" not in buf:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or len(buf) > self.HELLO_MAX:
                    return None
                conn.settimeout(remaining)
                chunk = conn.recv(4096)
                if not chunk:
                    return None
                buf += chunk
            conn.settimeout(6)
        except OSError:
            return None
        line, rest = buf.split(b"\n", 1)
        try:
            msg = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None
        if not isinstance(msg, dict) or msg.get("t") != "hello" or msg.get("v") != 1 or msg.get("native") != "marvin-x4-1":
            return None
        return msg, rest

    def _adopt(self, conn: socket.socket):
        pid = self.verify(conn, self.root)
        greeted = self._await_hello(conn)
        if not greeted or greeted[1]:
            raise ValueError("hello")
        session = uuid4().hex
        conn.sendall(json.dumps(dict(t="req", v=1, session=session, seq=1, op="ping",
                                     pair=self.pair, args={})).encode() + b"\n")
        with self.cv:
            self.conn, self.session, self.pid = conn, session, pid
            self.connects += 1
            self.hello = greeted[0]
            self.seq, self.ticks = 1, 0
            self.last_hb = self.game_time = None
            self.replies.clear()
            self.cv.notify_all()
        self._read(conn)

    def _read(self, conn: socket.socket, buf: bytes = b""):
        try:
            while True:
                # Lines first: whatever arrived together with the hello is
                # already in buf.
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    self._on_line(line.decode("utf-8", "replace").rstrip("\r"))
                chunk = conn.recv(1 << 16)
                if not chunk:
                    break
                buf += chunk
                if len(buf) > 256 * 1024:
                    raise ValueError("frame_limit")
        except OSError:
            pass
        finally:
            with self.cv:
                if self.conn is conn:
                    self.conn = None
                    self.loaded = False
                    self.loaded_at = None
                self.cv.notify_all()

    def _on_line(self, line: str):
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            return
        if not isinstance(msg, dict):
            raise ValueError("invalid_frame")
        kind = msg.get("t")
        if kind == "resp" and msg.get("seq") == self.seq and self.seq > 1:
            with self.cv:
                self.replies[msg.get("seq")] = msg
                self.cv.notify_all()
        elif kind == "hb":
            ticks, game = msg.get("ticks"), msg.get("game_time")
            if (type(ticks) is not int or ticks <= self.ticks or type(game) not in (int, float)
                    or self.game_time is not None and game < self.game_time
                    or self.loaded and not msg.get("loaded")):
                raise ValueError("world_changed")
            self.ticks = ticks
            was = self.loaded
            self.last_hb = time.monotonic()
            self.loaded = bool(msg.get("loaded"))
            self.game_time = msg.get("game_time")
            self.paused = msg.get("paused") is not False
            if self.loaded and not was:
                self.loaded_at = time.monotonic()
            elif not self.loaded:
                self.loaded_at = None
    # --------------------------------------------------------------- status

    @property
    def connected(self) -> bool:
        return self.conn is not None

    @property
    def ticking(self) -> bool:
        """The game answers only while it renders frames; without focus it stalls."""
        return (self.last_hb is not None
                and time.monotonic() - self.last_hb <= self.HEARTBEAT_STALE)

    def status(self) -> dict:
        return {
            "listening": self.bind_error is None,
            "bind_error": self.bind_error,
            "connected": self.connected,
            "ticking": self.ticking,
            "savegame_loaded": self.loaded,
            "paused": self.paused,
            "game_time": self.game_time,
            "seconds_since_heartbeat": (None if self.last_hb is None
                                        else round(time.monotonic() - self.last_hb, 1)),
            "connects": self.connects,
            "rejected_connections": self.rejected,
            "native": (self.hello or {}).get("native"),
        }

    def require_ready(self):
        """Fail early, with a reason -- better than a timeout the agent cannot read."""
        if self.bind_error:
            raise GameNotConnected(self.bind_error)
        if not self.connected:
            raise GameNotConnected(
                "X4 is not connected. Is the game running with the Marvin X4 "
                "extension, and Protected UI Mode off?")
        if not self.loaded:
            raise GameNotConnected(
                "X4 is connected but no savegame is loaded (main menu).")
        if not self.ticking:
            raise GameNotConnected(
                "X4 is connected but not ticking -- its window is most likely "
                "in the background. Switch to the game and retry.")

    # ----------------------------------------------------------------- calls

    def call(self, op, args=None, *, session=None, timeout=1.5):
        if op not in ("ping", "sample", "action", "verify"):
            raise ValueError("unknown_op")
        with self.busy:
            return self._call(op, args, timeout, session)

    def _call(self, op, args, timeout, session):
        self.require_ready()
        with self.cv:
            # Re-read under the lock: require_ready() only proves the link was
            # up a moment ago, and the reader thread can drop it at any time.
            conn = self.conn
            if conn is None:
                raise GameNotConnected("the game disconnected before the call went out")
            if session != self.session or op == "action" and (self.paused or time.monotonic() - self.last_hb > 1.8):
                raise GameNotConnected("stale_target")
            self.replies.clear()
            until = self.ticks + 2000
            if op == "action":
                remaining = int((args["expires"] - time.time()) * 1000)
                if remaining <= 0:
                    raise GameNotConnected("expired_plan")
                until = min(until, self.ticks + remaining)
            self.seq += 1
            seq = self.seq
        payload = {"t": "req", "v": 1, "session": session, "until_ms": until, "seq": seq, "op": op, "args": args or {}}
        try:
            conn.sendall(json.dumps(payload, separators=(",", ":")).encode() + b"\n")
        except OSError as e:
            raise GameNotConnected(f"lost the link while sending {op}: {e}") from e

        deadline = time.monotonic() + timeout
        with self.cv:
            while seq not in self.replies:
                if self.conn is not conn:
                    raise GameNotConnected(
                        f"the game reconnected while {op} was in flight; retry")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(
                        f"{op} did not answer within {timeout}s. The game may be "
                        f"in the background and not rendering frames.")
                self.cv.wait(timeout=min(0.5, remaining))
            if self.conn is not conn or session != self.session:
                raise GameNotConnected("stale_target")
            reply = self.replies.pop(seq)

        if not reply.get("ok"):
            raise RuntimeError(f"{op} failed in game: {reply.get('err')}: "
                               f"{reply.get('detail')}")
        return reply.get("data")
