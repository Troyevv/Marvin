"""Exercise both catalogs in one interpreter without importing the Linux runtime."""

import tempfile
import unittest
from pathlib import Path

from marvin.core.catalog import CATALOG as WINDOWS
from marvin.mcp.access import GRANTS, MODULES, OWNERS, LocalAccess
from marvin.server.descriptor import CATALOG as SERVER


class ServerPolicyCompatibility(unittest.TestCase):
    def test_windows_defaults_and_profile_survive_server_policy_edits(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        desktop, server = root / "desktop", root / "server"
        desktop.mkdir()
        server.mkdir()
        base = desktop / "access-policy.json"
        legacy = b'{"version":1,"allowed":["read"]}'
        base.write_bytes(legacy)
        windows = LocalAccess(desktop)
        windows.restore_policy()
        windows.require("read")
        self.assertEqual(base.read_bytes(), legacy)
        windows.set_policy("desktop_metadata", "always")
        ids = {g: windows.grant_identity(g) for g in ("read", "desktop_metadata")}
        before = {p.name: p.read_bytes() for p in desktop.iterdir()}

        self.assertTrue(SERVER.owners.keys().isdisjoint(WINDOWS.owners))
        access = LocalAccess(server, catalog=SERVER)
        access.restore_policy()
        with self.assertRaisesRegex(ValueError, "invalid_policy"):
            access.set_policy("read", "always")
        access.set_policy("server_read", "always")
        access.set_policy("server_workflow_read", "always")
        access.revoke_policy("n8n")
        access.require("server_read")

        reopened = LocalAccess(desktop)
        reopened.restore_policy()
        self.assertIs(reopened.catalog, WINDOWS)
        self.assertIs(OWNERS, WINDOWS.owners)
        self.assertEqual(GRANTS, tuple(WINDOWS.owners))
        self.assertEqual(set(MODULES), WINDOWS.modules.keys() - {"core"})
        with self.assertRaisesRegex(ValueError, "invalid_policy"):
            reopened.set_policy("server_read", "always")
        for grant, identity in ids.items():
            self.assertEqual(reopened.grant_identity(grant), identity)
        self.assertEqual({p.name: p.read_bytes() for p in desktop.iterdir()}, before)
