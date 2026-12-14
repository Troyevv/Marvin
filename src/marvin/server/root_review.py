"""Independent owner origin. No access to the profile, MCP or either execution socket."""

from marvin.core.language import current, tr

import asyncio
from base64 import b64encode, b64decode
from datetime import datetime, timezone
from html import escape
import json
import os
from pathlib import Path
import secrets
from time import time
from urllib.parse import parse_qsl

from starlette.requests import Request
from starlette.responses import HTMLResponse
import uvicorn

from marvin.core.operations import canonical, sha
from .n8n.owner import HEADERS, ROOT, STYLE, origin
from .n8n.runtime import private
from .root_worker import Review, signing_bytes, WINDOW


def render(title, content, target, payload=""):
    nonce = secrets.token_urlsafe(24)
    headers = dict(HEADERS)
    headers["Content-Security-Policy"] += f"; script-src 'nonce-{nonce}'; form-action {target}"
    headers["Cross-Origin-Opener-Policy"] = "same-origin"
    headers["Referrer-Policy"] = "strict-origin"
    script = Path(__file__).with_name("root_review.js").read_text(encoding="utf-8")
    labels = {
        "failure": tr("server.root_review", "Key unavailable. Check HTTPS and browser permission to store a key on this device."),
        "missing": tr("server.root_review", "This browser has no key yet."),
        "fingerprint": tr("server.root_review", "Key fingerprint · "),
    }
    return HTMLResponse(f"""<!doctype html><html lang="{current()}"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>Marvin · {title}</title><style>{STYLE}
    pre{{white-space:pre-wrap;tab-size:4;overflow-wrap:anywhere;padding:14px;border-radius:8px;
    background:#152832;color:#f0faf7;direction:ltr;unicode-bidi:isolate}}
    code{{font-size:.87rem}}button:disabled{{opacity:.55;cursor:default}}
    .warn{{border-left:4px solid #99372b;background:#fff0eb;padding:12px}}</style>
    <main><header>MARVIN · {tr("server.root_review", "OWNER SIGNATURE")}</header><h1>{title}</h1>
    {content}<p role="status" id="status">{tr("server.root_review", "Checking browser key…")}</p>
    <details><summary>{tr("server.root_review", "Browser public key")}</summary><code id="public"></code></details>
    </main><script nonce="{nonce}" data-message="{payload}" data-labels="{escape(json.dumps(labels))}">{script}</script></html>""", headers=headers)


def protection(script):
    pin = ""
    if script.external_sha256:
        pin = tr("server.root_review", "<h2>External script</h2><p>SHA-256 matches the supplied value. Verify it independently. The text above will run.</p>\n        <code>{0}</code>").format(script.external_sha256)
    guard = script.guard
    if not guard:
        return pin + tr("server.root_review", "<p class=\"warn\">No automatic rollback. Reject access changes and unverified external files.</p>")
    names = {"network": tr("server.root_review", "Network"), "vpn": "VPN", "firewall": tr("server.root_review", "Firewall"), "ssh": "SSH",
             "systemd": tr("server.root_review", "systemd services"), "marvin": tr("server.root_review", "Marvin management")}
    titles = (tr("server.root_review", "Before change"), tr("server.root_review", "Post-change check"), tr("server.root_review", "Local rollback"), tr("server.root_review", "Recovery check"))
    scripts = "".join(f"<h3>{title}</h3><pre><code>{escape(text)}</code></pre><code>{sha(text)}</code>"
                      for title, text in zip(titles, guard.scripts(), strict=True))
    return pin + tr("server.root_review", "<h2>{0} · Access protection</h2>\n    <p>One signature also authorises the following scripts as root from / without arguments. Each check takes up to 20 s, rollback up to 60 s.</p>\n    <p class=\"warn\">After verification the agent has 90 s to confirm external access. On failure or no response the timer starts rollback {1} s after scheduling. Rebooting removes the timer. Verify backup access.</p>{2}").format(names[guard.target], guard.delay(script.timeout_seconds), scripts)


