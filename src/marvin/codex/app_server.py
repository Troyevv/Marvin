"""Bounded stdio client for the reviewed OpenAI app-server v2 contract."""

import asyncio
import base64
import ctypes
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from contextlib import suppress
from pathlib import Path

VERSION = "0.173.0"
MAX_TEXT = 4096
MAX_PNG = 256 * 1024
TURN_TIMEOUT = 120
PROFILE = "marvin_analysis"
DISABLED = (
    "shell_tool",
    "unified_exec",
    "view_image",
    "apply_patch_freeform",
    "code_mode",
    "code_mode_host",
    "js_repl",
    "apps",
    "plugins",
    "hooks",
    "plugin_hooks",
    "memories",
    "multi_agent",
    "multi_agent_v2",
    "browser_use",
    "computer_use",
    "image_generation",
    "workspace_dependencies",
    "skill_mcp_dependency_install",
    "skill_search",
    "request_permissions_tool",
    "remote_control",
    "goals",
    "shell_snapshot",
    "unbounded_connection_retries",
    "browser_use_external",
    "in_app_local_automation",
    "multi_env_copy_file",
    "remote_plugin",
    "tool_suggest",
    "multi_environment_mcp",
    "standalone_web_search",
    "agent_message_board",
)
ERRORS = {
    "codex_missing": "Установите официальный Codex CLI.",
    "codex_version": f"Для проверенного протокола требуется Codex CLI {VERSION}.",
    "codex_login": "Войдите в Codex CLI через ChatGPT и обновите состояние.",
    "codex_limits": "Доступная квота Codex исчерпана.",
    "codex_model": "Модель или уровень reasoning недоступны.",
    "codex_policy": "App Server не подтвердил ограничения режима анализа.",
    "codex_transport": "Соединение с App Server прервано.",
    "codex_protocol": "Ответ App Server не соответствует контракту.",
    "codex_output": "Ответ превысил лимит или нарушил схему.",
    "codex_account": "Учётная запись или рабочая область изменилась.",
    "codex_stale": "Требуется обновить состояние Codex.",
    "codex_probe": "Код из ответа отличается от кода тестового окна.",
}


def rpc_error(error):
    info = error.get("codexErrorInfo") or (error.get("data") or {}).get(
        "codexErrorInfo"
    )
    if isinstance(info, dict):
        info = next(iter(info), None)
    return {
        "usageLimitExceeded": "codex_limits",
        "rateLimitExceeded": "codex_limits",
        "sessionBudgetExceeded": "codex_limits",
        "modelNotFound": "codex_model",
        "unauthorized": "codex_login",
        "sandboxError": "codex_policy",
    }.get(info, "codex_transport")


def executable():
    override = os.environ.get("MARVIN_CODEX_EXECUTABLE")
    if override and not Path(override).is_absolute():
        raise ValueError("codex_missing")
    path = override or shutil.which("codex.exe" if os.name == "nt" else "codex")
    if path and Path(path).is_file():
        native = Path(path).resolve()
        with native.open("rb") as file:
            header = file.read(4)
        if (header.startswith(b"MZ") and os.name == "nt") or (
            header == b"\x7fELF" and os.name != "nt"
        ):
            return str(native)
    # Npm installs a Node launcher. Run its native payload directly so cancellation
    # owns the actual app-server PID, including on systems without POSIX signals.
    shim = path or (shutil.which("codex.cmd") if os.name == "nt" else None)
    if not shim or override:
        raise ValueError("codex_missing")
    wrapper = Path(shim).resolve()
    package = (
        wrapper.parent / "node_modules" / "@openai" / "codex"
        if os.name == "nt"
        else wrapper.parent.parent
    )
    pattern = (
        "codex-win32-*/vendor/*/bin/codex.exe"
        if os.name == "nt"
        else "codex-linux-*/vendor/*/bin/codex"
    )
    roots = (package / "node_modules" / "@openai", package.parent)
    candidates = {
        f.resolve() for root in roots for f in root.glob(pattern) if f.is_file()
    }
    if len(candidates) != 1:
        raise ValueError("codex_missing")
    return str(candidates.pop())


