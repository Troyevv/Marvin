"""Installed wheel, private temporary files and a loopback peer. No systemd or tunnel."""

import hashlib
import json
import os
import secrets
import select
import stat
import struct
import subprocess
import sys
import tempfile
import unittest
from contextlib import contextmanager
from itertools import permutations
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx

from marvin.core.storage import audit
from marvin.server import credentials, recovery
from marvin.server.credentials import FINGERPRINT, ROUTE_ID, fingerprint, service_secret
from marvin.server.runtime import open_core
from marvin.server.transport import route_secret


def digest(key):
    return hashlib.sha256(key).hexdigest()


class CredentialTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.profile = self.root / "state"
        self.local = self.profile / "mcp-route.key"
        self.source = self.root / "original"
        self.device = recovery.rotate(self.profile, self.source)
        self.old = self.source.read_bytes()
        self.directory = self.root / "credentials"
        self.directory.mkdir(mode=0o700)
        self.addCleanup(self.directory.chmod, 0o700)
        self.credential = self.directory / ROUTE_ID
        self.install(self.old)
        self.env = {"PATH": os.defpath, "CREDENTIALS_DIRECTORY": str(self.directory)}
        self.command = [sys.executable, "-I", "-m", "marvin.server", "--profile", self.profile]
        self.snapshot = self.root / "snapshot"
        with open_core(self.profile) as core:
            core.set_policy("server_read", "always")
            core.registry.core.backup(self.snapshot)

    def install(self, value):
        self.directory.chmod(0o700)
        self.credential.unlink(missing_ok=True)
        self.credential.write_bytes(value)
        self.credential.chmod(0o400)
        self.directory.chmod(0o500)

    def restore(self, mode, output=None):
        return recovery.recover(self.profile, self.snapshot, mode=mode, device_id=self.device,
                                sha256=digest(self.snapshot.read_bytes()), new_route_key=output)

    def rejected(self, *extra, env=None):
        result = subprocess.run([*self.command, "--systemd", *extra], env=self.env if env is None else env,
                                capture_output=True, timeout=10)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(result.stdout)
        self.assertNotIn(b"Traceback", result.stderr)
        self.assertFalse(self.old in result.stderr or b"private-test-value" in result.stderr)
        self.assertNotIn(os.fsencode(self.directory), result.stderr)

    @contextmanager
    def running(self, *args):
        with subprocess.Popen([*self.command, *args], env=self.env, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE) as child:
            try:
                self.assertTrue(select.select([child.stdout], [], [], 10)[0])
                line = child.stdout.readline()
                self.assertTrue(line)
                identity = json.loads(line)
                self.assertEqual(identity["device_id"], self.device)
                self.assertEqual(set(identity), {"device_id", "instance_id", "port"})
                self.assertFalse(self.old in Path(f"/proc/{child.pid}/cmdline").read_bytes())
                with httpx.Client(base_url=f"http://127.0.0.1:{identity['port']}", trust_env=False) as http:
                    yield http, identity["port"]
            finally:
                child.terminate()
                out, err = child.communicate(timeout=10)
                self.assertFalse(self.old in out + err)
            self.assertEqual(child.returncode, 0)

    def test_new_install_needs_explicit_provisioning_and_never_adopts_a_key(self):
        state = self.root / "new-state"
        output = self.root / "provisioned"
        command = [sys.executable, "-I", "-m", "marvin.server", "--profile", state, "--systemd"]
        failed = subprocess.run(command, env=self.env, capture_output=True, timeout=10)
        self.assertEqual(failed.returncode, 1)
        self.assertFalse(state.exists())
        init = [sys.executable, "-I", "-m", "marvin.server.recovery", "--profile", state,
                "--mode", "rotate", "--new-route-key", output]
        result = subprocess.run(init, capture_output=True, check=True, timeout=10)
        key = route_secret(output)
        self.assertFalse(key in result.stdout + result.stderr)
        self.assertFalse((state / "mcp-route.key").exists())
        with open_core(state) as core:
            self.assertIn(core.device_id.encode(), result.stdout)
            self.assertEqual(core.registry.core.run(fingerprint), digest(key))
        failed = subprocess.run([*init[:-1], self.root / "unused"], capture_output=True, timeout=10)
        self.assertEqual(failed.returncode, 1)
        self.assertFalse((self.root / "unused").exists())

    def test_sync_failure_before_binding_leaves_previous_route(self):
        output = self.root / "unconfirmed"
        with patch.object(os, "fsync", side_effect=[None, OSError("sync failed")]):
            with self.assertRaises(OSError):
                recovery.rotate(self.profile, output, device_id=self.device)
        self.assertTrue(output.exists())
        with open_core(self.profile) as core, patch.dict(os.environ, self.env):
            self.assertTrue(service_secret(core.registry.core) == self.old)
            self.install(output.read_bytes())
            with self.assertRaises(PermissionError):
                service_secret(core.registry.core)

    def test_service_peer_fixed_port_restart_and_live_recheck(self):
        payload = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        headers = {"Accept": "application/json, text/event-stream", "X-Marvin-Origin": self.old.decode()}
        for _ in range(2):
            with self.running("--systemd") as (http, port):
                self.assertEqual(port, 8766)
                self.assertFalse(self.local.exists())
                self.assertEqual(http.post("/mcp", json=payload).status_code, 403)
                reply = http.post("/mcp", headers=headers, json=payload)
                self.assertEqual(reply.status_code, 200)
                self.assertEqual(reply.json()["result"]["tools"][0]["name"], "marvin_server_get_info")
                self.assertFalse(self.old in reply.content + http.get("/readyz").content)
                self.install(secrets.token_hex(32).encode())
                self.assertEqual(http.get("/readyz").status_code, 503)
                self.assertEqual(http.post("/mcp", headers=headers, json=payload).status_code, 503)
                self.directory.chmod(0o700)
                self.credential.unlink()
                self.assertEqual(http.get("/readyz").status_code, 503)
                self.assertEqual(http.get("/healthz").status_code, 200)
                self.assertFalse(self.credential.exists() or self.local.exists())
            self.install(self.old)
        self.assertEqual(self.credential.stat().st_mode & 0o777, 0o400)
        for path in self.profile.iterdir():
            self.assertFalse(self.old in path.read_bytes())

    def test_installed_policy_cli_before_n8n_live_mcp_revoke_and_restart(self):
        sock = self.root / "operator.sock"

        def policy(*args):
            output = subprocess.check_output(
                [Path(sys.executable).with_name("marvin-serverctl"), "--socket", sock, "policy", *args],
                text=True, timeout=10)
            self.assertNotIn(self.old.decode(), output)
            return output

        def info(http):
            response = http.post("/mcp", headers={"Accept": "application/json, text/event-stream",
                                                  "X-Marvin-Origin": self.old.decode()},
                                 json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                       "params": {"name": "marvin_server_get_info", "arguments": {}}})
            return response.json()["result"]

        with open_core(self.profile) as core:
            core.set_policy("server_read", "denied")
        with self.running("--systemd") as (http, _):
            self.assertTrue(sock.is_socket())
            self.assertTrue(info(http)["isError"])
            policy("grant", "server_read", "--scope", "always")
            self.assertEqual(info(http)["structuredContent"]["data"]["device_id"], self.device)
            policy("grant", "server_system_read", "--scope", "session")
            listing = policy("list")
            self.assertRegex(listing, "server_read .*постоянно")
            self.assertRegex(listing, "server_system_read .*до остановки службы")
        self.assertFalse(sock.exists())
        with self.running("--systemd", "--workflows", self.root / "missing") as (http, _):
            self.assertRegex(policy("list"), "server_system_read .*закрыто")
            self.assertEqual(info(http)["structuredContent"]["data"]["sources"]["n8n"], "degraded")
            policy("revoke", "server_read")
            self.assertEqual(info(http)["structuredContent"]["code"], "permission_denied")
        with open_core(self.profile, create=False) as core:
            self.assertFalse(core.registry.access.live["server_read"].value)
            events = core.registry.core.run(lambda db: [tuple(row) for row in db.execute(
                "SELECT event, object_id FROM audit WHERE event LIKE 'policy.%' ORDER BY id")])
            self.assertIn(("policy.session", "server_system_read"), events)
            self.assertEqual(events[-1], ("policy.denied", "server_read"))

    def test_no_implicit_selection_or_fallback(self):
        with self.running():
            local = route_secret(self.local)
        self.assertFalse(local == self.old)
        self.rejected(env={"PATH": os.defpath})
        self.rejected("--port", "0")
        self.install(b"private-test-value")
        self.rejected()
        self.install(local)
        self.rejected()
        self.directory.chmod(0o700)
        self.credential.unlink()
        self.directory.chmod(0o500)
        self.rejected()
        self.install(self.old)
        with self.running("--systemd") as (http, _):
            self.assertEqual(http.post("/mcp", headers={"X-Marvin-Origin": local.decode()}).status_code, 403)
        self.local.chmod(0o400)
        with self.assertRaises(PermissionError):
            route_secret(self.local)
        self.assertTrue(local == self.local.read_bytes())

    def test_file_format_and_unsafe_paths(self):
        with open_core(self.profile) as core, patch.dict(os.environ, self.env):
            store = core.registry.core
            self.assertTrue(self.old == service_secret(store))
            for value in (b"", self.old + b"\n", b"G" * 64, self.old[:-1], self.old + b"x" * 4096):
                self.install(value)
                with self.assertRaises(ValueError):
                    service_secret(store)
            self.install(self.old)
            for mode in (0, 0o600, 0o440, 0o444, 0o401):
                self.credential.chmod(mode)
                with self.assertRaises(PermissionError):
                    service_secret(store)
            self.install(self.old)
            self.directory.chmod(0o700)
            with self.assertRaises(PermissionError):
                service_secret(store)
            self.credential.unlink()
            self.credential.symlink_to(self.source)
            self.directory.chmod(0o500)
            with self.assertRaises(OSError):
                service_secret(store)
            self.install(self.old)
            (self.root / "alias").hardlink_to(self.credential)
            with self.assertRaises(PermissionError):
                service_secret(store)
            link = self.root / "redirect"
            link.symlink_to(self.directory)
            for name in ("", "relative", str(link), str(self.profile), str(self.directory / "..")):
                with patch.dict(os.environ, CREDENTIALS_DIRECTORY=name), self.assertRaises((OSError, ValueError)):
                    service_secret(store)

    def test_linux_acl_layout_only_accepts_named_read_access(self):
        # Pure input to the Linux ACL check. Does not set ACLs or switch UID.
        info = SimpleNamespace(st_uid=0, st_mode=stat.S_IFREG | 0o440)
        acl = bytes.fromhex("02000000 01000400ffffffff 02000400e8030000 "
                            "04000000ffffffff 10000400ffffffff 20000000ffffffff")
        with (patch.object(os, "fstat", return_value=info), patch.object(os, "geteuid", return_value=1000),
              patch.object(os, "getxattr", return_value=acl) as read):
            self.assertTrue(credentials._private(42, 4))
            for bad in (acl[:-1], acl.replace(b"\xe8\x03", b"\xe9\x03"),
                        acl[:22] + b"\x04" + acl[23:], acl + acl[12:20]):
                read.return_value = bad
                self.assertFalse(credentials._private(42, 4))
            read.side_effect = PermissionError
            with self.assertRaises(PermissionError):
                credentials._private(42, 4)

    def test_acl_order_and_excess_permissions_for_file_and_directory(self):
        # Linux posix_acl_valid fixes the tag order for a single named UID.
        # Exercise the serialized xattr only, without granting real permissions.
        def entry(tag, rights, qualifier=0xFFFFFFFF):
            return struct.pack("<HHI", tag, rights, qualifier)

        for mode, rights in ((stat.S_IFREG | 0o440, 4), (stat.S_IFDIR | 0o550, 5)):
            info = SimpleNamespace(st_uid=0, st_mode=mode)
            owner, user = entry(1, rights), entry(2, rights, 1000)
            group, mask, other = entry(4, 0), entry(16, rights), entry(32, 0)
            valid = (owner, user, group, mask, other)
            with (self.subTest(mode=mode), patch.object(os, "fstat", return_value=info),
                  patch.object(os, "geteuid", return_value=1000), patch.object(os, "getxattr") as read):
                for order in permutations(valid):
                    read.return_value = struct.pack("<I", 2) + b"".join(order)
                    self.assertEqual(credentials._private(42, rights), order == valid)
                for invalid in (
                    (owner, user, entry(2, rights, 1001), group, mask, other),
                    (owner, user, group, entry(8, rights, 1001), mask, other),
                    (owner, entry(2, rights | 2, 1000), group, mask, other),
                    (owner, user, entry(4, rights), mask, other),
                    (owner, user, group, entry(16, rights | 2), other),
                    (owner, user, group, mask, entry(32, rights)),
                    (owner, user, group, other),
                ):
                    read.return_value = struct.pack("<I", 2) + b"".join(invalid)
                    self.assertFalse(credentials._private(42, rights))

    def test_sqlite_uses_only_current_binding_full_remains_closed_without_one(self):
        output = self.root / "new"
        recovery.rotate(self.profile, output, device_id=self.device)
        self.restore("sqlite")
        self.rejected()
        self.install(output.read_bytes())
        with self.running("--systemd"):
            pass
        self.restore("full")
        self.rejected()
        self.install(self.old)
        self.rejected()
        with self.running():
            self.assertTrue(self.local.exists())
        self.restore("sqlite")
        self.rejected()
        with open_core(self.profile) as core:
            self.assertIsNone(core.registry.core.run(fingerprint))
            self.assertFalse(any(g.value for g in core.registry.access.live.values()))

    def test_legacy_recovery_cannot_revive_a_snapshot_binding(self):
        # The #151 wheel preserves unknown preferences and appends a recovery
        # event without knowing that the route must be cleared or rebound.
        for mode in ("full", "sqlite"):
            with self.subTest(mode=mode), open_core(self.profile) as core, patch.dict(os.environ, self.env):
                store = core.registry.core
                core.set_policy("server_read", "denied")
                store.run(audit, "recovery." + mode, digest(self.snapshot.read_bytes()))
                with self.assertRaises(PermissionError):
                    service_secret(store)
            self.restore("sqlite")
            with open_core(self.profile) as core:
                self.assertIsNone(core.registry.core.run(fingerprint))
            new = self.root / mode
            recovery.rotate(self.profile, new, device_id=self.device)
            self.install(new.read_bytes())
            with open_core(self.profile) as core, patch.dict(os.environ, self.env):
                self.assertTrue(service_secret(core.registry.core) == new.read_bytes())

    def test_full_explicit_generation_and_offline_rotation(self):
        output = self.root / "new"
        command = [sys.executable, "-I", "-m", "marvin.server.recovery", "--profile", self.profile,
                   "--device-id", self.device, "--mode"]
        for mode in ("full", "rotate"):
            args = ["--backup", self.snapshot, "--sha256", digest(self.snapshot.read_bytes())] if mode == "full" else []
            result = subprocess.run([*command, mode, *args, "--new-route-key", output], check=True,
                                    capture_output=True, timeout=10)
            key = route_secret(output)
            self.assertFalse(key == self.old or key in result.stdout + result.stderr)
            self.rejected()
            self.install(key)
            with self.running("--systemd"):
                pass
            with open_core(self.profile) as core:
                self.assertEqual(core.registry.core.run(fingerprint), digest(key))
                self.assertFalse(any(g.value for g in core.registry.access.live.values()))
            for path in self.profile.iterdir():
                self.assertFalse(key in path.read_bytes())
            self.old = key
            output = self.root / "next"

    def test_failed_rotation_never_overwrites_key_or_rebinds(self):
        out = self.root / "next"
        with open_core(self.profile), self.assertRaises(BlockingIOError):
            recovery.rotate(self.profile, out, device_id=self.device)
        for path in (self.source, self.local, self.root / "absent" / "key"):
            with self.assertRaises((OSError, ValueError)):
                recovery.rotate(self.profile, path, device_id=self.device)
        with self.assertRaises(ValueError):
            recovery.rotate(self.profile, out, device_id="wrong")
        with self.assertRaises(ValueError):
            self.restore("sqlite", out)
        self.assertFalse(out.exists() or self.local.exists())
        self.assertTrue(self.source.read_bytes() == self.old)
        with open_core(self.profile) as core:
            self.assertEqual(core.registry.core.run(fingerprint), digest(self.old))
            core.registry.core.run(lambda db: db.execute("UPDATE local_preferences SET value='bad' WHERE name=?",
                                                         (FINGERPRINT,)))
        self.rejected()

    def test_process_loss_never_authorizes_an_uncommitted_key_and_retry_rotates(self):
        for mode, point in (("rotate", "file"), ("rotate", "published"), ("rotate", "transaction"),
                            ("rotate", "commit"), ("full", "file"), ("full", "published"),
                            ("full", "transaction"), ("full", "staged"), ("full", "exchange")):
            with self.subTest(mode=mode, point=point):
                with open_core(self.profile) as core:
                    previous = core.registry.core.run(fingerprint)
                old_key = self.credential.read_bytes()
                self.assertEqual(digest(old_key), previous)
                output = self.root / f"{mode}-{point}"
                child = subprocess.run([sys.executable, "-I", "-c", CRASH, self.profile, self.device,
                                        output, mode, point, self.snapshot], capture_output=True, timeout=10)
                self.assertEqual(child.returncode, 73, child.stderr)
                self.assertEqual(output.exists(), point != "file")
                committed = point in ("commit", "exchange")
                # The operator has not switched the LoadCredential source yet.
                # Probe startup before any other process can checkpoint the WAL.
                if committed:
                    self.rejected()
                elif point == "transaction":
                    self.install(route_secret(output))
                    self.rejected()
                    self.install(old_key)
                with open_core(self.profile) as core, patch.dict(os.environ, self.env):
                    store = core.registry.core
                    self.assertEqual(store.run(fingerprint), digest(output.read_bytes()) if committed else previous)
                    if committed:
                        with self.assertRaises(PermissionError):
                            service_secret(store)
                    else:
                        self.assertTrue(service_secret(store) == old_key)
                    if output.exists():
                        generated = route_secret(output)
                        self.assertFalse(generated in child.stdout + child.stderr)
                        self.install(generated)
                        if committed:
                            self.assertTrue(service_secret(store) == generated)
                        else:
                            with self.assertRaises(PermissionError):
                                service_secret(store)
                retry = output.with_suffix(".retry")
                if mode == "full":
                    self.restore("full", retry)
                else:
                    recovery.rotate(self.profile, retry, device_id=self.device)
                with open_core(self.profile) as core, patch.dict(os.environ, self.env):
                    with self.assertRaises(PermissionError):
                        service_secret(core.registry.core)
                    self.install(retry.read_bytes())
                    self.assertTrue(service_secret(core.registry.core) == retry.read_bytes())

    def test_crash_after_unbound_full_then_replay_of_old_snapshot(self):
        rotated = self.root / "rotated"
        recovery.rotate(self.profile, rotated, device_id=self.device)
        self.install(rotated.read_bytes())
        child = subprocess.run([sys.executable, "-I", "-c", CRASH, self.profile, self.device,
                                "", "full", "exchange", self.snapshot], capture_output=True, timeout=10)
        self.assertEqual(child.returncode, 73, child.stderr)
        self.rejected()
        for mode in ("sqlite", "full", "sqlite"):
            self.restore(mode)
            with open_core(self.profile) as core, patch.dict(os.environ, self.env):
                store = core.registry.core
                self.assertIsNone(store.run(fingerprint))
                for key in (self.old, rotated.read_bytes()):
                    self.install(key)
                    with self.assertRaises(PermissionError):
                        service_secret(store)
        self.assertFalse(self.local.exists())


# Kill the process inside the real file/transaction lifecycle. No production fault switches.
CRASH = """
import hashlib, os, sys
from pathlib import Path
from unittest.mock import patch
from marvin.server import recovery as r

profile, device, output, mode, point, backup = sys.argv[1:]
profile, backup = Path(profile), Path(backup)
output = Path(output) if output else None
publish, bind, run = r._publish, r._bind, r.Store.run

def exchange(parent, source, dest, existing):
    if not existing and point == "file":
        os._exit(73)
    if existing and point == "staged":
        os._exit(73)
    publish(parent, source, dest, existing)
    if point == ("exchange" if existing else "published"):
        os._exit(73)

def binding(*args):
    bind(*args)
    if point == "transaction":
        os._exit(73)

def execute(store, fn, *args):
    result = run(store, fn, *args)
    if fn is binding and point == "commit":
        os._exit(73)
    return result

with patch.object(r, "_publish", exchange), patch.object(r, "_bind", binding), patch.object(r.Store, "run", execute):
    if mode == "rotate":
        r.rotate(profile, output, device_id=device)
    else:
        r.recover(profile, backup, device_id=device, sha256=hashlib.sha256(backup.read_bytes()).hexdigest(),
                  mode=mode, new_route_key=output)
"""
