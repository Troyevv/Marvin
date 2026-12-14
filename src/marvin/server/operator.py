"""Local policy and registration commands for the running Server."""

from marvin.core.language import descriptor
from marvin.core.language import entrypoint, tr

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
POLICY_SOCKET = Path("/var/lib/marvin-server/operator.sock")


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


def policy(core, action, args):
    access = core.registry.access
    with access.lock:
        if access.policy_problem:
            raise ValueError("needs_review")
        if action == "policy.list" and not args:
            return {name: dict(title=permission.title, active=bool(access.live[name].value),
                               scope="always" if access.permanent[name].value else
                               "session" if access.live[name].value else "denied")
                    for name, permission in access.catalog.permissions.items()}
        grant = args.get("grant")
        if type(grant) is not str or grant not in access.catalog.permissions:
            raise ValueError("invalid_argument")
        if action == "policy.revoke" and set(args) == {"grant"}:
            scope = "denied"
        elif (action == "policy.grant" and set(args) == {"grant", "scope"}
              and args["scope"] in ("always", "session")):
            scope = args["scope"]
        else:
            raise ValueError("invalid_argument")
        core.set_policy(grant, scope)
        return dict(grant=grant, scope=scope)


def dispatch(reg, uid, command, core=None):
    action = command.get("command")
    args = command.get("args")
    if set(command) != {"command", "args"} or type(args) is not dict or type(action) is not str:
        raise ValueError("invalid_argument")
    if action.startswith("policy."):
        # A delegated registration operator has no authority over Core policy.
        if core is None or uid != os.geteuid():
            raise ValueError("permission_denied")
        return policy(core, action, args)
    if reg is None:
        raise ValueError("permission_denied")
    reg.require_operator(uid)
    reg.ops.provider.access.require_module("n8n")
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
async def operator_socket(reg, path, *, core=None):
    check_directory(path, os.geteuid())
    clients = set()

    async def handle(reader, writer):
        clients.add(asyncio.current_task())
        try:
            uid = peer_uid(writer.get_extra_info("socket"))
            if core is None or uid != os.geteuid():
                if reg is None:
                    raise ValueError("permission_denied")
                reg.require_operator(uid)
            raw = await asyncio.wait_for(reader.readuntil(b"\n"), 5)
            result = await asyncio.to_thread(dispatch, reg, uid, _decode(raw), core)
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
    if command.startswith("policy.") and info.st_uid != os.geteuid():
        raise PermissionError()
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


def policy_command(opts):
    args = {}
    if opts.command != "list":
        args["grant"] = opts.grant
    if opts.command == "grant":
        args["scope"] = opts.scope
    result = exchange(opts.socket or POLICY_SOCKET, "policy." + opts.command, args)
    if opts.command == "list":
        labels = {"always": tr("server.operator", "permanent"), "session": tr("server.operator", "until service stops"), "denied": tr("server.operator", "blocked")}
        for name, item in result.items():
            state = labels[item["scope"]]
            if item["scope"] == "always" and not item["active"]:
                state += tr("server.operator", ", paused")
            print(f"{name} · {descriptor(item['title'])} — {state}")
    else:
        print({"always": tr("server.operator", "Permanent permission granted"), "session": tr("server.operator", "Permission granted until service stops"),
               "denied": tr("server.operator", "Permission revoked")}[result["scope"]], result["grant"])


@entrypoint
def main():
    from marvin.core import language
    profile = language.server_profile()
    language.activate(language.resolve(profile) if (profile / language.FILE).is_file() else "ru")
    parser = argparse.ArgumentParser(description=tr("server.operator", "Marvin Server permissions and registrations"))
    parser.add_argument("--socket", type=Path)
    groups = parser.add_subparsers(dest="group", required=True)
    rights = groups.add_parser("policy", help=tr("server.operator", "Core permissions as service user"))
    actions = rights.add_subparsers(dest="command", required=True)
    actions.add_parser("list", help=tr("server.operator", "Show permissions and expiry"))
    grant = actions.add_parser("grant", help=tr("server.operator", "Grant one permission"))
    grant.add_argument("grant")
    grant.add_argument("--scope", required=True, choices=["session", "always"],
                       help=tr("server.operator", "session replaces permanent permission with temporary permission until service stops"))
    actions.add_parser("revoke", help=tr("server.operator", "Revoke one permission")).add_argument("grant")
    commands = groups.add_parser("workflows").add_subparsers(dest="command", required=True)
    for name in ("validate", "apply", "disable", "enable", "remove"):
        sub = commands.add_parser(name, help=tr("server.operator", "Request JSON via stdin"))
        if name == "disable":
            sub.add_argument("--drain", action="store_true")
    page = commands.add_parser("list")
    page.add_argument("--query")
    page.add_argument("--limit")
    page.add_argument("--cursor")
    for name in ("show", "drain"):
        commands.add_parser(name).add_argument("id")
    operations = groups.add_parser("operations").add_subparsers(dest="command", required=True)
    for name in ("show", "approve", "deny"):
        sub = operations.add_parser(name)
        sub.add_argument("id")
        if name in ("approve", "deny"):
            sub.add_argument("--digest", required=True)
    opts = parser.parse_args()
    action = opts.command
    if opts.group == "operations" and action == "show":
        action = "status"
    try:
        if opts.group == "policy":
            return policy_command(opts)
        opts.socket = opts.socket or DEFAULT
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
        if opts.group == "policy":
            parser.exit(1, tr("server.operator", "Command failed. Check service user, socket path and permissions via policy list (") + safe_error(exc) + ").\n")
        parser.exit(1, safe_error(exc) + "\n")


if __name__ == "__main__":
    main()
