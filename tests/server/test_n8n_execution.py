"""Only synthetic publications and ephemeral loopback peers. No installed service."""

from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from marvin.server.n8n.catalogue import CatalogueError, WorkflowCatalogue
from marvin.server.n8n.execution import WorkflowError
from marvin.server.n8n.manifest import Manifest
from marvin.mcp.results import call_id
from marvin.server.n8n.webhook import Invocation, Webhook, _reply
from marvin.server.runtime import open_core
from test_n8n_catalogue import change, target
from test_n8n_publication import ALLOWED, HEADERS, check, publication, wire

CATALOG = "server_workflow_catalog"
READ = "server_workflow_read"
CHANGE = "server_workflow_change"
API = "synthetic-api"
KEY = "synthetic-execution"


class Profile(unittest.TestCase):
    def setUp(self):
        profile = Path(self.enterContext(tempfile.TemporaryDirectory())) / "profile"
        self.core = self.enterContext(open_core(profile))
        self.core.set_policy(CATALOG, "session")
        self.core.set_policy(READ, "session")
        self.completed = {}
        self.catalogue = WorkflowCatalogue(self.core, credential_refs=frozenset({"echo", "alias"}),
                                            webhook=getattr(self, "hook", None), completion_lookup=self.completed.get)
        self.catalogue.initialize()

    def apply(self, action, slug="echo", manifest=None):
        return self.catalogue.apply(change(self.catalogue.snapshot, action, slug, manifest))


class DiscoveryTests(Profile):
    def test_filter_and_cursor_follow_visible_registrations(self):
        for name in ("one", "two", "three"):
            self.apply("create", name, target(name, title="Отчёт " + name))
        self.apply("create", "hidden", target("hidden", effect="change"))
        first = self.catalogue.find("отЧёт", limit=1)
        self.assertEqual([m.id for m in first.items], ["one"])
        self.assertEqual([m.id for m in self.catalogue.find("ОТЧЁТ", cursor=first.cursor).items], ["three", "two"])
        self.assertEqual(self.catalogue.find("тест").items[0].id, "one")
        self.assertEqual(self.catalogue.find("tw").items[0].id, "two")
        for options in (dict(limit=True), dict(limit=0), dict(limit=21), dict(query="x"*81),
                        dict(cursor=1), dict(cursor="x"*64), dict(query="other", cursor=first.cursor)):
            with self.subTest(options=options), self.assertRaisesRegex(ValueError, "invalid_argument"):
                self.catalogue.find(**options)
        self.apply("disable", "hidden")
        self.assertEqual(self.catalogue.find().catalogue_revision, first.catalogue_revision)
        self.apply("disable", "two")
        with self.assertRaisesRegex(ValueError, "invalid_argument"):
            self.catalogue.find("отчёт", cursor=first.cursor)
        self.assertEqual(self.catalogue.find("two").items, ())
        with self.assertRaisesRegex(ValueError, "workflow_not_found"):
            self.catalogue.schema("two")

    def test_schema_discloses_only_authorized_contract(self):
        self.apply("create", manifest=target())
        self.apply("create", "write", target("write", effect="change"))
        schema = self.catalogue.schema("echo")
        self.assertEqual((schema.permission, schema.state, schema.tool_name), (READ, "unavailable", "marvin_server_wf_echo"))
        with self.assertRaisesRegex(WorkflowError, "^workflow_publication_unverified$") as caught:
            self.catalogue.execution.run("echo", 1, {"text": "hello"})
        self.assertFalse(caught.exception.dispatched)
        self.assertFalse(caught.exception.unknown)
        self.assertEqual(schema.input_schema, target().input_schema)
        self.assertEqual(schema.output_schema, target().output_schema)
        self.assertEqual(len(schema.examples), 2)
        for secret in ("alias", "wf-echo-1", "webhook", "credential", "fingerprint"):
            self.assertNotIn(secret, schema.model_dump_json() + self.catalogue.find().model_dump_json())
        self.core.set_policy(READ, "denied")
        self.assertFalse(self.catalogue.find().items)
        self.core.set_policy(CHANGE, "session")
        for slug in ("echo", "write", "unknown"):
            with self.assertRaisesRegex(ValueError, "workflow_not_found"):
                self.catalogue.schema(slug)
        self.core.set_policy("server_operations", "session")
        self.assertEqual(self.catalogue.schema("write").state, "unavailable")
        self.assertEqual(self.catalogue.schema("write").examples, ())
        self.core.set_policy(CATALOG, "denied")
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.catalogue.find()
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.catalogue.schema("write")


