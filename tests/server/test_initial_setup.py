"""Trusted terminal, installed CLI and the existing operator socket, on disposable profiles."""

import asyncio
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

import httpx

from marvin.server.n8n.management import PREFIX
from marvin.server.n8n.runtime import workflows
from marvin.server.operator import exchange
from marvin.server.runtime import open_core
from marvin.server.transport import local_server
from test_deployment import installer
from test_n8n_registration import Fixture, request


CHAT = {"server_read"}
WORKFLOWS = {"server_workflow_catalog", "server_workflow_read", "server_operations"}


def console(answers, run):
    master, slave = os.openpty()
    try:
        with (os.fdopen(slave, "r") as stdin, os.fdopen(os.dup(slave), "w") as stdout,
              patch.object(sys, "stdin", stdin), patch.object(sys, "stdout", stdout),
              patch.object(installer, "as_server", run)):
            os.write(master, answers.encode())
            installer.initial_setup()
    finally:
        os.close(master)


class SetupTests(unittest.TestCase):
    def test_exact_choices_decline_skip_invalid_eof_and_no_implicit_consent(self):
        for answers, grants in [("1\nyes\n", CHAT), ("2\nДА\n", WORKFLOWS), ("3\nда\n", CHAT | WORKFLOWS),
                                ("\n", set()), ("0\n", set()), ("3\nнет\n", set()), ("3\n\n", set()),
                                ("4\nда\n", set()), ("3\n\x04", set()), ("\x04", set())]:
            calls = []
            with self.subTest(answers=answers):
                console(answers, lambda *args: calls.append(args))
                self.assertCountEqual(calls, [("-m", "marvin.server.operator", "policy", "grant", name,
                                               "--scope", "always") for name in grants])

    def test_pipe_cannot_grant_and_partial_failure_is_reported(self):
        for stream in (io.StringIO("3\nда\n"), None):
            with (patch.object(sys, "stdin", stream), patch.object(sys, "stdout", io.StringIO()),
                  patch.object(installer, "as_server") as run):
                installer.initial_setup()
                run.assert_not_called()
        with patch.object(installer, "as_server", side_effect=[None, OSError()]) as run:
            with self.assertRaisesRegex(ValueError, "Часть прав.*policy list"):
                console("3\nда\n", run)
            self.assertEqual(run.call_count, 2)


class PolicySocketTests(Fixture, unittest.IsolatedAsyncioTestCase):
    async def test_real_choices_then_registration_and_separate_uid_authority(self):
        sock = self.root / "operator.sock"
        cli = Path(sys.executable).with_name("marvin-serverctl")

        def installed(*args):
            subprocess.run([cli, "--socket", sock, *args[2:]], check=True, capture_output=True, timeout=10)

        with open_core(self.profile) as core:
            async with workflows(core, None, policy_socket=sock):
                await asyncio.to_thread(console, "3\nда\n", installed)
                rights = await asyncio.to_thread(exchange, sock, "policy.list", {})
                self.assertEqual({name for name, row in rights.items() if row["active"]}, CHAT | WORKFLOWS)
                for name in CHAT | WORKFLOWS:
                    self.assertEqual(rights[name]["scope"], "always")
                with self.assertRaisesRegex(ValueError, "permission_denied"):
                    await asyncio.to_thread(exchange, sock, "list", {})
        self.assertFalse(sock.exists())

        directory = self.root / "settings"
        directory.mkdir(mode=0o700)
        settings = dict(operator_uid=os.geteuid(), operator_socket=str(sock), management_host="127.0.0.1",
                        management_peer="127.0.0.1", n8n_port=self.peer.server_port, allowed_ids=["wf1"],
                        header_ids={"echo": "header-1"})
        for name, value in {"settings.json": json.dumps(settings), "manage-read": "r"*64,
                            "manage-propose": "p"*64, "workflow-list": "synthetic-list",
                            "workflow-read": "synthetic-api"}.items():
            file = directory / name
            file.touch(mode=0o600)
            file.write_text(value)
        core = self.enterContext(open_core(self.profile, create=False))
        await self.enterAsyncContext(local_server(core, 0))
        api, port = await self.enterAsyncContext(workflows(core, directory, True, policy_socket=sock))
        self.assertEqual((await asyncio.to_thread(exchange, sock, "list", {}))["items"], [])
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}{PREFIX}", trust_env=False,
                                     headers={"Authorization": "Bearer " + "p"*64}) as form:
            data = request().model_dump(mode="json", exclude_none=True)
            response = await form.post("proposals", json=data)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["state"], "awaiting_approval")
            self.assertFalse(self.peer.posts)
            await asyncio.to_thread(exchange, sock, "policy.revoke", {"grant": "server_operations"})
            denied = await form.post("proposals", json=data | {"idempotency_key": "new"})
            self.assertEqual(denied.status_code, 403)

        # Only the registration authority is delegated. Neither UID can assume the other role.
        api.reg.operator_uid = os.geteuid() + 1
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            await asyncio.to_thread(exchange, sock, "list", {})
        def delegated_peer(connection):
            return os.geteuid() if connection.getpeername() else api.reg.operator_uid

        with patch("marvin.server.operator.peer_uid", side_effect=delegated_peer):
            with self.assertRaisesRegex(ValueError, "permission_denied"):
                await asyncio.to_thread(exchange, sock, "policy.grant", {"grant": "server_command", "scope": "always"})
        self.assertFalse(core.registry.access.live["server_command"].value)

    async def test_degraded_workflows_and_invalid_wire_commands(self):
        core = self.enterContext(open_core(self.profile))
        sock = self.root / "operator.sock"
        async with workflows(core, self.root / "missing", policy_socket=sock):
            self.assertTrue(core.registry.workflow_problem)
            for args in ({"grant": "read", "scope": "always"}, {"grant": "server_read", "scope": "denied"},
                         {"grant": "server_read", "scope": "always", "uid": os.geteuid()},
                         {"grant": ["server_read"], "scope": "always"}):
                with self.assertRaisesRegex(ValueError, "invalid_argument"):
                    await asyncio.to_thread(exchange, sock, "policy.grant", args)
            rights = await asyncio.to_thread(exchange, sock, "policy.list", {})
            self.assertTrue(all(row["scope"] == "denied" for row in rights.values()))
