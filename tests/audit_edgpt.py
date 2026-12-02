"""Run the four original tools on a synthetic journal in an isolated directory."""

import argparse
import asyncio
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

SOURCE_REF = "7def7061d87a05e054a4d9f791f197c7b8908692"
SCHEMAS = Path(__file__).resolve().parents[1] / "docs/integration/edgpt-tools.json"


def verify_checkout(checkout: Path):
    commit = subprocess.check_output(
        ["git", "-C", checkout, "rev-parse", "HEAD"], text=True
    ).strip()
    if commit != SOURCE_REF or subprocess.check_output(
        ["git", "-C", checkout, "status", "--porcelain"]
    ):
        raise RuntimeError("Expected a clean EDGPT checkout at " + SOURCE_REF)


async def audit(checkout: Path, directory: Path):
    journals = directory / "journals"
    journals.mkdir()
    os.environ.update(
        ELITE_JOURNAL_DIR=str(journals), EDGPT_DATA_DIR=str(directory / "data")
    )
    sys.path.insert(0, str(checkout / "bin"))
    from mcp_server import mcp

    event = {
        "event": "Location",
        "StarSystem": "Probe System",
        "timestamp": "2001-01-01T00:00:00Z",
    }
    (journals / "Journal.01.log").write_text(json.dumps(event) + "\n")
    (journals / "Status.json").write_text('{"Flags":42}')
    (journals / "NavRoute.json").write_text('{"Route":[]}')
    expected = json.loads(SCHEMAS.read_bytes())
    tools = {tool.name: tool for tool in await mcp.list_tools()}
    for name, schema in expected.items():
        assert schema == {
            "inputSchema": tools[name].inputSchema,
            "outputSchema": tools[name].outputSchema,
        }
        blocks = await mcp.call_tool(
            name, {"count": 0} if name == "get_recent_events" else {}
        )
        data = json.loads(blocks[0].text)
        if name == "get_elite_state":
            assert data["location_event"] == event and data["recent_events"] == [event]
        else:
            assert (
                data
                == {
                    "get_status": {"Flags": 42},
                    "get_navroute": {"Route": []},
                    "get_recent_events": event,
                }[name]
            )
        print(name, "OK")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("checkout", type=Path)
    checkout = parser.parse_args().checkout.resolve()
    verify_checkout(checkout)
    with tempfile.TemporaryDirectory() as temp:
        asyncio.run(audit(checkout, Path(temp)))
