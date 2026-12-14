"""PR #233 observations only. No identifiers, credentials or digests in the log."""

import hmac
import logging
import re
import secrets

# Only compare documented client hints and the two transport markers.
_FIELDS = ("subject", "session", "organization", "userAgent")
_TOOLS = {"marvin_get_status", "marvin_get_capabilities", "system_prepare_command", "system_get_command_result"}


def command_observer():
    """One numbering space per Gateway. Called on its event loop, never consulted by policy."""
    key = secrets.token_bytes(32)
    run = secrets.token_hex(4)
    seen = {}

    def number(field, value):
        if not isinstance(value, str) or not value:
            return 0
        group = seen.setdefault(field, {})
        digest = hmac.digest(key, value.encode("utf-8", "surrogatepass"), "sha256")
        if digest not in group and len(group) >= 64:
            return -1
        return group.setdefault(digest, len(group) + 1)

    def observe(name, request_id, context, tunnel, tag):
        if name not in _TOOLS or not re.fullmatch("[0-9a-f]{32}", request_id):
            return
        headers = context.request.headers
        meta = context.meta
        route = number("route", tag) if tunnel.current_transport(tag) else 0
        version = getattr(getattr(tunnel, "client", None), "version", "")
        if not isinstance(version, str) or not re.fullmatch(r"v?\d+\.\d+\.\d+", version):
            version = "unknown"
        labels = [number(field, getattr(meta, "openai/" + field, None)) for field in _FIELDS]
        device = any(hasattr(meta, "openai/" + field) for field in ("device", "deviceId", "device_id"))
        logging.getLogger(__name__).info(
            "pr_context run=%s req=%s tool=%s version=%s route=%d subject=%d chat=%d org=%d agent=%d "
            "device=%d mcp=%d auth=%d dpop=%d sig=%d tls=%d",
            run, request_id[:12], name, version, route, *labels, device,
            number("mcp", headers.get("mcp-session-id")), "authorization" in headers, "dpop" in headers,
            "signature" in headers or "signature-input" in headers,
            "tls" in context.request.scope.get("extensions", {}),
        )

    return observe