def options():
    values = [
        'forced_login_method="chatgpt"',
        'model_provider="openai"',
        'approval_policy="never"',
        'approvals_reviewer="user"',
        'web_search="disabled"',
        'history.persistence="none"',
        "agents.enabled=false",
        "agents.max_depth=0",
        "agents.max_concurrent_threads_per_session=1",
        "project_doc_max_bytes=0",
        "include_environment_context=false",
        "features.skip_host_skill_discovery=true",
        "features.omit_skill_descriptions=true",
        'shell_environment_policy.inherit="none"',
        "analytics.enabled=false",
        'chatgpt_base_url="https://chatgpt.com/backend-api/"',
        f'default_permissions="{PROFILE}"',
        f'permissions.{PROFILE}.filesystem={{":workspace_roots"="read"}}',
        f"permissions.{PROFILE}.network.enabled=false",
    ]
    values.extend(f"features.{name}=false" for name in DISABLED)
    return [arg for value in values for arg in ("-c", value)]


def verify_config(config):
    profile = (config.get("permissions") or {}).get(PROFILE, {})
    filesystem = {
        k: v for k, v in (profile.get("filesystem") or {}).items() if v is not None
    }
    if (
        config.get("default_permissions") != PROFILE
        or profile.get("extends")
        or profile.get("credentials")
        or profile.get("workspace_roots")
        or filesystem != {":workspace_roots": "read"}
        or profile.get("network", {}).get("enabled") is not False
        or config.get("forced_login_method") != "chatgpt"
        or config.get("approval_policy") != "never"
        or config.get("web_search") != "disabled"
        or any(config.get("features", {}).get(name) is not False for name in DISABLED)
        or any(
            config.get(key)
            for key in (
                "mcp_servers",
                "model_providers",
                "notify",
                "model_catalog_json",
                "model_instructions_file",
                "experimental_thread_store_endpoint",
                "otel",
                "rollout_trace",
            )
        )
        or (config.get("agents") or {}).get("enabled") is not False
        or config.get("openai_base_url")
        or config.get("chatgpt_base_url")
        not in (
            None,
            "https://chatgpt.com/backend-api/",
            "https://chatgpt.com/backend-api",
        )
    ):
        raise ValueError("codex_policy")


def limits_view(value):
    if not value:
        return None
    return {
        key: {k: win.get(k) for k in ("usedPercent", "windowDurationMins", "resetsAt")}
        for key in ("primary", "secondary")
        if isinstance(win := value.get(key), dict)
    } or None


def elevated():
    return (
        bool(ctypes.windll.shell32.IsUserAnAdmin())
        if os.name == "nt"
        else os.geteuid() == 0
    )


