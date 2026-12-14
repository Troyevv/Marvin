"""Presentation of the updater receipt and Core's current status. No probes or retries."""

from marvin.core.language import timestamp, messages, tr
import re
import time
from datetime import datetime, timezone

from .feed import VERSION

@messages
def NAMES():
    return {"media": tr("updates.result", "Media"), "system": tr("updates.result", "System"), "desktop": tr("updates.result", "Desktop"), "edgpt": "EDGPT", "dot": "Dot", "codex": "Codex", "core": tr("updates.result", "Core")}


def dot_labels():
    return (tr("updates.result", "Requests"), tr("updates.result", "Summaries"), tr("updates.result", "Initiative"))


@messages
def PHASES():
    return {"checking": tr("updates.result", "Check release"), "preflight": tr("updates.result", "Check space"), "download": tr("updates.result", "Download"),
              "verify": tr("updates.result", "Verify signature and file"), "prepare": tr("updates.result", "Preparing"), "ready": tr("updates.result", "Restart"),
              "install": tr("updates.result", "Installation handoff"), "waiting": tr("updates.result", "Stop Marvin"), "copy": tr("updates.result", "Copy profile"), "apply": tr("updates.result", "Apply package"),
              "migrate": tr("updates.result", "Migrate data"), "switch": tr("updates.result", "Switch profile"), "probe": tr("updates.result", "Check startup"),
              "commit": tr("updates.result", "Confirm installation")}


@messages
def OUTCOMES():
    return {"installed": tr("updates.result", "Package installed"), "restored": tr("updates.result", "Previous version restored"),
                "deferred": tr("updates.result", "Installation deferred"), "error": tr("updates.result", "Installation did not start"), "unknown": tr("updates.result", "Result unconfirmed")}


def version(value):
    return value if isinstance(value, str) and len(value) <= 48 and VERSION.fullmatch(value) else "—"


def diagnostic(op, action, rows=()):
    # Only allowlisted facts. Neither exception text nor raw module/connection payloads cross this boundary.
    phase = str(op.get("phase"))
    stamp = op.get("time")
    when = (timestamp(datetime.fromtimestamp(stamp, timezone.utc), "%d.%m.%Y %H:%M UTC")
            if isinstance(stamp, (int, float)) and 0 < stamp < 32503680000 else "—")
    channel = op.get("channel")
    lines = [tr("updates.result", "Marvin update"), tr("updates.result", "Versions: {0} → {1}").format(version(op.get('previous')), version(op.get('target'))),
             tr("updates.result", "Channel: ") + (channel if channel in ("Stable", "Preview") else "—"),
             tr("updates.result", "Time: ") + when, tr("updates.result", "Step: ") + (f"{PHASES[phase]} ({phase})" if phase in PHASES else "—"),
             tr("updates.result", "Verdict: ") + OUTCOMES[op["outcome"]]]
    if re.fullmatch("[0-9a-f]{32}", str(op.get("id"))):
        lines.append(tr("updates.result", "Operation: ") + op["id"])
    if re.fullmatch(r"(?:WinError|errno|HTTP) [0-9]{1,6}|InvalidSignature", str(op.get("code"))):
        lines.append(tr("updates.result", "Code: ") + op["code"])
    lines.extend(row["name"] + ": " + row["label"] for row in rows)
    return "\n".join([*lines, tr("updates.result", "Next: ") + action])


def error_code(exc):
    if getattr(exc, "winerror", None):
        return f"WinError {exc.winerror}"
    if getattr(exc, "errno", None):
        return f"errno {exc.errno}"
    return ""


def dot_state(status):
    phase = status.get("state")
    expiry = status.get("lease_expires_at")
    if phase == "expired" or isinstance(expiry, (float, int)) and expiry <= time.time():
        return "error", tr("updates.result", "Subscription expired")
    if phase == "registered" and status.get("subscribed"):
        return "ok", tr("updates.result", "Connected")
    if phase in ("verifying", "approved", "waiting_approval"):
        return "waiting", tr("updates.result", "Waiting for permission") if phase == "waiting_approval" else tr("updates.result", "Checking")
    if phase in ("idle", "unsubscribed", "revoked", "permission_error") and not any(
        status.get(k) for k in ("approved", "consent_saved", "subscribed", "registered_at", "lease_expires_at")
    ):
        return "off", tr("updates.result", "Not configured")
    return "error", tr("updates.result", "Recovery required") if phase == "restore_required" else tr("updates.result", "Unavailable")


