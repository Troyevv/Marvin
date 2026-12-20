"""Non-root installed Server, real owner socket and authenticated loopback Gateway."""

import json
import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import time
import unittest

import httpx

from marvin.server.operator import exchange


class GamingProvider(unittest.TestCase):
    def test_journal_restart_and_revoke(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        profile = root / "profile"
        operator = root / "operator.sock"
        journal = root / "game.jsonl"
        batch = dict(version=1, producer="peer", stream="main", game="example", campaign="world",
                     branch="one", session="run", stream_epoch=1, revision=1, through=1,
                     snapshot=True, complete=True, records=[dict(version=1, subject="stock", position=1,
                     occurred_ms=None, kind="measurement", value=7, unit="count")])
        journal.write_text(json.dumps(batch)+"\n")
        for attempt in range(2):
            with subprocess.Popen([sys.executable, "-I", "-m", "marvin.server", "--profile", profile, "--gaming"],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=root, env={"PATH":os.defpath}) as child:
                try:
                    self.assertTrue(select.select([child.stdout],[],[],10)[0])
                    line = child.stdout.readline()
                    if not line:
                        self.fail(child.communicate(timeout=5)[1])
                    device = json.loads(line)
                    if not attempt:
                        for grant in ("server_gaming","server_operations"):
                            exchange(operator, "policy.grant", dict(grant=grant, scope="always"))
                        sid = exchange(operator, "gaming.connect", dict(adapter="journal", producer="peer",
                            game_id="example",folder=str(journal)))["source_id"]
                        exchange(operator,"gaming.permit",dict(source_id=sid,right="external",enabled=True))
                    with httpx.Client(trust_env=False, headers={"Accept":"application/json, text/event-stream",
                        "X-Marvin-Origin":(profile/"mcp-route.key").read_text()}) as client:
                        def call():
                            response = client.post(f"http://127.0.0.1:{device['port']}/mcp",json=dict(jsonrpc="2.0",
                                id=1,method="tools/call",params=dict(name="marvin_server_gaming_query_state",
                                arguments=dict(source_id=sid))))
                            return response.json()["result"]
                        deadline = time.monotonic()+5
                        while True:
                            result = call()
                            self.assertFalse(result.get("isError"),result)
                            data = result["structuredContent"]["data"]
                            if data["items"] or time.monotonic() > deadline:
                                break
                            time.sleep(.05)
                        self.assertEqual(data["origin"]["device_id"],device["device_id"])
                        self.assertEqual([r["value"] for r in data["items"]],[7])
                        if attempt:
                            self.assertEqual(data["origin"]["view_revision"],revision)
                            exchange(operator,"gaming.disconnect",dict(source_id=sid))
                            self.assertTrue(call()["isError"])
                        revision = data["origin"]["view_revision"]
                finally:
                    child.terminate()
                    child.wait(timeout=8)
