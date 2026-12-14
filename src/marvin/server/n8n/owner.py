"""Single-owner HTTPS forms for one management proposal at a time."""

from marvin.core.language import current, tr
from marvin.core.language import messages

import asyncio
from base64 import urlsafe_b64encode
from collections import deque
from datetime import datetime, timezone
from hashlib import scrypt
from html import escape
import json
import re
import secrets
from time import monotonic
from urllib.parse import parse_qsl, urlsplit

from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse

from ..operations import OwnerDecision, RegistrationPlan, WorkflowPlan
from ..shell import DURATIONS
from ..root_worker import Proof, Review
from .management import safe_error

ADMIN = "/v1/owner/shell"
ROOT = ADMIN + "/decision"
PATH = "/v1/owner/registration-approvals/"
COOKIE = "__Host-marvin-owner"
LIFETIME = 30 * 86400


@messages
def ACTIONS():
    return {"create": tr("server.n8n.owner", "Register"), "update": tr("server.n8n.owner", "Refresh"), "disable": tr("server.n8n.owner", "Disable"),
               "pause": tr("server.n8n.owner", "Pause reading"), "refresh": tr("server.n8n.owner", "Confirm compatibility and enable"),
               "enable": tr("server.n8n.owner", "Enable"), "remove": tr("server.n8n.owner", "Remove registration")}


@messages
def ERRORS():
    return {
        "stale_revision": tr("server.n8n.owner", "Catalogue changed. Prepare a new request."),
        "expired_plan": tr("server.n8n.owner", "Request expired. Prepare a new request."),
        "workflow_publication_changed": tr("server.n8n.owner", "Publication changed. Check revision in n8n."),
        "workflow_publication_unverified": tr("server.n8n.owner", "Could not verify n8n publication."),
        "busy": tr("server.n8n.owner", "Operation unavailable. Check n8n status."),
        "needs_review": tr("server.n8n.owner", "Review required. Check request status in n8n."),
    }


HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "same-origin",
           "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'",
           "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY"}
STYLE = """
*{box-sizing:border-box}body{margin:0;background:#edf3f2;color:#1d2930;font:16px/1.5 system-ui}
main{margin:5vh auto;padding:clamp(18px,4vw,36px);max-width:610px;background:white;border-radius:16px;
overflow-wrap:anywhere}h1{font-size:1.6rem;line-height:1.25}h2{font-size:1rem;margin-bottom:0}
header,b,a{color:#075f54}header{font-weight:700}p{margin:10px 0}ul{margin:4px 0;padding-left:22px}
aside{background:#ddf2eb;padding:12px;border-radius:8px}small{color:#465961}
button,input,select{font:inherit;padding:12px 16px;border:1px solid #075f54;border-radius:8px;
background:white;color:#075f54;margin:8px 4px 0 0;cursor:pointer}
input{width:100%;color:#1d2930}button.primary{background:#075f54;color:white;font-weight:600}
button.danger{background:#99372b;border-color:#99372b}button:hover{box-shadow:0 0 0 2px #6dbbb1}
button.logout{border:0;text-decoration:underline;padding-left:0}details{margin:12px 0}
@media(max-width:640px){main{margin:12px}button{width:100%}}
"""


def page(title, body="", status=200):
    return HTMLResponse(f'''<!doctype html><html lang="{current()}"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Marvin · {title}</title><style>{STYLE}</style><main><header>MARVIN SERVER</header>
<h1>{title}</h1>{body}</main></html>''', status, headers=HEADERS)


def derive(secret, salt):
    return scrypt(secret.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64*1024*1024, dklen=32)


def origin(value):
    parsed = urlsplit(value)
    if (not re.fullmatch(r"https://[a-z0-9.-]+(?::[0-9]+)?", value) or not parsed.hostname
            or parsed.port == 0 or parsed.port == 443 or parsed.hostname.endswith(".")):
        raise ValueError("invalid_argument")
    return parsed