def review_page(review, target):
    plan, script = review.plan, review.command
    script.verify(plan)
    now = time()
    if not now < plan.approve_by <= now + WINDOW:
        raise ValueError("expired_plan")
    expires = datetime.fromtimestamp(plan.approve_by, timezone.utc).strftime("%H:%M:%S UTC")
    digest = sha(canonical(plan.model_dump(mode="json")))
    # Only the trusted renderer constructs this form. No title, CSS, JS, destination
    # or summary is accepted from the proposing process.
    return render(tr("server.root_review", "Run as root"), tr("server.root_review", "\n    <aside>Server · <b>{0}</b><br>Run by {1}</aside>\n    <p class=\"warn\">The script will have full control of the server. Check every line and argument. Cancellation stops processes but cannot undo data changes.</p>\n    <h2>Script · /bin/sh</h2><pre><code>{2}</code></pre>\n    <p>Directory · <code>{3}</code><br>Timeout · {4} s</p>\n    <h2>Arguments in order</h2><pre>{5}</pre>\n    {6}\n    <details><summary>Exact bytes and SHA-256</summary>\n    <p>UTF-8 script in JSON</p><code>{7}</code>\n    <p>Parameters</p><code>{8}</code>\n    <p>Script · <code>{9}</code></p>\n    <p>Parameters · <code>{10}</code></p>\n    <p>Plan · <code>{11}</code></p>\n    <p>Operation · <code>{12}</code></p>\n    <p>Session · <code>{13}</code></p></details>\n    <form method=\"post\" action=\"{14}{15}\" id=\"decision\">\n      <input type=\"hidden\" name=\"challenge\" value=\"{16}\">\n      <input type=\"hidden\" name=\"digest\" value=\"{17}\">\n      <input type=\"hidden\" name=\"operation_id\" value=\"{18}\">\n      <input type=\"hidden\" name=\"key_id\"><input type=\"hidden\" name=\"signature\">\n      <button name=\"choice\" value=\"deny\">Deny</button>\n      <button type=\"button\" class=\"primary danger\" id=\"approve\" disabled>Sign and run once</button>\n    </form>").format(escape(plan.device_id), expires, escape(script.script), escape(json.dumps(script.cwd, ensure_ascii=False)), script.timeout_seconds, escape(json.dumps(script.args, ensure_ascii=False)), protection(script), escape(canonical(script.script)), escape(script.parameters()), plan.script_sha256, plan.parameters_sha256, digest, plan.operation_id, plan.session, target, ROOT, review.form_nonce, digest, plan.operation_id), target, b64encode(signing_bytes(plan)).decode())


class Reviewer:
    def __init__(self, address, owner):
        self.host = origin(address).netloc
        if origin(owner).hostname == origin(address).hostname:
            raise ValueError("invalid_argument")
        self.owner = owner

    async def __call__(self, scope, receive, send):
        request = Request(scope, receive)
        try:
            if (request.url.scheme != "https" or request.headers.getlist("host") != [self.host]
                    or scope["query_string"] or scope["raw_path"] != request.url.path.encode()):
                raise ValueError()
            if request.method == "GET" and request.url.path == "/":
                response = render(tr("server.root_review", "Browser enrolment"), tr("server.root_review", "\n                <p>Create a key on this device. Add its public key to trusted keys on the server and verify the fingerprint. The private key stays in the browser.</p>\n                <button id=\"enroll\" class=\"primary\" disabled>Create key</button>"), self.owner)
            elif (request.method == "POST" and request.url.path == "/review"
                  and request.headers.getlist("origin") == [self.owner]
                  and request.headers.getlist("content-type") == ["application/x-www-form-urlencoded"]):
                data = bytearray()
                async with asyncio.timeout(5):
                    async for chunk in request.stream():
                        if len(data) + len(chunk) > 102400:
                            raise ValueError()
                        data.extend(chunk)
                (key, value), = parse_qsl(data.decode(), strict_parsing=True, max_num_fields=1)
                if key != "review":
                    raise ValueError()
                packet = Review.model_validate_json(b64decode(value, altchars=b"-_", validate=True))
                response = review_page(packet, self.owner)
            else:
                raise ValueError()
        except (ValueError, TimeoutError):
            response = HTMLResponse(tr("server.root_review", "Check the address and request expiry in Marvin."), 403, headers=HEADERS)
        await response(scope, receive, send)


if __name__ == "__main__":
    creds = Path(os.environ["CREDENTIALS_DIRECTORY"])
    from marvin.core import language
    profile = language.server_profile()
    language.activate(language.resolve(profile) if (profile / language.FILE).is_file() else "ru")
    settings = json.loads((creds / "review.json").read_bytes())
    app = Reviewer(settings["origin"], settings["owner"])
    uvicorn.run(app, host=private(settings["bind"]), port=origin(settings["origin"]).port or 443,
                ssl_keyfile=str(creds / "review.key"), ssl_certfile=str(creds / "review.crt"),
                proxy_headers=False, access_log=False, ws="none", lifespan="off", limit_concurrency=8)