class Peer(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def answer(self, status, data=b"", *, content_type="application/json", redirect=False, chunked=False):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        if redirect:
            self.send_header("Location", "/other")
        if chunked:
            self.send_header("Transfer-Encoding", "chunked")
            data = b"%x\r\n" % len(data) + data + b"\r\n0\r\n\r\n"
        else:
            self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/healthz/readiness" and hasattr(self.server, "readiness"):
            self.server.probes.append(self.headers)
            self.answer(*self.server.readiness)
            return
        self.server.gets.append((self.path, self.headers))
        try:
            self.server.verify(self)
        except ConnectionError:
            pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.posts.append((self.path, self.headers, body))
        try:
            self.server.execute(self, body)
        except ConnectionError:
            pass


def success(body, **patches):
    return dict(schema_version=1, request_id=body["request_id"], status="ok", data=body["input"]) | patches


def config(default_port, **overrides):
    return Webhook(**(dict(port=default_port, allowed_ids=ALLOWED, header_ids=HEADERS, api_key=API.encode(),
                           execution_keys={"echo": KEY.encode()}) | overrides))


def contract(**options):
    schema = dict(type="object", additionalProperties=False, required=["text"], properties={"text": dict(type="string")})
    return check(Manifest(**(dict(schema_version=1, id="echo", revision=1, title="Echo", description="Read.",
                                  effect="read", n8n_workflow_id="wf1", n8n_published_version_id="v1",
                                  webhook_path="marvin/echo/v1", credential_ref="echo",
                                  input_schema=schema, output_schema=schema) | options)), publication())


class Loopback(Profile):
    def setUp(self):
        self.peer = server = ThreadingHTTPServer(("127.0.0.1", 0), Peer)
        self.addCleanup(server.server_close)
        server.posts, server.gets = [], []
        server.verify = lambda peer: peer.answer(200, wire(publication()))
        server.execute = lambda peer, body: peer.answer(200, wire(success(body)))
        thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 3)
        self.addCleanup(server.shutdown)
        self.port = server.server_port
        self.hook = config(self.port)
        super().setUp()
        self.calls = self.catalogue.execution

    def run_echo(self, text="hello"):
        return self.calls.run("echo", 1, {"text": text})

    def error(self, code, dispatched=False, unknown=False):
        count = len(self.peer.posts)
        with self.assertRaisesRegex(WorkflowError, "^" + code + "$") as caught:
            self.run_echo()
        failure = caught.exception
        self.assertEqual(failure.dispatched, dispatched)
        self.assertEqual(failure.unknown, unknown)
        self.assertEqual(len(self.peer.posts), count + int(dispatched))
        return failure