def details(target):
    types = {"string": tr("server.n8n.owner", "string"), "integer": tr("server.n8n.owner", "integer"), "number": tr("server.n8n.owner", "number"), "boolean": tr("server.n8n.owner", "yes/no"),
             "object": tr("server.n8n.owner", "object"), "array": tr("server.n8n.owner", "list")}
    parts = [tr("server.n8n.owner", "<b>{0}</b> · revision {1}").format(escape(target.title), target.revision),
             f"<p>{escape(target.description)}</p>", tr("server.n8n.owner", "Read") if target.effect == "read" else tr("server.n8n.owner", "Modify")]
    for label, schema in ((tr("server.n8n.owner", "Input"), target.input_schema), (tr("server.n8n.owner", "Output"), target.output_schema)):
        parts.append(f"<h2>{label}</h2><ul>")
        for name, field in schema.properties.items():
            kind = types[field.type]
            required = tr("server.n8n.owner", "required") if name in (schema.required or ()) else tr("server.n8n.owner", "optional")
            hint = f" — {escape(field.description)}" if field.description else ""
            parts.append(f"<li>{escape(name)} · {kind} · {required}{hint}</li>")
        parts.append("</ul>" if schema.properties else tr("server.n8n.owner", "</ul>No parameters"))
    parts.append(tr("server.n8n.owner", "<details><summary>Publication and exact schema</summary>\n    <p>n8n workflow · {0}<br>Version · {1}</p>\n    <p>Input · {2}</p>\n    <p>Output · {3}</p></details>").format(escape(target.n8n_workflow_id), escape(target.n8n_published_version_id), escape(target.input_schema.model_dump_json(exclude_none=True)), escape(target.output_schema.model_dump_json(exclude_none=True))))
    return "".join(parts)


