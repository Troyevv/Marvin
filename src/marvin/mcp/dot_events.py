"""Extend only JSON-response POST /mcp. Forward all normal traffic to FastMCP."""

import json
from http.client import HTTPException
from uuid import uuid4

from mcp.server.transport_security import (
    RequestBodyLimitMiddleware,
    TransportSecurityMiddleware,
)
from starlette.requests import Request
from starlette.responses import JSONResponse

from marvin.core.event_schema import registration_attempt


def install_events(app, gateway, requests):
    async def extension(scope, receive, send):
        if (
            scope["type"] != "http"
            or scope["method"] != "POST"
            or scope["path"] != gateway.settings.streamable_http_path
        ):
            return await app(scope, receive, send)
        request = Request(scope, receive)
        routed = getattr(gateway, "devices", None) is requests
        tunnel = None if routed else getattr(gateway.probe.window, "tunnel", None)
        tag = request.headers.get("x-marvin-transport")

        def check_transport():
            if routed:
                return requests.check_events()
            if not tunnel or not tunnel.current_transport(tag):
                raise ValueError("permission_denied")

        security = TransportSecurityMiddleware(gateway.settings.transport_security)
        denied = await security.validate_request(request, is_post=True)
        if denied:
            return await denied(scope, receive, send)
        raw = await request.body()

        async def replay():
            nonlocal raw
            if raw is None:
                return await receive()
            data, raw = raw, None
            return {"type": "http.request", "body": data, "more_body": False}

        try:
            rpc = json.loads(raw)
        except (ValueError, RecursionError):
            rpc = None
        event_methods = ("events/list", "events/subscribe", "events/unsubscribe")
        if (
            not isinstance(rpc, dict)
            or rpc.get("jsonrpc") != "2.0"
            or type(rpc.get("id")) not in (int, str)
        ):
            if isinstance(rpc, dict) and rpc.get("method") in event_methods:
                error = {"code": -32600, "message": "invalid_request"}
                payload = {"jsonrpc": "2.0", "id": None, "error": error}
                return await JSONResponse(payload)(scope, receive, send)
            return await app(scope, replay, send)
        method = rpc.get("method")
        if method in event_methods:
            try:
                check_transport()
            except ValueError:
                # Generic SDK parsing of an unknown extension can log rejected
                # parameters. Keep obsolete transports away from that parser.
                error = {"code": -32000, "message": "permission_denied",
                         "data": {"reason": "permission_denied"}}
                payload = {"jsonrpc": "2.0", "id": rpc["id"], "error": error}
                return await JSONResponse(payload)(scope, receive, send)
        elif not routed and (not tunnel or not tunnel.current_transport(tag)):
            return await app(scope, replay, send)
        channels = () if routed else (requests, requests.briefings, requests.proactive)
        if method == "initialize" and (routed or not requests.isolated):
            try:
                if routed:
                    check_transport()
                else:
                    gateway.probe.check("dot_events")
            except ValueError:
                if routed:
                    return await app(scope, replay, send)
                try:
                    gateway.probe.check("dot_proactive")
                except ValueError:
                    return await app(scope, replay, send)
            parts = []
            start = None

            async def advertise(message):
                nonlocal start
                if message["type"] == "http.response.start":
                    start = message
                elif message["type"] == "http.response.body":
                    parts.append(message.get("body", b""))
                    if not message.get("more_body"):
                        body = b"".join(parts)
                        if start["status"] == 200:
                            response = json.loads(body)
                            if "result" in response:
                                response["result"]["capabilities"]["events"] = {}
                                for channel in channels:
                                    channel.trace("capability.advertised")
                                body = json.dumps(response).encode()
                        headers = [
                            (k, v)
                            for k, v in start["headers"]
                            if k.lower() != b"content-length"
                        ]
                        await send(
                            dict(
                                start,
                                headers=headers
                                + [(b"content-length", str(len(body)).encode())],
                            )
                        )
                        await send({"type": "http.response.body", "body": body})

            return await app(scope, replay, advertise)
        if method not in event_methods:
            return await app(scope, replay, send)
        params = rpc.get("params", {})
        name = params.get("name") if isinstance(params, dict) else None
        targets = channels if method == "events/list" else [channel for channel in channels if channel.name == name]
        token = registration_attempt.set(uuid4().hex[:12]) if method != "events/list" else None
        for channel in targets:
            channel.trace(method)
        response = {"jsonrpc": "2.0", "id": rpc["id"]}
        try:
            params = rpc.get("params", {})
            if not isinstance(params, dict):
                raise TypeError("invalid_argument")
            gateway.admit_dot_call()
            result = await requests.rpc(method, params, check_transport=check_transport)
            response["result"] = result
        except (
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
            OSError,
            HTTPException,
        ) as exc:
            reason = "timeout" if isinstance(exc, TimeoutError) else str(exc)
            if reason not in {
                "storage_unavailable",
                "busy",
                "invalid_argument",
                "approval_required",
                "permission_denied",
                "challenge_failed",
                "source_unavailable",
                "timeout",
            }:
                reason = "challenge_failed"
            for channel in targets:
                channel.trace("rpc.error", reason)
            response["error"] = {
                "code": -32015
                if reason in ("challenge_failed", "timeout")
                else -32602
                if reason == "invalid_argument"
                else -32000,
                "message": reason,
                "data": {"reason": reason},
            }
        finally:
            if token is not None:
                registration_attempt.reset(token)
        return await JSONResponse(response)(scope, receive, send)

    return RequestBodyLimitMiddleware(extension, gateway.settings.max_request_body_size)