class ExecutionTests(Loopback):
    def test_one_post_per_call_with_current_publication_separate_secrets_and_correlation(self):
        self.apply("create", manifest=contract())
        with patch.dict("os.environ", {"HTTP_PROXY": "http://127.0.0.1:1", "NO_PROXY": ""}):
            first = self.run_echo("метка")
            self.peer.execute = lambda peer, body: peer.answer(200, wire(success(body)), chunked=True)
            second = self.run_echo()
        self.assertNotEqual(first.request_id, second.request_id)
        self.assertEqual(first.data, {"text": "метка"})
        self.assertEqual(second.data, {"text": "hello"})
        self.assertEqual(len(self.peer.gets), 4)
        for path, headers in self.peer.gets:
            self.assertEqual(path, "/api/v1/workflows/wf1?excludePinnedData=true")
            self.assertEqual(headers["X-N8N-API-KEY"], API)
            self.assertNotIn(KEY, str(headers))
        self.assertEqual(len(self.peer.posts), 2)
        for (path, headers, body), result in zip(self.peer.posts, (first, second), strict=True):
            self.assertEqual(path, "/webhook/marvin/echo/v1")
            self.assertEqual(headers["X-Marvin-Workflow-Key"], KEY)
            self.assertNotIn(API, str(headers))
            self.assertEqual(body, dict(schema_version=1, request_id=result.request_id,
                                        device_id=self.core.device_id, workflow_id="echo",
                                        revision=1, input=result.data))
        events = str(self.core.registry.core.run(lambda db: list(map(tuple, db.execute(
            "SELECT event,object_id FROM audit WHERE event LIKE 'workflow.%'").fetchall()))))
        self.assertIn(first.request_id, events)
        for private in (KEY, API, "метка", "hello", "private-alias", "synthetic-content"):
            self.assertNotIn(private, events + str(first.model_dump(exclude={"data"})))

    def test_preconditions_and_closed_change_effect(self):
        self.error("workflow_not_found")
        self.apply("create", manifest=contract(effect="change"))
        self.core.set_policy(CHANGE, "session")
        self.core.set_policy("server_operations", "session")
        self.error("permission_denied")
        self.apply("remove")
        self.apply("create", manifest=target(revision=2))
        self.error("stale_revision")
        self.apply("disable")
        self.error("workflow_disabled")
        self.core.set_policy(READ, "denied")
        self.error("permission_denied")
        self.assertFalse(self.peer.gets)

    def test_bad_arguments_never_contact_peer(self):
        self.apply("create", manifest=contract())
        for data in (None, [], {}, {"text": True}, {"text": "ok", "url": "http://untrusted"}):
            with self.subTest(data=data), self.assertRaisesRegex(WorkflowError, "^invalid_argument$"):
                self.calls.run("echo", 1, data)
        for rev in (True, 1.0, "1", 0):
            with self.subTest(rev=rev), self.assertRaisesRegex(WorkflowError, "^invalid_argument$"):
                self.calls.run("echo", rev, {"text": "ok"})
        with self.assertRaisesRegex(WorkflowError, "^size_limit$"):
            self.run_echo("я" * 8192)
        self.assertFalse(self.peer.gets)
        self.assertFalse(self.peer.posts)

    def test_bad_input_reports_declared_field_names_without_values(self):
        self.apply("create", manifest=contract())
        with self.assertRaisesRegex(WorkflowError, "invalid_argument") as caught:
            self.calls.run("echo", 1, {"text": {"value": KEY}, API: "private"})
        self.assertEqual(caught.exception.fields, ("text",))
        for secret in (KEY, API, "private"):
            self.assertNotIn(secret, str(vars(caught.exception)))
        self.assertFalse(self.peer.gets)

    def test_correlation_uses_gateway_context_when_present(self):
        self.apply("create", manifest=contract())
        token = call_id.set("f"*32)
        try:
            self.assertEqual(self.run_echo().request_id, "f"*32)
            self.assertEqual(self.peer.posts[0][2]["request_id"], "f"*32)
        finally:
            call_id.reset(token)

    def test_no_execution_for_unconfigured_or_disallowed_target(self):
        self.apply("create", manifest=target())
        self.error("permission_denied")
        self.assertFalse(self.peer.gets)

    def test_key_and_origin_constraints(self):
        for options in (dict(api_key=KEY.encode()), dict(api_key=b""), dict(api_key=b"key\r\nbad"),
                        dict(execution_keys={"echo": b"\n"}), dict(port=True), dict(port="http://elsewhere"),
                        dict(port=65536)):
            with self.subTest(options=options), self.assertRaises(ValueError):
                config(self.port, **options)
        self.assertFalse(self.peer.gets)

    def test_unverifiable_publication_is_not_cached(self):
        self.apply("create", manifest=contract())
        for status in (401, 403, 404, 500, 307):
            self.peer.verify = lambda peer: peer.answer(status, redirect=True)
            self.error("workflow_publication_unverified")
        for data in (b'{}', b'null', b'{"data":0}', b" " * (1024 * 1024) + wire(publication())):
            self.peer.verify = lambda peer: peer.answer(200, data)
            self.error("workflow_publication_unverified")
        self.assertEqual(len(self.peer.gets), 9)
        self.peer.verify = lambda peer: peer.answer(200, wire(publication()))
        self.run_echo()

    def test_only_explicit_domain_error_is_returned(self):
        self.apply("create", manifest=contract())
        def reject(peer, body):
            peer.answer(200, wire(dict(schema_version=1, request_id=body["request_id"], status="error",
                                       error={"code": "invalid_domain_input"})))
        self.peer.execute = reject
        self.assertEqual(self.error("workflow_failed", True).domain_code, "invalid_domain_input")

    def test_webhook_connection_refused_is_never_sent(self):
        self.apply("create", manifest=contract())
        def stop(peer):
            self.peer.shutdown()
            self.peer.server_close()
            peer.answer(200, wire(publication()))
        self.peer.verify = stop
        self.error("n8n_unavailable")

    def test_no_proxy_redirect_or_retry_on_missing_endpoint(self):
        self.apply("create", manifest=contract())
        self.peer.execute = lambda peer, body: peer.answer(404, b"old production route")
        self.error("workflow_endpoint_unavailable", True, True)
        self.assertEqual(len(self.peer.posts), 1)

    def test_no_redirect_to_another_endpoint(self):
        self.apply("create", manifest=contract())
        self.peer.execute = lambda peer, body: peer.answer(307, redirect=True)
        self.error("workflow_endpoint_unavailable", True, True)
        self.assertEqual(len(self.peer.gets), 1)

    def test_rejected_authentication_is_safe(self):
        current = contract()
        self.apply("create", manifest=current)
        for status in (401, 403):
            with self.subTest(status=status):
                self.peer.execute = lambda peer, body: peer.answer(status, (KEY + API).encode())
                failure = self.error("workflow_auth_failed", dispatched=True, unknown=True)
                self.assertNotIn(KEY, repr(failure))
                self.assertNotIn(API, repr(vars(failure)))
                self.error("needs_review")
                key = failure.request_id
                self.completed[key] = dict(request_id=key, execution_id=str(status), device_id=self.core.device_id,
                                           workflow_id=current.id, revision=current.revision, outcome="failed",
                                           n8n_workflow_id=current.n8n_workflow_id,
                                           publication_fingerprint=current.publication_fingerprint)
                self.calls.reconcile("echo", key)
                self.assertEqual(self.catalogue.schema("echo").state, "enabled")
        self.assertEqual(len(self.peer.posts), 2)

    def test_403_after_execution_blocks_retry_and_update_until_reconciled(self):
        current = contract()
        self.apply("create", manifest=current)
        self.assertEqual(self.catalogue.schema("echo").state, "enabled")
        executed = []

        def run_then_reject(peer, body):
            executed.append(body["request_id"])
            peer.answer(403, wire(success(body)))

        self.peer.execute = run_then_reject
        failure = self.error("workflow_auth_failed", dispatched=True, unknown=True)
        key = failure.request_id
        self.assertEqual(executed, [key])
        self.assertEqual(self.catalogue.schema("echo").state, "unavailable")
        self.error("needs_review")
        self.apply("disable")
        self.assertEqual(self.calls.drain("echo", 1).unknown, (key,))
        with self.assertRaisesRegex(ValueError, "^needs_review$"):
            self.calls.reconcile("echo", key)
        replacement = target(revision=2)
        with self.assertRaisesRegex(CatalogueError, "^needs_review$"):
            self.apply("update", manifest=replacement)
        self.completed[key] = dict(request_id=key, execution_id="4031", device_id=self.core.device_id,
                                   workflow_id=current.id, revision=current.revision,
                                   n8n_workflow_id=current.n8n_workflow_id,
                                   publication_fingerprint=current.publication_fingerprint, outcome="succeeded")
        self.calls.reconcile("echo", key)
        self.assertEqual(self.calls.drain("echo", 1).state, "drained")
        self.apply("update", manifest=replacement)
        self.assertEqual(len(self.peer.posts), 1)
        self.assertEqual(executed, [key])

    def test_http_200_html_cannot_supply_a_result(self):
        self.apply("create", manifest=contract())
        self.peer.execute = lambda peer, body: peer.answer(200, wire(success(body)), content_type="text/html")
        self.error("workflow_invalid_response", True, True)

    def test_malformed_envelopes_cannot_become_success_or_domain_error(self):
        call = Invocation(contract(), "id", "device", b'{}')
        good = success(dict(request_id="id", input={"text": "ok"}))
        bad = [wire(good | patch) for patch in (
            dict(schema_version=True), dict(schema_version=1.0), dict(extra="echo"),
            dict(status="error"), dict(error={}), dict(data={"text": False}), dict(request_id=None),
        )]
        bad.extend([b"[]", b'{"message":"Workflow was started"}', b'{"request_id":"id",' + wire(good)[1:],
                    b'{"status":NaN}', b'{"status":1e400}', b'\xff',
                    wire(dict(schema_version=1, request_id="id", status="error", error={"code": KEY}))])
        for i, raw in enumerate(bad):
            with self.subTest(index=i), self.assertRaisesRegex(ValueError, "^workflow_invalid_response$"):
                _reply(call, raw)

    def test_mismatched_request_id(self):
        self.apply("create", manifest=contract())
        self.peer.execute = lambda peer, body: peer.answer(200, wire(success(body, request_id="unrelated")))
        self.error("workflow_invalid_response", True, True)

    def test_invalid_result_schema(self):
        self.apply("create", manifest=contract())
        self.peer.execute = lambda peer, body: peer.answer(200, wire(success(body, data={"text": 1})))
        self.error("workflow_invalid_response", True, True)

    def test_oversized_webhook_json(self):
        self.apply("create", manifest=contract())
        self.peer.execute = lambda peer, body: peer.answer(200, wire(success(body, data={"text": "я"*16384})))
        self.error("size_limit", True, True)

    def test_chunked_response_cannot_exceed_limit(self):
        self.apply("create", manifest=contract())
        self.peer.execute = lambda peer, body: peer.answer(200, b" " * 34000, chunked=True)
        self.error("size_limit", True, True)

    def test_truncated_response_even_if_valid_prefix(self):
        self.apply("create", manifest=contract())

        def truncate(peer, body):
            data = wire(success(body))
            peer.send_response(200)
            peer.send_header("Content-Type", "application/json")
            peer.send_header("Content-Length", str(len(data) + 1))
            peer.end_headers()
            peer.wfile.write(data)

        self.peer.execute = truncate
        self.error("workflow_invalid_response", True, True)

    def test_no_post_after_get_deadline(self):
        self.apply("create", manifest=contract(timeout_ms=1000))
        release = threading.Event()
        self.peer.verify = lambda peer: release.wait(4)
        try:
            self.error("workflow_publication_unverified")
        finally:
            release.set()

    def test_absolute_deadline_even_with_a_trickling_body(self):
        self.apply("create", manifest=contract(timeout_ms=1000))

        def slow(peer, body):
            peer.send_response(200)
            peer.send_header("Content-Type", "application/json")
            peer.end_headers()
            for _ in range(30):
                peer.wfile.write(b" ")
                time.sleep(0.15)

        self.peer.execute = slow
        start = time.monotonic()
        self.error("workflow_timeout", True, True)
        self.assertLess(time.monotonic() - start, 2.5)

    def test_lost_response_never_reposts(self):
        self.apply("create", manifest=contract())
        self.peer.execute = lambda peer, body: None
        failure = self.error("workflow_invalid_response", True, True)
        self.assertEqual(self.peer.posts[0][2]["request_id"], failure.request_id)


