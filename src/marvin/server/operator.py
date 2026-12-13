"""Local operator protocol limited to n8n registrations in the running Server."""

import argparse
import asyncio
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import re
import socket
import stat
import struct
import sys

from marvin.core.operations import canonical, sha
from .n8n.management import LIMIT, describe, listing, proposal, receipt, safe_error
from .n8n.publication import _decode
from .operations import OwnerDecision, RegistrationPlan

DEFAULT = Path("/run/marvin-server/operator.sock")


def peer_uid(connection):
    data = connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    return struct.unpack("3i", data)[1]


def check_directory(path, uid):
    for parent in path.parents:
        if parent == parent.parent:
            continue
        entry = parent.lstat()
        if (not stat.S_ISDIR(entry.st_mode) or entry.st_uid not in (0, uid)
                or (entry.st_mode & 0o022 and not entry.st_mode & stat.S_ISVTX)):
            raise PermissionError()
    folder = path.parent.stat()
    if folder.st_uid != uid or folder.st_mode & 0o027:
        raise PermissionError()


def dispatch(reg, uid, command):
    reg.require_operator(uid)
    reg.ops.provider.access.require_module("n8n")
    action = command.get("command")
    args = command.get("args")
    if set(command) != {"command", "args"} or type(args) is not dict:
        raise ValueError("invalid_argument")
    if action in ("apply", "validate", "disable", "enable", "remove"):
        item = proposal(json.dumps(args, ensure_ascii=False).encode())
        if action == "validate":
            return dict(valid=True, revision=reg.plan(item).revision)
        if item.action not in (("create", "update") if action == "apply" else (action,)):
            raise ValueError("invalid_argument")
        return receipt(reg.prepare(item, "operator"))
    if action == "list":
        return listing(reg, "registrations", args)
    if action in ("show", "drain") and set(args) == {"id"}:
        with reg.ops.core.lock:
            row = reg.book.snapshot.get(args["id"])
            if not row:
                raise ValueError("workflow_not_found")
            if action == "show":
                return dict(describe(reg, row), manifest=row.manifest.normalized())
            return reg.book.execution.drain(row.manifest.id, row.manifest.revision).model_dump()
    if action in ("status", "approve", "deny") and re.fullmatch("[0-9a-f]{32}", args.get("id", "")):
        op = reg.ops.get(args["id"], remote=True)
        if not isinstance(op.plan, RegistrationPlan):
            raise ValueError("permission_denied")
        if action == "status" and set(args) == {"id"}:
            return dict(receipt(op), plan=op.plan.model_dump(mode="json"))
        if action != "status" and set(args) == {"id", "digest"} and args["digest"] == op.digest:
            decision = OwnerDecision(**op.binding(), allow=action == "approve")
            reg.ops.decide(decision, operator_uid=uid)
            return receipt(reg.ops.get(args["id"], remote=True))
        raise ValueError("conflict")
    raise ValueError("invalid_argument")


def bind_operator(listener, path):
    try:
        listener.bind(str(path))
        return
    except OSError:
        entry = path.lstat()
        if not stat.S_ISSOCK(entry.st_mode) or entry.st_uid != os.geteuid():
            raise
    # A killed runtime leaves its socket behind. Only unlink a refused,
    # unchanged socket owned by the service in its protected directory.
    with socket.socket(socket.AF_UNIX) as probe:
        probe.setblocking(False)
        try:
            probe.connect(str(path))
        except ConnectionRefusedError:
            if not os.path.samestat(entry, path.lstat()):
                raise
            path.unlink()
            listener.bind(str(path))
            return
    raise OSError("operator socket in use")