class Owner:
    def __init__(self, management, address, n8n, verifier, shell=None):
        self.management = management
        self.shell = shell
        self.reg = management.reg if management else shell.ops.registration
        self.origin = address
        self.host = origin(address).netloc
        if (n8n and origin(n8n).hostname == origin(address).hostname) or len(verifier) != 48:
            raise ValueError("invalid_argument")
        self.result = (n8n or "") + "/webhook/marvin-result?id="
        self.salt, self.verifier = verifier[:16], verifier[16:]
        self.sessions = {}
        self.attempts = deque()

    def url(self, oid):
        return self.origin + PATH + oid

    def revoke(self):
        with self.reg.ops.core.lock:
            self.sessions.clear()
            if self.shell:
                self.shell.close("revoked")

    def login(self, secret):
        with self.reg.ops.core.lock:
            now = monotonic()
            while self.attempts and self.attempts[0] <= now - 60:
                self.attempts.popleft()
            if len(self.attempts) >= 5:
                raise ValueError("busy")
            self.attempts.append(now)
        if not secrets.compare_digest(derive(secret, self.salt), self.verifier):
            raise ValueError("permission_denied")
        token = secrets.token_urlsafe(32)
        with self.reg.ops.core.lock:
            if len(self.sessions) >= 8:
                self.sessions.pop(next(iter(self.sessions)))
            self.sessions[token] = (now + LIFETIME, {})
        return token

    def session(self, token):
        expires, challenges = self.sessions.get(token, (0, None))
        if expires <= monotonic():
            self.sessions.pop(token, None)
            return None
        return challenges

    def consume(self, token, nonce, op):
        challenges = self.session(token)
        if challenges is None or challenges.pop(nonce, None) != (op.plan.operation_id, op.digest):
            raise ValueError("permission_denied")

    def show(self, token, op):
        plan = op.plan
        change = plan.steps[0].change
        self.reg.authorize(plan, plan.policy_epoch)
        before = self.reg.book.snapshot.get(change.registration_id)
        old = tr("server.n8n.owner", "No entry") if not before else (tr("server.n8n.owner", "Enabled") if before.enabled else tr("server.n8n.owner", "Disabled"))
        after = {"create": tr("server.n8n.owner", "Enabled"), "enable": tr("server.n8n.owner", "Enabled"), "update": tr("server.n8n.owner", "Disabled"),
                 "pause": tr("server.n8n.owner", "Pause"), "refresh": tr("server.n8n.owner", "Enabled"), "disable": tr("server.n8n.owner", "Disabled"), "remove": tr("server.n8n.owner", "Removed from catalogue")}[change.action]
        target = change.manifest or before.manifest
        summary = details(target)
        if change.action == "pause":
            summary += (tr("server.n8n.owner", "<p>New calls will stop. Publish edits only after Marvin confirms all calls have finished and the update can proceed.</p>"))
        if change.action == "refresh":
            summary += (tr("server.n8n.owner", "<p>Previous version · {0}<br>New version · {1}<br>Path · {2}<br>Fingerprint · {3}</p><p>I confirm that purpose, input and output are unchanged. The workflow remains read-only within its previous limits. If anything changed, reject the request and choose Update with a new ID and path.</p>").format(escape(before.manifest.n8n_published_version_id), escape(target.n8n_published_version_id), escape(target.webhook_path), target.publication_fingerprint))
        if change.action in ("create", "enable", "refresh") and target.effect == "read":
            summary += (tr("server.n8n.owner", "<p>After activation ChatGPT with read permission can call this publication without further approval. Verify that it only reads data.</p>"))
        if change.action == "update":
            summary += tr("server.n8n.owner", "<details><summary>Before update</summary>") + details(before.manifest) + "</details>"
        if change.action == "remove":
            summary += tr("server.n8n.owner", "<p>The workflow will remain in n8n.</p>")
        return self.confirmation(token, op, ACTIONS[change.action],
                                 f"{escape(change.registration_id)} · {old} → {after}", summary,
                                 tr("server.n8n.owner", "Approval changes the catalogue. The workflow will not run now."),
                                 change.action == "remove")

    def show_effect(self, token, op):
        plan = op.plan
        target = self.reg.ops.changes.authorize(plan, plan.policy_epoch).manifest
        step, = plan.steps
        values = json.dumps(json.loads(step.input_json), ensure_ascii=False, indent=2)
        summary = (tr("server.n8n.owner", "<b>{0}</b><p>{1}</p><h2>Run parameters</h2><pre style='white-space:pre-wrap'>{2}</pre><p>Request key · {3}</p><details><summary>Check publication and operation</summary>n8n workflow · {4}<br>Version · {5}<br>Fingerprint · {6}<br>Operation · {7}<br>SHA-256 · {8}</details>").format(escape(target.title), escape(target.description), escape(values), escape(plan.idempotency_key), escape(target.n8n_workflow_id), escape(target.n8n_published_version_id), step.publication_fingerprint, plan.operation_id, op.digest))
        return self.confirmation(token, op, tr("server.n8n.owner", "Apply change"),
                                 tr("server.n8n.owner", "{0} · revision {1}").format(target.id, target.revision), summary,
                                 tr("server.n8n.owner", "You authorise one run with these parameters. Once submitted, the change may be impossible to stop."), True)

    def confirmation(self, token, op, action, heading, summary, warning, destructive):
        plan = op.plan
        expires = datetime.fromtimestamp(plan.expires, timezone.utc).strftime("%H:%M:%S UTC")
        nonce = secrets.token_urlsafe(32)
        challenges = self.session(token)
        if challenges is None:
            raise ValueError("permission_denied")
        if len(challenges) >= 8:
            challenges.pop(next(iter(challenges)))
        challenges[nonce] = (plan.operation_id, op.digest)
        danger = "danger" if destructive else ""
        return page(action, tr("server.n8n.owner", "\n        <aside>{0}</aside><p>{1}</p>\n        <small>Device · {2}<br>Decide by {3}</small>\n        <p>{4}</p>\n        <form method=\"post\"><input type=\"hidden\" name=\"challenge\" value=\"{5}\">\n        <input type=\"hidden\" name=\"digest\" value=\"{6}\">\n        <button class=\"primary {7}\" name=\"choice\" value=\"approve\">{8}</button>\n        <button name=\"choice\" value=\"deny\">Deny</button><br>\n        <button class=\"logout\" name=\"choice\" value=\"logout\">Sign out of Marvin</button></form>").format(heading, summary, escape(plan.device_id), expires, warning, nonce, op.digest, danger, action))

    def root_form(self, token):
        shell = self.shell
        if not shell.review_origin or not shell.session:
            return ""
        challenges = self.session(token)
        for oid in list(shell.connections):
            if shell.ops.get(oid).state != "awaiting_approval":
                continue
            try:
                op, command = shell.root_review(oid)
            except ValueError:
                # A stale proposal must never hide the session stop button.
                return ""
            nonce = secrets.token_urlsafe(32)
            if len(challenges) >= 8:
                challenges.pop(next(iter(challenges)))
            challenges[nonce] = (oid, op.digest)
            review = Review(plan=op.plan, command=command, form_nonce=nonce)
            packet = urlsafe_b64encode(review.model_dump_json().encode()).decode()
            return tr("server.n8n.owner", "<h2>Pending decision · root</h2>\n            <p>Verify the trusted page address before signing.</p>\n            <form method=\"post\" action=\"{0}/review\">\n            <input type=\"hidden\" name=\"review\" value=\"{1}\">\n            <button type=\"submit\">Review script</button></form>").format(escape(shell.review_origin), packet)
        return ""

    def decide_root(self, token, fields):
        with self.reg.ops.core.lock:
            if (set(fields) != {"choice", "challenge", "operation_id", "digest", "key_id", "signature"}
                    or fields["choice"] not in ("approve", "deny")):
                raise ValueError("invalid_argument")
            op, _ = self.shell.root_review(fields["operation_id"])
            if fields["digest"] != op.digest:
                raise ValueError("conflict")
            proof = None
            if fields["choice"] == "approve":
                proof = Proof(key_id=fields["key_id"], signature=fields["signature"])
            self.consume(token, fields["challenge"], op)
            self.shell.decide_root(op, proof)
        return RedirectResponse(self.origin + ADMIN, 303, headers=HEADERS)

    def shell_form(self, token, fields):
        shell = self.shell
        shell.expire()
        challenges = self.session(token)
        if fields is not None:
            if (set(fields) != {"choice", "challenge", "minutes"}
                    or challenges.pop(fields["challenge"], None) != (ADMIN, shell.revision)
                    or fields["minutes"] not in {str(m) for m in DURATIONS}):
                raise ValueError("permission_denied")
            if fields["choice"] == "logout":
                shell.close()
                self.sessions.pop(token)
                response = page(tr("server.n8n.owner", "Signed out of Marvin"))
                response.delete_cookie(COOKIE, secure=True, httponly=True)
                return response
            shell.change_session(fields["choice"], int(fields["minutes"]))
            return RedirectResponse(self.origin + ADMIN, 303, headers=HEADERS)
        review = self.root_form(token)
        nonce = secrets.token_urlsafe(32)
        if len(challenges) >= 8:
            challenges.pop(next(iter(challenges)))
        challenges[nonce] = (ADMIN, shell.revision)
        options = "".join(tr("server.n8n.owner", "<option value=\"{0}\"{1}>{2} minutes</option>").format(m, ' selected' if m == 60 else '', m)
                          for m in DURATIONS)
        state = tr("server.n8n.owner", "Session closed")
        actions = tr("server.n8n.owner", "<button class=\"primary\" name=\"choice\" value=\"open\">Open session</button>")
        if shell.session:
            end = datetime.now(timezone.utc).timestamp() + shell.deadline - monotonic()
            state = tr("server.n8n.owner", "Active until ") + datetime.fromtimestamp(end, timezone.utc).strftime("%d.%m %H:%M:%S UTC")
            actions = (tr("server.n8n.owner", "<button class=\"primary\" name=\"choice\" value=\"extend\">Extend</button><button class=\"primary danger\" name=\"choice\" value=\"close\">Close and stop</button>"))
        active = next(iter(shell.pending), None)
        current = tr("server.n8n.owner", "Operation · {0}").format(active) if active else tr("server.n8n.owner", "No active commands")
        response = page(tr("server.n8n.owner", "Linux commands"), tr("server.n8n.owner", "\n        <aside><b>{0}</b><br>{1}</aside>{2}\n        <p>All administrative connection clients can run commands with marvin-shell privileges and read results. Closing the session stops the running command.</p>\n        <small>Device · {3}</small>\n        <form method=\"post\"><input type=\"hidden\" name=\"challenge\" value=\"{4}\">\n        <p><label>Duration from now <select name=\"minutes\">{5}</select></label></p>\n        {6}<br><button class=\"logout\" name=\"choice\" value=\"logout\">Sign out of Marvin</button>\n        </form><a href=\"{7}\">Refresh status</a>").format(state, current, review, escape(shell.core.device_id), nonce, options, actions, ADMIN))

        if review:
            response.headers["Referrer-Policy"] = "strict-origin"
            response.headers["Content-Security-Policy"] += f"; form-action 'self' {shell.review_origin}"
        return response

    def handle(self, oid, token, fields):
        if oid is not None:
            self.management.check()
        if fields is not None and set(fields) == {"secret"}:
            session = self.login(fields["secret"])
            response = RedirectResponse(self.url(oid) if oid else self.origin + ADMIN, 303, headers=HEADERS)
            response.set_cookie(COOKIE, session, max_age=LIFETIME, secure=True, httponly=True, samesite="lax")
            return response
        with self.reg.ops.core.lock:
            if self.session(token) is None:
                if fields is not None:
                    raise ValueError("permission_denied")
                label = tr("server.n8n.owner", "Sign in and open plan") if oid else tr("server.n8n.owner", "Sign in")
                return page(tr("server.n8n.owner", "Owner sign-in"), tr("server.n8n.owner", "<form method=\"post\"><label>Marvin secret\n                  <input name=\"secret\" type=\"password\" autocomplete=\"current-password\" required></label>\n                  <p>This device will stay signed in for up to 30 days or until the server restarts.</p>\n                  <button class=\"primary\">{0}</button></form>").format(label))
            if oid is None:
                return self.shell_form(token, fields)
            op = self.reg.ops.get(oid, remote=True)
            effect = isinstance(op.plan, WorkflowPlan)
            if effect and fields is None:
                if op.state == "awaiting_approval":
                    return self.show_effect(token, op)
                return page(tr("server.n8n.owner", "Decision no longer required"),
                            tr("server.n8n.owner", "<p>Check the result in Marvin using the operation number.</p><aside>") + oid + "</aside>")
            if not effect and (not isinstance(op.plan, RegistrationPlan) or op.plan.source != "management"
                    or op.plan.principal != self.management.principal):
                raise ValueError("permission_denied")
            if fields is None:
                if op.state == "awaiting_approval":
                    return self.show(token, op)
                return RedirectResponse(self.result + oid, 303, headers=HEADERS)
            if set(fields) != {"choice", "digest", "challenge"} or fields["digest"] != op.digest:
                raise ValueError("permission_denied")
            if fields["choice"] == "logout":
                self.consume(token, fields["challenge"], op)
                if self.shell:
                    self.shell.close()
                self.sessions.pop(token)
                response = page(tr("server.n8n.owner", "Signed out of Marvin"))
                response.delete_cookie(COOKIE, secure=True, httponly=True)
                return response
            if fields["choice"] not in ("approve", "deny") or op.state != "awaiting_approval":
                raise ValueError("conflict")
            if self.sessions[token][1].get(fields["challenge"]) != (oid, op.digest):
                raise ValueError("permission_denied")
        decision = OwnerDecision(**op.binding(), allow=fields["choice"] == "approve")
        if decision.allow:
            self.reg.ops.providers[op.plan.action].check_decision(op.plan)
        self.reg.ops.decide_browser(decision, self, token, fields["challenge"])
        if effect:
            return page(tr("server.n8n.owner", "Run approved") if decision.allow else tr("server.n8n.owner", "Run denied"),
                        tr("server.n8n.owner", "<p>Check the result in Marvin using the operation number.</p><aside>") + oid + "</aside>")
        return RedirectResponse(self.result + oid, 303, headers=HEADERS)

    async def __call__(self, scope, receive, send):
        request = Request(scope, receive)
        try:
            match = re.fullmatch(PATH + "([0-9a-f]{32})", request.url.path)
            shell_page = request.url.path == ADMIN and self.shell is not None
            decision = (request.url.path == ROOT and self.shell is not None
                        and self.shell.review_origin and request.method == "POST")
            if (not (decision or shell_page or (match and self.management)) or request.url.scheme != "https" or request.headers.getlist("host") != [self.host]
                    or scope["raw_path"] != request.url.path.encode() or scope["query_string"]
                    or "authorization" in request.headers or request.method not in ("GET", "POST")):
                raise ValueError("permission_denied")
            fields = None
            if request.method == "POST":
                if (request.headers.getlist("origin") != [self.shell.review_origin if decision else self.origin]
                        or request.headers.getlist("content-type") != ["application/x-www-form-urlencoded"]):
                    raise ValueError("permission_denied")
                data = bytearray()
                async with asyncio.timeout(5):
                    async for chunk in request.stream():
                        if len(data) + len(chunk) > 2048:
                            raise ValueError("size_limit")
                        data.extend(chunk)
                pairs = parse_qsl(data.decode(), strict_parsing=True, max_num_fields=6 if decision else 3, keep_blank_values=True)
                fields = dict(pairs)
                if len(fields) != len(pairs):
                    raise ValueError("invalid_argument")
            token = request.cookies.get(COOKIE)
            if decision:
                response = await asyncio.to_thread(self.decide_root, token, fields)
            else:
                response = await asyncio.to_thread(self.handle, match[1] if match else None, token, fields)
        except Exception as exc:
            code = safe_error(exc)
            message = ERRORS.get(code, tr("server.n8n.owner", "Check sign-in and reopen request."))
            response = page(tr("server.n8n.owner", "Action unavailable"), f"<p>{message}</p>", 403)
        await response(scope, receive, send)