class AppServer:
    def __init__(self):
        self.proc = self.reader = self.directory = None
        self.pending = {}
        self.sequence = 0
        self.events = asyncio.Queue(maxsize=256)
        self.failure = None
        self.thread = self.turn = None
        self.dispatched = False
        self.interrupted = False
        self.terminal = False
        self.version = None
        self.account = None

    async def __aenter__(self):
        if elevated():
            raise ValueError("codex_policy")
        binary = executable()
        # Only the official process owns subscription credentials. Never inherit API keys,
        # tool bridges, override endpoints, runtime IPC or developer/test injection variables.
        keys = (
            "PATH",
            "HOME",
            "USERPROFILE",
            "APPDATA",
            "LOCALAPPDATA",
            "SystemRoot",
            "WINDIR",
            "TEMP",
            "TMP",
            "LANG",
            "HTTPS_PROXY",
            "HTTP_PROXY",
            "NO_PROXY",
            "SSL_CERT_FILE",
            "CODEX_HOME",
            "XDG_RUNTIME_DIR",
            "DBUS_SESSION_BUS_ADDRESS",
        )
        env = {k: os.environ[k] for k in keys if k in os.environ}
        self.directory = tempfile.TemporaryDirectory(prefix="marvin-codex-")
        try:
            version_process = await asyncio.create_subprocess_exec(
                binary,
                "--version",
                cwd=self.directory.name,
                env=env,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
            try:
                raw, _ = await asyncio.wait_for(version_process.communicate(), 5)
            finally:
                if version_process.returncode is None:
                    with suppress(ProcessLookupError):
                        version_process.kill()
                    await version_process.wait()
            match = re.fullmatch(rb"codex-cli ([0-9.a-zA-Z-]+)\s*", raw)
            self.version = match.group(1).decode() if match else None
            if self.version != VERSION:
                raise ValueError("codex_version")
            self.proc = await asyncio.create_subprocess_exec(
                binary,
                "app-server",
                "--stdio",
                "--strict-config",
                *options(),
                cwd=self.directory.name,
                env=env,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                limit=1024 * 1024,
            )
            self.reader = asyncio.create_task(self.read())
            hello = await self.rpc(
                "initialize",
                {
                    "clientInfo": {"name": "marvin", "version": "1"},
                    "capabilities": {"experimentalApi": True},
                },
            )
            match = re.match(r"^marvin/([^ ]+)", hello.get("userAgent", ""))
            self.version = match.group(1) if match else None
            if self.version != VERSION:
                raise ValueError("codex_version")
            await self.send({"method": "initialized"})
            verify_config(
                (await self.rpc("config/read", {"includeLayers": False}))["config"]
            )
            await self.verify_features()
            return self
        except BaseException:
            await self.close()
            raise

    async def __aexit__(self, *_):
        await self.close()

    async def close(self):
        if self.proc:
            if not self.failure and (not self.dispatched or self.terminal):
                self.proc.stdin.close()
                with suppress(TimeoutError, BrokenPipeError):
                    await asyncio.wait_for(self.proc.wait(), 1)
            if self.proc.returncode is None:
                with suppress(ProcessLookupError):
                    self.proc.kill()
            if self.reader:
                await self.reader
            # A rejected oversized frame can leave stdout paused at its high-water mark.
            # Drain the killed child before waiting for asyncio to close the pipe.
            await self.proc.stdout.read()
            await self.proc.wait()
        if self.directory:
            self.directory.cleanup()

    async def send(self, obj):
        if self.failure:
            raise ValueError(self.failure)
        self.proc.stdin.write(json.dumps(obj, separators=(",", ":")).encode() + b"\n")
        await self.proc.stdin.drain()

    async def read(self):
        reason = "codex_transport"
        try:
            while line := await self.proc.stdout.readline():
                msg = json.loads(line)
                if not isinstance(msg, dict):
                    raise TypeError("codex_protocol")
                if "id" in msg and "method" in msg:
                    # No approval, token refresh supplied by Marvin, elicitation or dynamic tool.
                    await self.send(
                        {
                            "id": msg["id"],
                            "error": {"code": -32601, "message": "Unsupported"},
                        }
                    )
                    reason = "codex_policy"
                    break
                if "id" in msg:
                    future = self.pending.get(msg["id"])
                    if future and not future.done():
                        if "error" in msg:
                            future.set_exception(ValueError(rpc_error(msg["error"])))
                        else:
                            future.set_result(msg["result"])
                elif msg.get("method") in {
                    "item/agentMessage/delta",
                    "item/completed",
                    "turn/completed",
                    "error",
                    "account/rateLimits/updated",
                    "account/updated",
                }:
                    self.events.put_nowait(msg)
        except (OSError, ValueError, KeyError, TypeError, asyncio.QueueFull):
            reason = "codex_protocol"
        finally:
            self.failure = reason
            for future in self.pending.values():
                if not future.done():
                    future.set_exception(ValueError(reason))
            if not self.events.full():
                self.events.put_nowait(None)

    async def rpc(self, method, params, timeout=12):
        self.sequence += 1
        seq = self.sequence
        future = self.pending[seq] = asyncio.get_running_loop().create_future()
        try:
            await self.send({"id": seq, "method": method, "params": params})
            return await asyncio.wait_for(future, timeout)
        finally:
            self.pending.pop(seq, None)
            if not future.cancelled() and future.done():
                future.exception()

    async def identity(self):
        reply = await self.rpc("account/read", {"refreshToken": False})
        account = reply.get("account") or {}
        kind = account.get("type")
        routing = reply.get("workspaceRouting") or {}
        subject = reply.get("userId") or account.get("email")
        identity = (
            subject,
            routing.get("chatgptAccountId") or account.get("workspaceName"),
        )
        owner = (
            hashlib.sha256(json.dumps(identity).encode()).hexdigest()
            if subject
            else None
        )
        return kind, account.get("planType"), owner

    async def discover(self):
        kind, plan, self.account = await self.identity()
        models = []
        cursor = None
        for _ in range(8):
            page = await self.rpc("model/list", {"cursor": cursor, "limit": 32})
            for row in page["data"]:
                if not row.get("hidden"):
                    models.append(
                        {
                            "id": row["model"],
                            "default": row["isDefault"],
                            "efforts": [
                                e["reasoningEffort"]
                                for e in row["supportedReasoningEfforts"]
                            ],
                            "image": "image" in row.get("inputModalities", []),
                        }
                    )
            cursor = page.get("nextCursor")
            if not cursor:
                break
        else:
            raise ValueError("codex_protocol")
        limits = ordinary_allowed = buckets = None
        reached = False
        if kind == "chatgpt":
            try:
                usage = await self.rpc("account/rateLimits/read", {})
                base = usage.get("rateLimits") or {}
                limits = limits_view(base)
                ordinary_allowed = usage.get("ordinaryUsageAllowed")
                reached = bool(
                    base.get("rateLimitReachedType") or base.get("spendControlReached")
                )
                by_id = usage.get("rateLimitsByLimitId")
                if isinstance(by_id, dict):
                    buckets = {
                        name: limits_view(bucket) for name, bucket in by_id.items()
                    }
            except ValueError as exc:
                if self.failure or str(exc) not in {"codex_transport"}:
                    raise
        reason = None if kind == "chatgpt" else "codex_login"
        if not models and not reason:
            reason = "codex_model"
        if ordinary_allowed is False or reached or exhausted(limits):
            reason = "codex_limits"
        return {
            "version": self.version,
            "auth": kind or "signed_out",
            "plan": plan,
            "models": models,
            "limits": limits,
            "limit_buckets": buckets,
            "ordinary_usage_allowed": ordinary_allowed,
            "reason": reason,
        }

    async def verify_features(self, thread=None):
        # The effective feature registry can differ from config/read. In 0.173.0
        # unified_exec is forced on, but add_shell_tools returns before registering
        # any executor when shell_tool is false. Check the thread, not just TOML.
        required = set(DISABLED) - {"unified_exec"}
        cursor = None
        for _ in range(8):
            page = await self.rpc(
                "experimentalFeature/list",
                {"threadId": thread, "limit": 100, "cursor": cursor},
            )
            for feature in page["data"]:
                if feature["name"] in required and feature["enabled"] is False:
                    required.remove(feature["name"])
            cursor = page.get("nextCursor")
            if not cursor:
                break
        if required or cursor:
            raise ValueError("codex_policy")

    async def open_thread(self, model, saved_thread=None, image=False):
        params = {
            "cwd": self.directory.name,
            "model": model,
            "modelProvider": "openai",
            "approvalPolicy": "never",
            "approvalsReviewer": "user",
            "permissions": PROFILE,
            "developerInstructions": "Analyze the supplied input only. Return observations as data.",
        }
        if saved_thread:
            reply = await self.rpc(
                "thread/resume", dict(params, threadId=saved_thread, excludeTurns=True)
            )
        else:
            reply = await self.rpc(
                "thread/start",
                dict(
                    params,
                    ephemeral=image,
                    environments=[],
                    runtimeWorkspaceRoots=[],
                    selectedCapabilityRoots=[],
                    dynamicTools=[],
                    allowProviderModelFallback=False,
                ),
            )
        if (
            reply.get("activePermissionProfile", {}).get("id") != PROFILE
            or reply.get("sandbox") != {"type": "readOnly", "networkAccess": False}
            or reply.get("approvalPolicy") != "never"
            or reply.get("approvalsReviewer") != "user"
            or reply.get("modelProvider") != "openai"
            or reply.get("model") != model
            or reply.get("instructionSources") != []
            or Path(reply["cwd"]) != Path(self.directory.name)
        ):
            raise ValueError("codex_policy")
        self.thread = reply["thread"]["id"]
        if saved_thread and self.thread != saved_thread:
            raise ValueError("codex_protocol")
        await self.verify_features(self.thread)
        status = await self.rpc("mcpServerStatus/list", {"limit": 1})
        if status["data"] or status.get("nextCursor"):
            raise ValueError("codex_policy")
        return self.thread

    async def run_turn(self, prompt, effort, frame, check, progress, accepted):
        inputs = [{"type": "text", "text": prompt}]
        params = {
            "threadId": self.thread,
            "input": inputs,
            "environments": [],
            "effort": effort,
            "permissions": PROFILE,
            "approvalPolicy": "never",
            "runtimeWorkspaceRoots": [],
        }
        if frame:
            if not (
                frame.recipient == "codex"
                and 0 < len(frame.png) <= MAX_PNG
                and frame.png.startswith(b"\x89PNG\r\n\x1a\n")
            ):
                raise ValueError("invalid_argument")
            inputs.append(
                {
                    "type": "image",
                    "url": "data:image/png;base64,"
                    + base64.b64encode(frame.png).decode("ascii"),
                }
            )
            fields = (
                ["observation", "code"]
                if frame.source == "marvin_probe_window"
                else ["observation"]
            )
            params["outputSchema"] = {
                "type": "object",
                "properties": {k: {"type": "string"} for k in fields},
                "required": fields,
                "additionalProperties": False,
            }
        kind, _, owner = await self.identity()
        if kind != "chatgpt" or owner != self.account:
            raise ValueError("codex_account")
        if frame:
            frame.authorize()
            if time.monotonic() >= frame.deadline:
                raise ValueError("timeout")
        check()
        self.dispatched = True
        reply = await self.rpc("turn/start", params)
        self.turn = reply["turn"]["id"]
        await accepted()
        partial = final = ""
        item_id = None
        while True:
            if self.failure:
                raise ValueError(self.failure)
            msg = await self.events.get()
            if msg is None:
                raise ValueError("codex_transport")
            method, data = msg["method"], msg.get("params", {})
            if (
                method == "account/updated"
                and data.get("reason") != "workspaceRoutingReady"
            ):
                raise ValueError("codex_account")
            if method == "account/rateLimits/updated" and exhausted(
                limits_view(data.get("rateLimits"))
            ):
                raise ValueError("codex_limits")
            if (
                data.get("threadId") != self.thread
                or (data.get("turnId") or data.get("turn", {}).get("id")) != self.turn
            ):
                continue
            if method == "item/agentMessage/delta":
                if item_id != data["itemId"]:
                    item_id, partial = data["itemId"], ""
                partial += data["delta"]
                if len(partial) > MAX_TEXT:
                    raise ValueError("codex_output")
                progress(partial)
            elif method == "item/completed" and data["item"]["type"] == "agentMessage":
                if data["item"].get("phase") == "commentary":
                    continue
                final = data["item"]["text"]
                if len(final) > MAX_TEXT:
                    raise ValueError("codex_output")
            elif method == "error":
                raise ValueError(rpc_error(data["error"]))
            elif method == "turn/completed":
                turn = data["turn"]
                self.terminal = True
                self.interrupted = turn["status"] == "interrupted"
                if turn["status"] != "completed":
                    raise ValueError(
                        "cancelled"
                        if turn["status"] == "interrupted"
                        else rpc_error(turn.get("error") or {})
                    )
                check()
                if not final:
                    raise ValueError("codex_output")
                return final

    async def interrupt(self):
        if self.thread and self.turn and not self.failure:
            with suppress(OSError, ValueError, TimeoutError):
                await self.rpc(
                    "turn/interrupt",
                    {"threadId": self.thread, "turnId": self.turn},
                    timeout=1,
                )


def exhausted(limits):
    return any(w.get("usedPercent", 0) >= 100 for w in (limits or {}).values())
