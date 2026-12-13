"""Inspect bounded API responses offline. A matching GET never grants permission to POST."""

from collections.abc import Mapping
import json
import math
import re
from typing import Literal

from marvin.core.config import Model
from marvin.core.operations import canonical, sha

from .manifest import Identifier, Manifest, PublishedManifest, Text

CHANGED = "workflow_publication_changed"
UNVERIFIED = "workflow_publication_unverified"
WEBHOOK = "n8n-nodes-base.webhook"
RESPOND = "n8n-nodes-base.respondToWebhook"


class Candidate(Model, frozen=True):
    n8n_workflow_id: Identifier
    title: Text
    n8n_published_version_id: Identifier
    compatibility: Literal["requires_verification"] = "requires_verification"


def _unique(pairs):
    obj = {}
    for name, value in pairs:
        if name in obj:
            raise ValueError(UNVERIFIED)
        obj[name] = value
    return obj


def _finite(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(UNVERIFIED)
    return number


def _decode(body: bytes) -> dict:
    # The transport must bound the bytes before handing them to the decoder.
    try:
        data = json.loads(body.decode("utf-8"), object_pairs_hook=_unique, parse_float=_finite, parse_constant=_finite)
        if isinstance(data, dict):
            return data
    except (ValueError, RecursionError):
        pass
    raise ValueError(UNVERIFIED)


def matches_template(data, header_ids):
    """Only the active graph and a locally pinned Header Auth can opt in a home workflow."""
    try:
        version = data["activeVersion"]
        hook, = (n for n in version["nodes"] if n["type"] == WEBHOOK and not n.get("disabled"))
        path = hook["parameters"]["path"]
        credential = hook["credentials"]["httpHeaderAuth"]["id"]
        if (credential not in header_ids.values() or version["versionId"] != data["activeVersionId"]
                or version.get("workflowId", data["id"]) != data["id"]
                or not re.fullmatch(r"marvin/[a-z][a-z0-9_]{0,39}/v[1-9][0-9]*", path)):
            return False
        _check_route(version["nodes"], version["connections"], path, credential)
        return True
    except (ValueError, TypeError, AttributeError, KeyError):
        return False


def candidates(body: bytes, *, allowed_ids: frozenset[str], template_headers=None) -> tuple[Candidate, ...]:
    """Reduce a single list page. A project filter alone is not an access boundary."""
    page = _decode(body).get("data")
    if not isinstance(page, list):
        raise ValueError(UNVERIFIED)
    result = []
    for item in page:
        if (not isinstance(item, dict) or not isinstance(item.get("id"), str)
                or item.get("active") is not True
                or item.get("isArchived", False) is not False or not item.get("activeVersionId")):
            continue
        if template_headers is not None:
            if not matches_template(item, template_headers):
                continue
        elif item["id"] not in allowed_ids:
            continue
        try:
            result.append(Candidate(n8n_workflow_id=item["id"], title=item.get("name"),
                                    n8n_published_version_id=item["activeVersionId"]))
        except ValueError:
            raise ValueError(UNVERIFIED) from None
    return tuple(result)


def _main_targets(connections, by_name):
    # Validate all channels, including disconnected and disabled portions of the graph.
    targets = {}
    for source, outputs in connections.items():
        if source not in by_name or not isinstance(outputs, dict):
            raise ValueError(UNVERIFIED)
        targets[source] = []
        for channel, branches in outputs.items():
            if not channel.strip() or not isinstance(branches, list):
                raise ValueError(UNVERIFIED)
            for branch in branches:
                if not isinstance(branch, list):
                    raise ValueError(UNVERIFIED)
                for edge in branch:
                    if (not isinstance(edge, dict) or edge.get("type") != channel
                            or type(edge.get("index")) is not int or edge["index"] < 0
                            or not isinstance(edge.get("node"), str) or edge["node"] not in by_name):
                        raise ValueError(UNVERIFIED)
                    if channel == "main":
                        targets[source].append(edge["node"])
    return targets


def _check_route(nodes: list, connections: dict, path: str, credential_id: str):
    by_name = {}
    for node in nodes:
        if not isinstance(node, dict):
            raise ValueError(UNVERIFIED)
        name = node.get("name")
        if (not isinstance(name, str) or not name.strip() or name in by_name
                or not isinstance(node.get("type"), str) or not node["type"].strip()
                or type(node.get("typeVersion")) not in (int, float) or node["typeVersion"] <= 0
                or not isinstance(node.get("parameters"), dict)
                or type(node.get("disabled", False)) is not bool):
            raise ValueError(UNVERIFIED)
        credentials = node.get("credentials", {})
        if not isinstance(credentials, dict):
            raise ValueError(UNVERIFIED)
        for alias, reference in credentials.items():
            if (not alias.strip() or not isinstance(reference, dict)
                    or not isinstance(reference.get("id"), str) or not reference["id"].strip()
                    or ("name" in reference and not isinstance(reference["name"], str))):
                raise ValueError(UNVERIFIED)
        by_name[name] = node
    targets = _main_targets(connections, by_name)
    hooks = [node for node in nodes if node["type"] == WEBHOOK and not node.get("disabled")
             and node["parameters"]["path"] == path]
    if len(hooks) != 1:
        raise ValueError(CHANGED)
    hook = hooks[0]
    params = hook["parameters"]
    if (params["httpMethod"] != "POST"
            or params.get("multipleMethods", False) is not False
            or params["authentication"] != "headerAuth" or params["responseMode"] != "responseNode"
            or hook["credentials"]["httpHeaderAuth"]["id"] != credential_id):
        raise ValueError(CHANGED)

    # Check structural reachability only. Executing the graph is never a readiness probe.
    pending = [hook["name"]]
    seen = set()
    found = False
    while pending:
        name = pending.pop()
        node = by_name[name]
        if name in seen or node.get("disabled"):
            continue
        seen.add(name)
        found |= node["type"] == RESPOND
        pending.extend(targets.get(name, ()))
    if not found:
        raise ValueError(CHANGED)


def deployment(port, credential_id, expected=None):
    """The protected worker only attests the pinned single-process loopback profile."""
    from ..linux import protected

    if port != 5678 or not credential_id:
        raise ValueError(UNVERIFIED)
    try:
        actual = sha(canonical([protected.deployment(), credential_id]))
    except (ValueError, OSError):
        raise ValueError(UNVERIFIED) from None
    if expected is not None and actual != expected:
        raise ValueError(CHANGED)
    return actual


def _fingerprint(data: dict, manifest: Manifest, credential_id: str) -> str:
    if data["active"] is False or data.get("isArchived") is True or data["activeVersionId"] is None:
        raise ValueError(CHANGED)
    version = data["activeVersion"]
    nodes, connections = version["nodes"], version["connections"]
    if (data["active"] is not True or data.get("isArchived", False) is not False
            or not data["activeVersionId"] or version["versionId"] != data["activeVersionId"]
            or version.get("workflowId", data["id"]) != data["id"]
            or not isinstance(nodes, list) or not nodes or not isinstance(connections, dict)
            or not isinstance(data["settings"], dict)
            or ("settings" in version and not isinstance(version["settings"], dict))):
        raise ValueError(UNVERIFIED)
    if data["id"] != manifest.n8n_workflow_id or data["activeVersionId"] != manifest.n8n_published_version_id:
        raise ValueError(CHANGED)
    _check_route(nodes, connections, manifest.webhook_path, credential_id)
    if manifest.deployment:
        # Keep the single active Webhook required at first registration, even on a different path.
        if sum(node["type"] == WEBHOOK and not node.get("disabled") for node in nodes) != 1:
            raise ValueError(CHANGED)
        # A reactivation of an earlier version is not a fresh compatible release.
        events = version["workflowPublishHistory"]
        if not isinstance(events, list) or len(events) != 1:
            raise ValueError(CHANGED)
        event = events[0]
        if (event["event"] != "activated" or event["workflowId"] != data["id"]
                or event["versionId"] != version["versionId"]):
            raise ValueError(CHANGED)
    # Top-level nodes and connections are the draft. Settings can affect the published
    # graph even when versionId is unchanged. Include scoped settings if exposed.
    return sha(canonical([data["id"], version["versionId"], nodes, connections,
                          data["settings"], version.get("settings")]))


def check_publication(
    manifest: Manifest, body: bytes, *, allowed_ids: frozenset[str], header_ids: Mapping[str, str],
) -> PublishedManifest:
    """Bind an initial manifest or compare a fresh observation with its stored fingerprint."""
    if manifest.n8n_workflow_id not in allowed_ids:
        raise ValueError("permission_denied")
    credential_id = header_ids.get(manifest.credential_ref)
    if not isinstance(credential_id, str) or not credential_id.strip():
        raise ValueError(UNVERIFIED)
    try:
        fingerprint = _fingerprint(_decode(body), manifest, credential_id)
    except (KeyError, TypeError, AttributeError, RecursionError):
        raise ValueError(UNVERIFIED) from None
    if isinstance(manifest, PublishedManifest):
        if manifest.publication_fingerprint != fingerprint:
            raise ValueError(CHANGED)
        return manifest
    return PublishedManifest(**manifest.normalized(), publication_fingerprint=fingerprint)
