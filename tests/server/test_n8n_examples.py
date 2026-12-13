"""P2-D templates. No Docker daemon, installed n8n, network or runtime required."""

import json
from pathlib import Path
import shutil
import subprocess
import unittest

from marvin.server.n8n.manifest import Manifest
from marvin.server.n8n.publication import check_publication
from marvin.server.n8n.webhook import DomainError, Invocation, _reply

ROOT = Path(__file__).resolve().parents[2] / "packaging" / "server" / "n8n"
SAMPLES = {
    "echo_report": [
        ({"label": "mvp"}, {"label": "mvp", "count": 1}),
        ({"label": "🌙" * 80}, {"label": "🌙" * 80, "count": 1}),
    ],
    "count_warnings": [
        ({"statuses": ["ok", "warning", "ok"]}, {"warnings": 1}),
        ({"statuses": ["warning"] * 32}, {"warnings": 32}),
    ],
}
INVALID = {
    "echo_report": [{"label": value} for value in (None, 1, True, "", "x" * 81)],
    "count_warnings": [{"statuses": value} for value in ("ok", [], [1], ["OK"], ["ok"] * 33)],
}


def load(slug):
    contract = Manifest.model_validate_json((ROOT / "manifests" / f"{slug}.json").read_bytes())
    graph = json.loads((ROOT / "workflows" / f"{slug}.json").read_bytes())
    return contract, graph


def bind(contract, graph):
    hook, _ = graph["nodes"]
    hook["credentials"] = {"httpHeaderAuth": {"id": "synthetic"}}
    version = dict(workflowId=contract.n8n_workflow_id, versionId=contract.n8n_published_version_id,
                   nodes=graph["nodes"], connections=graph["connections"])
    data = dict(id=version["workflowId"], active=True, activeVersionId=version["versionId"],
                activeVersion=version, settings=graph["settings"])
    return check_publication(contract, json.dumps(data).encode(), allowed_ids=frozenset({data["id"]}),
                             header_ids={contract.credential_ref: "synthetic"})


