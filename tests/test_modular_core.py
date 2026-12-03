import multiprocessing
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from marvin.core.catalog import CATALOG, Catalog, Manifest, Permission
from marvin.mcp.access import LocalAccess


def read_peer(access, channel):
    try:
        channel.send(access.require("example.read"))
        channel.recv()
        access.require("example.read")
    except ValueError as error:
        channel.send(str(error))
    finally:
        channel.close()


class Compatibility(unittest.TestCase):
    def setUp(self):
        self.profile = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.example = Manifest("example", 1, permissions=(Permission("example.read", "Example", "read"),))
        self.catalog = Catalog((*CATALOG.modules.values(), self.example))

    def open(self, catalog):
        access = LocalAccess(self.profile, catalog)
        access.restore_policy()
        return access

    def test_unknown_remains_inactive_after_install_and_reinstall(self):
        (self.profile / "access-policy.json").write_text('{"allowed":["read","example.read"],"extension":17}')
        self.open(CATALOG).require("read")
        access = self.open(self.catalog)
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            access.require("example.read")
        access.set_policy("example.read", "always")
        self.open(self.catalog).require("example.read")
        self.open(CATALOG)
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.open(self.catalog).require("example.read")
        self.assertIn('"extension":17', (self.profile / "access-policy.json").read_text())

    def test_grant_identity_survives_restart_but_not_regrant(self):
        access = self.open(self.catalog)
        access.set_policy("example.read", "always")
        original = access.grant_identity("example.read")
        access = self.open(self.catalog)
        self.assertEqual(access.grant_identity("example.read"), original)
        access.set_policy("example.read", "denied")
        with self.assertRaises(ValueError):
            access.grant_identity("example.read")
        access.set_policy("example.read", "always")
        self.assertNotEqual(access.grant_identity("example.read"), original)

    def test_contract_change_denies_old_approval(self):
        for changed in (replace(self.example, name="other"), replace(self.example,
                permissions=(replace(self.example.permissions[0], revision=2),))):
            self.open(self.catalog).set_policy("example.read", "always")
            access = self.open(Catalog((*CATALOG.modules.values(), changed)))
            with self.assertRaisesRegex(ValueError, "permission_denied"):
                access.require("example.read")

    def test_named_right_revoked_across_spawn(self):
        access = self.open(self.catalog)
        access.set_policy("example.read", "session")
        ctx = multiprocessing.get_context("spawn")
        parent, child = ctx.Pipe()
        proc = ctx.Process(target=read_peer, args=(access, child))
        proc.start()
        child.close()
        try:
            self.assertTrue(parent.poll(10))
            self.assertEqual(parent.recv(), access.require("example.read"))
            access.module("example", False)
            parent.send(True)
            self.assertTrue(parent.poll(10))
            self.assertEqual(parent.recv(), "permission_denied")
        finally:
            parent.close()
            proc.join(5)
            if proc.is_alive():
                proc.kill()
                proc.join()
        self.assertEqual(proc.exitcode, 0)

    def test_collision_and_dependency_validation(self):
        for modules in ((self.example, self.example), (self.example, replace(self.example, name="other")),
                        (replace(self.example, dependencies=("missing",)),),
                        (replace(self.example, api_version=9),)):
            with self.assertRaises(ValueError):
                Catalog(modules)


class Registration(unittest.IsolatedAsyncioTestCase):
    async def test_provider_collision_rolls_back_only_its_own_tools(self):
        from types import SimpleNamespace
        from marvin.core.modules import EventBus, Module, Registry
        from marvin.mcp.gateway import Gateway

        healthy = Manifest("example", 1, permissions=(Permission("example.read", "Read", "read"),))
        broken = Manifest("broken", 1, permissions=(Permission("broken.read", "Read", "read"),))
        access = LocalAccess(catalog=Catalog((*CATALOG.modules.values(), healthy, broken)))
        registry = Registry({}, EventBus(), access)
        gateway = Gateway("test", probe=SimpleNamespace(access=access))

        class Provider(Module):
            def register_tools(self, gateway):
                @gateway.guarded(self.manifest.permissions[0].id, name=self.manifest.name + "_status")
                def status() -> str:
                    return self.state

                if self.manifest.name == "broken":
                    gateway.guarded("example.read", name="example_status")(status)

        for name in registry.modules:
            access.module(name, False)
        for descriptor in (healthy, broken):
            registry.register(Provider(descriptor, {}))
        registry.register_tools(gateway)
        for name in ("example", "broken"):
            await registry.change(name, True)
        self.assertEqual(registry.modules["broken"].state, "degraded")
        self.assertEqual([t.name for t in await gateway.list_tools()], ["example_status"])
        access.set_grant("example.read", True)
        epoch = access.require("example.read")
        await registry.change("example", False)
        self.assertEqual(await gateway.list_tools(), [])
        await registry.change("example", True)
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            access.require("example.read", epoch)

    async def test_stop_even_when_policy_file_cannot_be_saved(self):
        from contextlib import closing
        from unittest.mock import patch
        from marvin.core.modules import EventBus, Registry
        from marvin.core.storage import Store

        with tempfile.TemporaryDirectory() as temporary:
            profile = Path(temporary)
            access = LocalAccess(profile)
            with closing(Store(profile, "core")) as core:
                registry = Registry({"core": core}, EventBus(), access)
                await registry.configure("desktop", True)
                access.set_policy("image", "always")
                with patch.object(access, "write_policy", side_effect=OSError("read-only")):
                    with self.assertRaises(OSError):
                        await registry.configure("desktop", False)
                self.assertEqual(registry.modules["desktop"].state, "stopped")
                self.assertFalse(registry.settings()["desktop"])
                with self.assertRaises(ValueError):
                    access.require("image")
                reopened = LocalAccess(profile)
                after_restart = Registry({"core": core}, EventBus(), reopened)
                await after_restart.change("desktop", False)
                await after_restart.configure("desktop", True)
                reopened.restore_policy()
                with self.assertRaises(ValueError):
                    reopened.require("image")