class RaceTests(Loopback):
    def hold(self, during_get=False):
        entered, release = threading.Event(), threading.Event()

        def pause(peer, body=None):
            entered.set()
            if release.wait(8):
                peer.answer(200, wire(publication() if body is None else success(body)))

        if during_get:
            self.peer.verify = pause
        else:
            self.peer.execute = pause
        workers = self.enterContext(ThreadPoolExecutor(2))
        self.addCleanup(release.set)
        call = workers.submit(self.run_echo)
        self.assertTrue(entered.wait(5))
        return call, release, workers

    def test_disable_during_publication_check_prevents_post(self):
        self.apply("create", manifest=contract())
        call, release, _ = self.hold(during_get=True)
        self.apply("disable")
        release.set()
        with self.assertRaisesRegex(WorkflowError, "workflow_disabled") as caught:
            call.result(5)
        self.assertFalse(caught.exception.dispatched)
        self.assertFalse(self.peer.posts)
        self.assertEqual(self.calls.drain("echo", 1).state, "drained")

    def test_revoke_and_regrant_before_post_invalidates_ticket(self):
        self.apply("create", manifest=contract())
        call, release, _ = self.hold(during_get=True)
        self.core.set_policy(READ, "denied")
        self.error("permission_denied")
        self.core.set_policy(READ, "session")
        release.set()
        with self.assertRaisesRegex(WorkflowError, "permission_denied"):
            call.result(5)
        self.assertFalse(self.peer.posts)

    def test_disable_and_drain_does_not_publish_inflight_result(self):
        current = contract()
        self.apply("create", manifest=current)
        call, release, workers = self.hold()
        with self.assertRaisesRegex(ValueError, "conflict"):
            self.calls.drain("echo", 1)
        self.apply("disable")
        self.error("workflow_disabled")
        draining = self.calls.drain("echo", 1, timeout=0.01)
        self.assertEqual(draining.state, "draining")
        self.assertEqual(draining.active, (self.peer.posts[0][2]["request_id"],))
        for action, manifest in (("update", target(revision=2)), ("remove", None), ("enable", current)):
            with self.subTest(action=action), self.assertRaisesRegex(CatalogueError, "busy"):
                self.apply(action, manifest=manifest)
        waiting = workers.submit(self.calls.drain, "echo", 1, timeout=3)
        release.set()
        with self.assertRaisesRegex(WorkflowError, "workflow_disabled") as caught:
            call.result(5)
        self.assertTrue(caught.exception.dispatched)
        self.assertFalse(caught.exception.unknown)
        self.assertEqual(waiting.result(5).state, "drained")
        self.assertEqual(len(self.peer.posts), 1)
        self.apply("update", manifest=target(revision=2))

    def test_revoke_after_dispatch_discards_result(self):
        self.apply("create", manifest=contract())
        call, release, _ = self.hold()
        self.core.revoke_policy("n8n")
        release.set()
        with self.assertRaisesRegex(WorkflowError, "permission_denied") as caught:
            call.result(5)
        self.assertTrue(caught.exception.dispatched)
        self.error("permission_denied")
        self.assertEqual(len(self.peer.posts), 1)
        self.assertEqual(len(self.peer.gets), 1)

    def test_no_queue_when_four_reads_are_running(self):
        self.apply("create", manifest=contract())
        barrier, release = threading.Barrier(5), threading.Event()

        def hold(peer, body):
            barrier.wait(5)
            release.wait(5)
            peer.answer(200, wire(success(body)))

        self.peer.execute = hold
        with ThreadPoolExecutor(4) as workers:
            calls = [workers.submit(self.run_echo) for _ in range(4)]
            try:
                barrier.wait(5)
                self.error("busy")
                self.assertEqual(len(self.peer.gets), 4)
            finally:
                release.set()
            self.assertEqual(len({c.result(5).request_id for c in calls}), 4)
        self.assertEqual(len(self.peer.posts), 4)

    def test_unknown_outcome_prevents_false_drain_or_revision_change(self):
        current = contract()
        self.apply("create", manifest=current)
        self.peer.execute = lambda peer, body: None
        failure = self.error("workflow_invalid_response", True, True)
        self.error("needs_review")
        self.apply("disable")
        status = self.calls.drain("echo", 1)
        self.assertEqual(status.state, "needs_review")
        self.assertEqual(status.unknown, (failure.request_id,))
        self.assertFalse(status.active)
        for action, manifest in (("update", target(revision=2)), ("remove", None), ("enable", current)):
            with self.subTest(action=action), self.assertRaisesRegex(CatalogueError, "needs_review"):
                self.apply(action, manifest=manifest)
        self.assertEqual(len(self.peer.posts), 1)

    def test_changed_settings_do_not_rearm_after_matching_get(self):
        current = contract()
        self.apply("create", manifest=current)
        changed = publication() | {"settings": {"timezone": "Asia/Tokyo"}}
        self.peer.verify = lambda peer: peer.answer(200, wire(changed))
        self.error("workflow_publication_changed")
        self.peer.verify = lambda peer: peer.answer(200, wire(publication()))
        self.error("workflow_publication_changed")
        self.assertEqual(len(self.peer.gets), 1)
        self.apply("disable")
        with self.assertRaisesRegex(CatalogueError, "workflow_publication_changed"):
            self.apply("enable", manifest=current)
        self.apply("update", manifest=target(revision=2))

    def test_matching_gets_cannot_prove_which_version_ran(self):
        self.apply("create", manifest=contract())
        observed = []
        def old_route(peer, body):
            observed.append("old")
            peer.answer(200, wire(success(body, data={"text": "plausible"})))
        self.peer.execute = old_route
        self.assertEqual(self.run_echo().data, {"text": "plausible"})
        self.assertEqual((len(self.peer.gets), observed), (2, ["old"]))

    def test_drift_after_post_never_returns_data(self):
        self.apply("create", manifest=contract())

        def change_during_request(peer, body):
            changed = publication() | {"active": False}
            self.peer.verify = lambda target: target.answer(200, wire(changed))
            peer.answer(200, wire(success(body)))

        self.peer.execute = change_during_request
        self.error("workflow_publication_changed", True)
        self.error("workflow_publication_changed")
        self.assertEqual(len(self.peer.posts), 1)

    def test_reopen_cannot_infer_drain_or_admission_from_file_digest(self):
        saved = self.apply("create", manifest=contract())
        self.peer.execute = lambda peer, body: None
        self.error("workflow_invalid_response", True, True)
        reopened = WorkflowCatalogue(self.core, credential_refs=frozenset({"echo"}), webhook=self.hook)
        reopened.load(expected_digest=saved.digest)
        with self.assertRaisesRegex(WorkflowError, "^needs_review$"):
            reopened.execution.run("echo", 1, {"text": "again"})
        self.assertEqual(len(self.peer.posts), 1)
        off = self.apply("disable")
        reopened.load(expected_digest=off.digest)
        self.assertEqual(reopened.execution.drain("echo", 1).state, "needs_review")

    def test_stale_catalogue_cannot_dispatch_after_other_writer_disables(self):
        first = self.apply("create", manifest=contract())
        other = WorkflowCatalogue(self.core, credential_refs=frozenset({"echo"}))
        other.load(expected_digest=first.digest)
        call, release, _ = self.hold(during_get=True)
        other.apply(change(first, "disable"))
        release.set()
        with self.assertRaisesRegex(WorkflowError, "^needs_review$"):
            call.result(5)
        self.assertFalse(self.peer.posts)

    def test_schema_valid_reflected_credential_never_reaches_result(self):
        self.apply("create", manifest=contract())
        self.peer.execute = lambda peer, body: peer.answer(200, wire(success(body, data={"text": "prefix-" + KEY})))
        self.error("workflow_invalid_response", True, True)

    def lost(self):
        current = contract()
        self.apply("create", manifest=current)
        self.peer.execute = lambda peer, body: None
        request_id = self.error("workflow_invalid_response", True, True).request_id
        self.apply("disable")
        return dict(request_id=request_id, execution_id="301", device_id=self.core.device_id, workflow_id="echo",
                    n8n_workflow_id="wf1", revision=1, publication_fingerprint=current.publication_fingerprint,
                    outcome="succeeded")

    def test_only_confirmed_execution_for_exact_request_resolves_uncertainty(self):
        record = self.lost()
        key = record["request_id"]
        for invalid in (None, True, {}, record | {"request_id": "other"}, record | {"revision": True},
                        record | {"revision": 2}, record | {"execution_id": ""}, record | {"outcome": "running"},
                        record | {"device_id": "foreign"}, record | {"workflow_id": "other"}):
            self.completed[key] = invalid
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "needs_review"):
                self.calls.reconcile("echo", key)
            self.assertEqual(self.calls.drain("echo", 1).unknown, (key,))
        self.completed[key] = record
        with self.assertRaisesRegex(ValueError, "needs_review"):
            self.calls.reconcile("echo", "other")
        self.calls.reconcile("echo", key)
        with self.assertRaisesRegex(ValueError, "needs_review"):
            self.calls.reconcile("echo", key)
        self.assertEqual(self.calls.drain("echo", 1).state, "drained")
        self.assertFalse(self.catalogue.snapshot.get("echo").enabled)
        self.assertEqual(len(self.peer.posts), 1)
        self.apply("update", manifest=target(revision=2))

    def test_reconciled_result_cannot_clear_drift(self):
        record = self.lost()
        key = record["request_id"]
        self.completed[key] = record | {"publication_fingerprint": "1"*64}
        with self.assertRaisesRegex(ValueError, "workflow_publication_changed"):
            self.calls.reconcile("echo", key)
        self.assertEqual(self.calls.drain("echo", 1).unknown, (key,))
        self.completed[key] = record | {"outcome": "failed"}
        self.calls.reconcile("echo", key)
        with self.assertRaisesRegex(CatalogueError, "workflow_publication_changed"):
            self.apply("enable", manifest=contract())
        self.assertEqual(len(self.peer.posts), 1)

    def test_reconciling_one_of_two_lost_responses_does_not_release_the_other(self):
        current = contract()
        self.apply("create", manifest=current)
        arrived = threading.Barrier(2)
        self.peer.execute = lambda peer, body: arrived.wait(5)
        with ThreadPoolExecutor(2) as workers:
            calls = [workers.submit(self.run_echo) for _ in range(2)]
            for call in calls:
                with self.assertRaisesRegex(WorkflowError, "workflow_invalid_response") as failure:
                    call.result(8)
                self.assertTrue(failure.exception.unknown)
        self.apply("disable")
        first, second = self.calls.drain("echo", 1).unknown
        for i, key in enumerate((first, second)):
            self.completed[key] = dict(request_id=key, execution_id=str(i + 10), device_id=self.core.device_id,
                                       workflow_id="echo", n8n_workflow_id="wf1", revision=1,
                                       publication_fingerprint=current.publication_fingerprint, outcome="succeeded")
        self.calls.reconcile("echo", first)
        self.assertEqual(self.calls.drain("echo", 1).unknown, (second,))
        with self.assertRaisesRegex(CatalogueError, "needs_review"):
            self.apply("enable", manifest=current)
        self.calls.reconcile("echo", second)
        self.assertEqual(self.calls.drain("echo", 1).state, "drained")
        self.assertEqual(len(self.peer.posts), 2)