@asynccontextmanager
async def operator_socket(reg, path):
    check_directory(path, os.geteuid())
    clients = set()

    async def handle(reader, writer):
        clients.add(asyncio.current_task())
        try:
            uid = peer_uid(writer.get_extra_info("socket"))
            reg.require_operator(uid)
            raw = await asyncio.wait_for(reader.readuntil(b"\n"), 5)
            result = await asyncio.to_thread(dispatch, reg, uid, _decode(raw))
            message = {"data": result}
        except Exception as exc:
            message = {"error": safe_error(exc)}
        try:
            writer.write(json.dumps(message).encode() + b"\n")
            await asyncio.wait_for(writer.drain(), 5)
        except (OSError, TimeoutError):
            pass
        finally:
            writer.close()
            clients.discard(asyncio.current_task())

    # Do not allow asyncio to silently unlink an existing operator socket.
    with socket.socket(socket.AF_UNIX) as listener:
        bind_operator(listener, path)
        bound = path.lstat()
        try:
            os.chmod(path, 0o660)
            server = await asyncio.start_unix_server(handle, sock=listener, limit=LIMIT)
            async with server:
                yield
        finally:
            if os.path.samestat(bound, path.lstat()):
                path.unlink()
            if clients:
                await asyncio.gather(*clients)


def exchange(path, command, args):
    info = path.lstat()
    check_directory(path, info.st_uid)
    if not stat.S_ISSOCK(info.st_mode) or info.st_mode & 0o007:
        raise PermissionError()
    with socket.socket(socket.AF_UNIX) as connection:
        connection.settimeout(15)
        connection.connect(str(path))
        if peer_uid(connection) != info.st_uid:
            raise PermissionError()
        connection.sendall(json.dumps(dict(command=command, args=args), ensure_ascii=False).encode() + b"\n")
        with connection.makefile("rb") as stream:
            result = _decode(stream.readline(1024 * 1024))
    if "error" in result:
        raise ValueError(result["error"])
    return result["data"]


def main():
    parser = argparse.ArgumentParser(description="Управление регистрациями Marvin Server")
    parser.add_argument("--socket", type=Path, default=DEFAULT)
    parser.add_argument("group", choices=["workflows", "operations"])
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("validate", "apply", "disable", "enable", "remove"):
        sub = commands.add_parser(name, help="JSON заявки через stdin")
        if name == "disable":
            sub.add_argument("--drain", action="store_true")
    page = commands.add_parser("list")
    page.add_argument("--query")
    page.add_argument("--limit")
    page.add_argument("--cursor")
    for name in ("show", "drain", "approve", "deny"):
        sub = commands.add_parser(name)
        sub.add_argument("id")
        if name in ("approve", "deny"):
            sub.add_argument("--digest", required=True)
    opts = parser.parse_args()
    action = opts.command
    if opts.group == "operations" and action == "show":
        action = "status"
    if (action in ("approve", "deny", "status")) != (opts.group == "operations"):
        parser.error("Неверная группа команды")
    try:
        if action in ("validate", "apply", "disable", "enable", "remove"):
            raw = sys.stdin.buffer.read(LIMIT + 1)
            if len(raw) > LIMIT:
                raise ValueError("size_limit")
            args = _decode(raw)
        elif action == "list":
            args = {k: v for k, v in vars(opts).items() if k in {"query", "limit", "cursor"} and v is not None}
        else:
            args = {"id": opts.id}
        if action in ("approve", "deny"):
            preview = exchange(opts.socket, "status", args)
            if sha(canonical(preview["plan"])) != opts.digest or preview["digest"] != opts.digest:
                raise ValueError("conflict")
            print(json.dumps(preview, ensure_ascii=False), file=sys.stderr, flush=True)
            args["digest"] = opts.digest
        result = exchange(opts.socket, action, args)
        if getattr(opts, "drain", False):
            if result["state"] == "succeeded":
                result["drain"] = exchange(opts.socket, "drain", {"id": args["registration_id"]})
            else:
                result["drain"] = "pending"
        print(json.dumps(result, ensure_ascii=False))
    except (ValueError, OSError, KeyError, RecursionError) as exc:
        parser.exit(1, safe_error(exc) + "\n")


if __name__ == "__main__":
    main()
