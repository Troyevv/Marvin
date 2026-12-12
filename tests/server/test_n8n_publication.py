"""Synthetic n8n API observations. No server, execution, credential or tunnel."""

from copy import deepcopy
import json
import unittest

from marvin.server.n8n.manifest import Manifest, PublishedManifest
from marvin.server.n8n.publication import candidates, check_publication


ALLOWED = frozenset({"wf1"})
HEADERS = {"echo": "header-1"}


def publication():
    hook = dict(name="Start", type="n8n-nodes-base.webhook", typeVersion=2.3,
                parameters=dict(path="marvin/echo/v1", httpMethod="POST", authentication="headerAuth",
                                responseMode="responseNode"),
                credentials={"httpHeaderAuth": {"id": "header-1", "name": "private-alias"}})
    respond = dict(name="Return", type="n8n-nodes-base.respondToWebhook", typeVersion=1.5,
                   parameters={"responseBody": "synthetic-content"})
    graph = dict(workflowId="wf1", versionId="v1", nodes=[hook, respond],
                 connections={"Start": {"main": [[dict(node="Return", type="main", index=0)]]}})
    return dict(id="wf1", active=True, name="Эхо", versionId="draft", activeVersionId="v1",
                activeVersion=graph, settings={"timezone": "Etc/UTC"})


def wire(data):
    return json.dumps(data, ensure_ascii=False).encode()


def check(contract, data, aliases=HEADERS):
    return check_publication(contract, wire(data), header_ids=aliases, allowed_ids=ALLOWED)


