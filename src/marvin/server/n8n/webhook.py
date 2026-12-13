"""One synchronous loopback exchange per request. No URL, proxy, redirects or retry policy."""

from collections.abc import Mapping
from dataclasses import dataclass, field
import http.client as http
import json
import re
import socket
from time import monotonic
from typing import Literal

from pydantic import Field

from marvin.core.config import Model

from .manifest import OUTPUT_BYTES, PublishedManifest
from .publication import CHANGED, UNVERIFIED, _decode, check_publication, deployment

HOST = "127.0.0.1"
PUBLICATION_BYTES = 1024 * 1024
REPLY_BYTES = OUTPUT_BYTES + 1024
INVALID = "workflow_invalid_response"


@dataclass(frozen=True)
class Invocation:
    manifest: PublishedManifest
    request_id: str
    device_id: str
    input_json: bytes = field(repr=False)
    idempotency_key: str | None = None

    def body(self) -> bytes:
        envelope = dict(schema_version=1, request_id=self.request_id, device_id=self.device_id,
                        workflow_id=self.manifest.id, revision=self.manifest.revision,
                        input=json.loads(self.input_json))
        if self.idempotency_key is not None:
            envelope.update(operation_id=self.request_id, idempotency_key=self.idempotency_key)
        return json.dumps(envelope, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


class DomainError(Model):
    code: Literal["invalid_domain_input"]


class _Reply(Model):
    schema_version: int = Field(ge=1, le=1)
    request_id: str


class _Success(_Reply):
    status: Literal["ok"]
    data: dict


class _Failure(_Reply):
    status: Literal["error"]
    error: DomainError


def _reply(call: Invocation, body: bytes) -> dict | DomainError:
    try:
        value = _decode(body)
        reply = (_Success if value.get("status") == "ok" else _Failure).model_validate(value)
        if reply.request_id != call.request_id:
            raise ValueError(INVALID)
    except ValueError:
        raise ValueError(INVALID) from None
    if isinstance(reply, _Failure):
        return reply.error
    return call.manifest.validate_output(reply.data)


def remaining(deadline: float) -> float:
    seconds = deadline - monotonic()
    if seconds <= 0:
        raise TimeoutError
    return seconds


class _BoundedSocket(socket.socket):
    """HTTPResponse uses makefile/recv_into. Bound even trickled headers and chunk framing."""

    def __init__(self, deadline, limit):
        super().__init__(socket.AF_INET, socket.SOCK_STREAM)
        self.deadline = deadline
        self.budget = limit + 32 * 1024

    def recv_into(self, buffer, nbytes=0, flags=0):
        self.settimeout(remaining(self.deadline))
        if self.budget <= 0:
            raise ValueError("size_limit")
        count = super().recv_into(buffer, min(self.budget, nbytes or len(buffer)), flags)
        self.budget -= count
        return count


def _read(response, limit):
    if response.status in (401, 403):
        raise ValueError("workflow_auth_failed")
    if response.status != 200:
        raise ValueError("workflow_endpoint_unavailable")
    transfer = response.getheader("Transfer-Encoding")
    length = response.getheader("Content-Length")
    if (response.headers.defects or response.getheader("Content-Encoding", "identity").lower() != "identity"
            or response.getheader("Content-Type", "").partition(";")[0].strip().lower() != "application/json"
            or (transfer is not None and (transfer.lower() != "chunked" or length is not None))
            or (length is not None and not re.fullmatch(r"[0-9]+", length))):
        raise ValueError(INVALID)
    if response.length is not None and response.length > limit:
        raise ValueError("size_limit")
    body = response.read(limit + 1)
    if len(body) > limit:
        raise ValueError("size_limit")
    if response.length:
        raise ValueError(INVALID)
    return body


def _exchange(port, path, headers, deadline, guard, body=None):
    post = body is not None
    limit = REPLY_BYTES if post else PUBLICATION_BYTES
    with _BoundedSocket(deadline, limit) as sock:
        sock.settimeout(min(2, remaining(deadline)))
        try:
            sock.connect((HOST, port))
        except OSError:
            raise ValueError("n8n_unavailable") from None
        conn = http.HTTPConnection(HOST, port)
        conn.set_debuglevel(0)
        conn.auto_open = False
        conn.sock = sock
        try:
            # Only the bounded, nonblocking handoff shares the authorization lock.
            # A partial send fails closed. Never open a replacement connection.
            sock.setblocking(False)
            with guard(post):
                conn.request("POST" if post else "GET", path, body, headers)
            sock.settimeout(remaining(deadline))
            with conn.getresponse() as response:
                data = _read(response, limit)
            remaining(deadline)
            return data
        except TimeoutError:
            raise ValueError("workflow_timeout") from None
        except (http.HTTPException, OSError, OverflowError):
            raise ValueError(INVALID) from None
        finally:
            conn.close()


class Webhook:
    """Operator configuration only. Credentials are injected by the trusted composition."""

    def __init__(self, *, port: int, allowed_ids: frozenset[str], header_ids: Mapping[str, str],
                 api_key: bytes, execution_keys: Mapping[str, bytes], home_template: bool = False):
        if type(port) is not int or not 1 <= port <= 65535 or type(allowed_ids) is not frozenset:
            raise ValueError("invalid_argument")
        self._port = port
        self._allowed = allowed_ids
        self._home_template = home_template
        self._headers = dict(header_ids)
        self._api_key = api_key
        self._keys = dict(execution_keys)
        if (any(type(key) is not bytes or not re.fullmatch(rb"[!-~]{1,4096}", key)
                for key in (api_key, *self._keys.values())) or api_key in self._keys.values()):
            raise ValueError(UNVERIFIED)

    def verify(self, manifest, deadline, guard):
        # As in Publications, template selection happens at registration. Only
        # the approved ID and the exact fingerprint may pass either fresh GET.
        allowed = frozenset({manifest.n8n_workflow_id}) if self._home_template else self._allowed
        if manifest.n8n_workflow_id not in allowed:
            raise ValueError("permission_denied")
        if manifest.credential_ref not in self._keys:
            raise ValueError(UNVERIFIED)
        end = min(deadline, monotonic() + 3)
        path = f"/api/v1/workflows/{manifest.n8n_workflow_id}?excludePinnedData=true"
        try:
            data = _exchange(self._port, path, {"X-N8N-API-KEY": self._api_key}, end, guard)
            check_publication(manifest, data, allowed_ids=allowed, header_ids=self._headers)
            remaining(end)
        except (TimeoutError, ValueError) as exc:
            if str(exc) in {CHANGED, "permission_denied", "workflow_disabled", "stale_revision", "needs_review"}:
                raise
            raise ValueError(UNVERIFIED) from None

    def _post(self, call: Invocation, deadline, guard):
        manifest = call.manifest
        effect = "change" if call.idempotency_key else "read"
        if manifest.effect != effect or manifest.webhook_path != f"marvin/{manifest.id}/v{manifest.path_revision}":
            raise ValueError("permission_denied")
        headers = {"Content-Type": "application/json", "X-Marvin-Workflow-Key": self._keys[manifest.credential_ref]}
        # Keep the protected checks outside Core.lock. The send guard still checks the current
        # row and grants. Loss of the proof after dispatch leaves the outcome unresolved.
        if manifest.deployment:
            deployment(self._port, self._headers.get(manifest.credential_ref), manifest.deployment)
        data = _exchange(self._port, "/webhook/" + manifest.webhook_path, headers, deadline, guard, call.body())
        if manifest.deployment:
            deployment(self._port, self._headers.get(manifest.credential_ref), manifest.deployment)
        result = _reply(call, data)
        if isinstance(result, dict):
            # Check decoded strings, including keys reflected through JSON escapes.
            normalized = json.dumps(result, ensure_ascii=False)
            if any(json.dumps(key.decode("ascii"))[1:-1] in normalized
                   for key in (self._api_key, self._keys[manifest.credential_ref])):
                raise ValueError(INVALID)
        return result