def present(op, current, core, ui, profile, stores, modules, tunnel, subscriptions):
    rows = []

    def add(name, state, label, dest=""):
        rows.append(dict(name=name, state=state, label=label, dest=dest))

    add(tr("updates.result", "Core and interface"), "ok" if core and ui else "waiting", tr("updates.result", "Running") if core and ui else tr("updates.result", "Checking"))
    add(tr("updates.result", "Production profile"), "ok" if profile else "error", tr("updates.result", "Available") if profile else tr("updates.result.variant", "Unavailable"))
    missing = (set(op.get("stores", ())) | {"core"}) - set(stores)
    if missing:
        for name in sorted(missing):
            add(tr("updates.result", "Storage · ") + NAMES.get(name, tr("updates.result", "Module")), "error", tr("updates.result", "Unavailable"), "storage")
    else:
        add(tr("updates.result", "Data stores"), "ok", tr("updates.result.variant", "Available"))

    by_name = {m["name"]: m for m in modules}
    ready = []
    for key in sorted(set(by_name) | set(op.get("running", ()))):
        module = by_name.get(key, {})
        state = module.get("state")
        title = NAMES.get(key, tr("updates.result", "Module"))
        if state in ("starting", "stopping"):
            add(title, "waiting", tr("updates.result", "Checking"))
        elif module.get("paused") or state == "stopped":
            add(title, "off", tr("updates.result", "Paused") if module.get("paused") else tr("updates.result", "Off"))
        elif state == "running" and module.get("ready") is False:
            if module.get("reason") in ("codex_checking", "codex_stale"):
                add(title, "waiting", tr("updates.result", "Checking"))
            elif module.get("reason") == "codex_missing" and key not in op.get("running", ()):
                add(title, "off", tr("updates.result", "Not configured"))
            else:
                add(title, "error", tr("updates.result.variant", "Unavailable"), key if key in NAMES else "modules")
        elif state == "running" and not module.get("error"):
            ready.append(title)
        else:
            add(title, "error", tr("updates.result.variant", "Unavailable"), key if key in NAMES else "modules")
    if ready:
        add(tr("updates.result", "Modules · ") + ", ".join(ready), "ok", tr("updates.result", "Running") if len(ready) > 1 else tr("updates.result.variant", "Running"))
    elif not by_name:
        add(tr("updates.result", "Modules"), "waiting", tr("updates.result", "Checking"))

    phase = tunnel.get("phase") or tunnel.get("channel")
    if tunnel.get("configured") is False:
        add(tr("updates.result", "ChatGPT connection"), "off", tr("updates.result", "Not configured"))
    elif tunnel.get("disabled"):
        add(tr("updates.result", "ChatGPT connection"), "off", tr("updates.result.variant", "Off"))
    elif tunnel.get("error") or str(tunnel.get("mcp_probe")).startswith(("degraded/", "error/")):
        add(tr("updates.result", "ChatGPT connection"), "error", tr("updates.result", "Unavailable"), "connection")
    elif tunnel.get("client_readiness") == "not_ready":
        add(tr("updates.result", "ChatGPT connection"), "waiting", tr("updates.result", "Checking"))
    elif phase in ("connected", "recent_activity"):
        add(tr("updates.result", "ChatGPT connection"), "ok", tr("updates.result", "Connected"))
    elif phase in ("connecting", "retrying", "unknown", None):
        add(tr("updates.result", "ChatGPT connection"), "waiting", tr("updates.result", "Checking"))
    else:
        add(tr("updates.result", "ChatGPT connection"), "error", tr("updates.result", "Unavailable"), "connection")
    if by_name.get("dot", {}).get("state") == "running":
        channels = [dot_state(s) for s in subscriptions]
        if not channels:
            add(tr("updates.result", "Dot subscriptions"), "error", tr("updates.result.variant", "Unavailable"), "dot")
        elif all(state == "off" for state, _ in channels):
            add(tr("updates.result", "Dot subscriptions"), "off", tr("updates.result.variant", "Not configured"))
        else:
            for name, (state, label) in zip(dot_labels(), channels):
                add("Dot · " + name, state, label, "dot" if state == "error" else "")

    outcome = op["outcome"]
    if version(current) == "—" or current != op.get("target" if outcome == "installed" else "previous"):
        outcome = "unknown"
    if outcome != "installed":
        status, title = "error", OUTCOMES[outcome]
        action = tr("updates.result", "Check version and data. Save diagnostics before retrying.")
    elif any(r["state"] == "error" for r in rows):
        status, title = "partial", tr("updates.result", "Marvin partially started")
        action = tr("updates.result", "Check marked components and retry readiness check.")
    elif any(r["state"] == "waiting" for r in rows):
        status, title = "waiting", tr("updates.result", "Checking Marvin readiness")
        action = tr("updates.result", "Wait for components to start. Rechecking will not start installation.")
    else:
        status, title, action = "ready", tr("updates.result", "Marvin ready"), tr("updates.result", "You can continue working.")
    return dict(status=status, title=title, action=action, outcome=OUTCOMES[outcome], rows=rows,
                current=version(current), target=version(op.get("target")),
                channel=op.get("channel") if op.get("channel") in ("Stable", "Preview") else "—",
                diagnostic=diagnostic(dict(op, outcome=outcome), action, rows))