class PublicationTests(unittest.TestCase):
    def setUp(self):
        empty = dict(type="object", additionalProperties=False, properties={})
        self.manifest = Manifest(schema_version=1, id="echo", revision=1, title="Echo", description="Read.",
                                 effect="read", n8n_workflow_id="wf1", n8n_published_version_id="v1",
                                 webhook_path="marvin/echo/v1", credential_ref="echo",
                                 input_schema=empty, output_schema=empty)
        self.data = publication()
        self.pinned = check(self.manifest, self.data)

    def test_candidates_do_not_expose_graph_or_grant_access(self):
        page = wire(dict(data=[self.data, self.data | {"id": "unrelated"}, self.data | {"active": False},
                               self.data | {"isArchived": True}, self.data | {"activeVersionId": None}]))
        [item] = candidates(page, allowed_ids=ALLOWED)
        self.assertEqual(item.model_dump(), dict(n8n_workflow_id="wf1", title="Эхо",
                                                n8n_published_version_id="v1", compatibility="requires_verification"))
        self.assertEqual(candidates(page, allowed_ids=frozenset()), ())
        with self.assertRaisesRegex(ValueError, "^permission_denied$"):
            check_publication(self.pinned, wire(self.data), header_ids=HEADERS, allowed_ids=frozenset())

    def test_draft_and_observation_metadata_do_not_change_fingerprint(self):
        saved = self.pinned.normalized()
        for private in ("private-alias", "header-1", "synthetic-content", "Etc/UTC"):
            self.assertNotIn(private, json.dumps(saved))
        restored = PublishedManifest.model_validate(saved)
        data = self.data | dict(versionId="draft-2", nodes=[], connections={}, updatedAt="later")
        data["activeVersion"]["createdAt"] = "earlier"
        self.assertEqual(check(restored, data), restored)
        reordered = json.loads(json.dumps(data, sort_keys=True))
        self.assertEqual(check(self.manifest, reordered).publication_fingerprint, restored.publication_fingerprint)

    def test_published_graph_version_and_both_settings_are_bound(self):
        for field in ("settings", "version", "node", "credential", "connections", "scoped"):
            data = publication()
            graph = data["activeVersion"]
            if field == "settings":
                data["settings"]["timezone"] = "Asia/Tokyo"
            elif field == "version":
                data["activeVersionId"] = graph["versionId"] = "v2"
            elif field == "node":
                graph["nodes"][1]["parameters"]["responseBody"] = "other"
            elif field == "credential":
                graph["nodes"][1]["credentials"] = {"other": {"id": "new"}}
            elif field == "connections":
                graph["connections"]["Start"]["main"][0][0]["index"] = 1
            else:
                graph["settings"] = {"timezone": "Asia/Tokyo"}
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "^workflow_publication_changed$"):
                check(self.pinned, data)

    def test_unpublished_changed_and_ambiguous_targets(self):
        for patch in ({"active": False}, {"activeVersionId": None}, {"isArchived": True},
                      {"id": "other", "activeVersion": self.data["activeVersion"] | {"workflowId": "other"}}):
            with self.assertRaisesRegex(ValueError, "^workflow_publication_changed$"):
                check(self.pinned, self.data | patch)
        for patch in (dict(httpMethod="GET"), dict(path="marvin/echo/v2"), dict(authentication="none"),
                      dict(multipleMethods=True), dict(responseMode="onReceived")):
            data = publication()
            data["activeVersion"]["nodes"][0]["parameters"].update(patch)
            with self.subTest(patch=patch), self.assertRaisesRegex(ValueError, "^workflow_publication_changed$"):
                check(self.manifest, data)
        for case in ("duplicate", "disabled", "unreachable", "cycle"):
            data = publication()
            graph = data["activeVersion"]
            if case == "duplicate":
                graph["nodes"].append(deepcopy(graph["nodes"][0]) | {"name": "Other"})
            elif case == "disabled":
                graph["nodes"][0]["disabled"] = True
            elif case == "unreachable":
                graph["connections"] = {}
            else:
                graph["connections"]["Start"]["main"][0][0]["node"] = "Start"
            with self.subTest(case=case), self.assertRaisesRegex(ValueError, "^workflow_publication_changed$"):
                check(self.manifest, data)

    def test_incomplete_node_metadata_cannot_establish_an_initial_pin(self):
        for patch in ({"typeVersion": None}, {"typeVersion": True}, {"typeVersion": 0},
                      {"credentials": {"other": {"name": "missing-id"}}}):
            data = publication()
            data["activeVersion"]["nodes"][1].update(patch)
            with self.subTest(patch=patch), self.assertRaisesRegex(ValueError, "^workflow_publication_unverified$"):
                check(self.manifest, data)

    def assert_unverified(self, data):
        for manifest in (self.manifest, self.pinned):
            with self.subTest(manifest=type(manifest).__name__):
                with self.assertRaisesRegex(ValueError, "^workflow_publication_unverified$"):
                    check(manifest, data)

    def test_invalid_nodes_credentials_and_edges_are_controlled(self):
        # Replace one field at a time in an otherwise valid response.
        node = ("nodes", 0)
        cred = (*node, "credentials", "httpHeaderAuth")
        outputs = ("connections", "Start")
        edge = (*outputs, "main", 0, 0)
        for path in (node, (*node, "parameters"), (*node, "credentials"), cred, outputs, edge):
            for bad in (None, [], "private", 1):
                data = publication()
                parent = data["activeVersion"]
                for key in path[:-1]:
                    parent = parent[key]
                parent[path[-1]] = bad
                with self.subTest(path=path, bad=bad):
                    self.assert_unverified(data)

        for path, keys in ((node, ("name", "type", "parameters", "typeVersion", "credentials")),
                           (cred, ("id",)), (edge, ("node", "type", "index"))):
            for key in keys:
                data = publication()
                obj = data["activeVersion"]
                for part in path:
                    obj = obj[part]
                del obj[key]
                with self.subTest(path=path, missing=key):
                    self.assert_unverified(data)

    def test_other_channels_do_not_establish_main_reachability(self):
        outputs = self.data["activeVersion"]["connections"]["Start"]
        outputs["ai_tool"] = [[dict(node="Return", type="ai_tool", index=0)]]
        check(self.manifest, self.data)
        del outputs["main"]
        with self.assertRaisesRegex(ValueError, "^workflow_publication_changed$"):
            check(self.manifest, self.data)

    def test_invalid_connections_outside_the_main_route(self):
        for source, channel, branches in (
            ("Missing", "main", []), ("Other", "main", None), ("Other", "main", "private"),
            ("Other", "main", [None]), ("Other", "main", [[[]]]), ("Other", "main", [[{}]]),
            ("Other", "main", [[dict(node="Missing", type="main", index=0)]]),
            ("Other", "main", [[dict(node=[], type="main", index=0)]]),
            ("Other", "main", [[dict(node="Return", type="main", index=True)]]),
            ("Start", "ai_tool", [[None]]), ("Start", "ai_tool", [[dict(node="Return", type=1, index=0)]]),
        ):
            data = publication()
            graph = data["activeVersion"]
            graph["nodes"].append(dict(name="Other", type="example", typeVersion=1, parameters={}))
            graph["connections"].setdefault(source, {})[channel] = branches
            with self.subTest(source=source, channel=channel, branches=branches):
                self.assert_unverified(data)

    def test_incomplete_names_and_credential_references_outside_route(self):
        for patch in ({"name": " "}, {"type": " "}, {"credentials": {"": {"id": "other"}}},
                      {"credentials": {"alias": {"id": "other", "name": []}}}):
            data = publication()
            data["activeVersion"]["nodes"].append(
                dict(name="Other", type="example", typeVersion=1, parameters={}) | patch)
            with self.subTest(patch=patch):
                self.assert_unverified(data)

    def test_unknown_or_rebound_header_alias(self):
        with self.assertRaisesRegex(ValueError, "^workflow_publication_unverified$"):
            check(self.manifest, self.data, {})
        with self.assertRaisesRegex(ValueError, "^workflow_publication_changed$"):
            check(self.manifest, self.data, {"echo": "header-2"})

    def test_partial_and_ambiguous_responses_are_unverified(self):
        for key in ("activeVersion", "activeVersionId", "id", "settings", "active"):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "^workflow_publication_unverified$"):
                check(self.pinned, {k: v for k, v in self.data.items() if k != key})
        for patch in (dict(versionId="inconsistent"), dict(workflowId="other"), dict(nodes=None),
                      dict(settings=None), dict(connections=[]), dict(nodes=["private"])):
            with self.subTest(patch=patch), self.assertRaisesRegex(ValueError, "^workflow_publication_unverified$"):
                check(self.pinned, self.data | {"activeVersion": self.data["activeVersion"] | patch})
        for bad in (b"not-json", b"[]", b'{"id":"other",' + wire(self.data)[1:],
                    wire(self.data).replace(b'"Etc/UTC"', b'NaN'),
                    wire(self.data).replace(b'"Etc/UTC"', b'1e999')):
            with self.assertRaisesRegex(ValueError, "^workflow_publication_unverified$"):
                check_publication(self.pinned, bad, header_ids=HEADERS, allowed_ids=ALLOWED)