class ExampleTests(unittest.TestCase):
    def test_inactive_import_and_publication(self):
        for folder in ("workflows", "manifests"):
            self.assertEqual({path.stem for path in (ROOT / folder).glob("*.json")}, set(SAMPLES))
        for slug in SAMPLES:
            contract, graph = load(slug)
            self.assertEqual((contract.id, contract.effect, contract.revision, contract.credential_ref),
                             (slug, "read", 1, slug))
            self.assertEqual(set(graph), {"name", "active", "nodes", "connections", "settings"})
            self.assertIs(graph["active"], False)
            hook, respond = graph["nodes"]
            for node in graph["nodes"]:
                self.assertNotIn("credentials", node)
            self.assertEqual(hook["typeVersion"], 2.3)
            self.assertEqual(respond["typeVersion"], 1.5)
            self.assertEqual(respond["parameters"]["respondWith"], "json")
            self.assertEqual(respond["parameters"]["options"], {"responseCode": 200})
            self.assertEqual(graph["settings"]["saveDataErrorExecution"], "none")
            self.assertEqual(graph["settings"]["saveDataSuccessExecution"], "none")
            pinned = bind(contract, graph)
            hook["parameters"]["authentication"] = "none"
            with self.assertRaisesRegex(ValueError, "workflow_publication_changed"):
                bind(pinned, graph)

    def test_strict_schemas_and_correlation(self):
        for slug, samples in SAMPLES.items():
            contract, graph = load(slug)
            pinned = bind(contract, graph)
            payload, result = samples[0]
            call = Invocation(pinned, "test-request", "test-device", json.dumps(payload).encode())
            for value in [{}, payload | {"extra": 1}, *INVALID[slug]]:
                with self.assertRaisesRegex(ValueError, "invalid_argument"):
                    pinned.validate_input(value)
            key = "count" if slug == "echo_report" else "warnings"
            reply = dict(schema_version=1, request_id=call.request_id, status="ok", data=result)
            self.assertEqual(_reply(call, json.dumps(reply).encode()), result)
            invalid = [{}, result | {"extra": 1}]
            invalid.extend(result | {key: value} for value in (True, "1", 1.0, -1))
            replies = [reply | {"request_id": "other"}]
            replies.extend(reply | {"data": value} for value in invalid)
            for bad in replies:
                with self.assertRaisesRegex(ValueError, "workflow_invalid_response"):
                    _reply(call, json.dumps(bad).encode())

    @unittest.skipUnless(shutil.which("node"), "Node.js required for local expression checks")
    def test_respond_expressions(self):
        # Only the two shipped expressions, with JSON data on stdin. Real n8n is checked separately.
        for slug, samples in SAMPLES.items():
            contract, graph = load(slug)
            pinned = bind(contract, graph)
            expr = graph["nodes"][1]["parameters"]["responseBody"]
            self.assertTrue(expr.startswith("={{") and expr.endswith("}}"))
            script = ("const bodies = JSON.parse(require('fs').readFileSync(0, 'utf8'));"
                      "const respond = ($json) => (" + expr[3:-2] + ");"
                      "console.log(JSON.stringify(bodies.map(body => respond({body}))));")
            bodies = []
            calls = []
            for payload, _ in samples:
                validated = pinned.validate_input(payload)
                call = Invocation(pinned, f"request-{len(calls)}", "test-device", json.dumps(validated).encode())
                calls.append(call)
                bodies.append(json.loads(call.body()))
            first = bodies[0]
            invalid = [{}, None, [], *INVALID[slug], first["input"] | {"extra": 1}]
            bodies.extend(first | {"input": value} for value in invalid)
            bodies.extend(first | delta for delta in ({"extra": 1}, {"revision": True},
                                                       {"schema_version": "1"}, {"workflow_id": "other"}))
            output = subprocess.run(["node", "-e", script], input=json.dumps(bodies).encode(),
                                    stdout=subprocess.PIPE, check=True, timeout=10)
            expected = [data for _, data in samples]
            expected.extend([DomainError(code="invalid_domain_input")] * (len(bodies) - len(samples)))
            calls.extend([calls[0]] * (len(bodies) - len(samples)))
            for call, reply, result in zip(calls, json.loads(output.stdout), expected, strict=True):
                self.assertEqual(_reply(call, json.dumps(reply).encode()), result)

    @unittest.skipUnless(shutil.which("docker"), "Docker Compose required for config validation")
    def test_compose_config(self):
        cmd = [shutil.which("docker"), "compose", "-f", str(ROOT / "compose.yaml"), "config", "--format", "json"]
        result = subprocess.run(cmd, env={"N8N_KEY_FILE": "/synthetic/key"},
                                stdout=subprocess.PIPE, check=True, timeout=15)
        config = json.loads(result.stdout)
        self.assertEqual(set(config["services"]), {"n8n"})
        service = config["services"]["n8n"]
        self.assertEqual(service["image"], "docker.n8n.io/n8nio/n8n:3.5.6@sha256:"
                         "e0ecd0ca1c41f61a26187391d562ca73b9e6e92dc3a383b546457c6ba5f7972b")
        self.assertEqual(service["platform"], "linux/amd64")
        self.assertEqual(service["restart"], "unless-stopped")
        port, = service["ports"]
        self.assertEqual((port["host_ip"], port["published"], port["target"]), ("127.0.0.1", "5678", 5678))
        volume, = service["volumes"]
        self.assertEqual((volume["type"], volume["target"]), ("volume", "/home/node/.n8n"))
        env = service["environment"]
        self.assertNotIn("N8N_ENCRYPTION_KEY", env)
        self.assertIn("mcp-registry", env.get("N8N_DISABLED_MODULES", "").split(","))
        self.assertEqual(env["N8N_ENCRYPTION_KEY_FILE"], "/run/secrets/encryption_key")
        self.assertEqual(env["EXECUTIONS_DATA_SAVE_ON_ERROR"], "none")
        self.assertEqual(env["EXECUTIONS_DATA_SAVE_ON_SUCCESS"], "none")
        self.assertIn("/healthz/readiness", str(service["healthcheck"]["test"]))
