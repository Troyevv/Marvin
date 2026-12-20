"""Scripted JSONL peer for transport tests. No model or network calls."""

import base64
import json
import re
import subprocess
import sys
import time
import tomllib
from pathlib import Path

scenario, directory, *args = sys.argv[1:]
path = Path(directory)
if args == ["--version"]:
    print("codex-cli 0.173.0")
    sys.exit()

if scenario == "native-desktop":
    # App Server normally discards provider stderr. Only keep the assertion
    # location, never the request, pixels, exception message or tool result.
    def failure(exc, value, trace):
        while trace.tb_next:
            trace = trace.tb_next
        (path / "fixture-failure").write_text(f"{exc.__name__} line {trace.tb_lineno}")

    sys.excepthook = failure

assert args[:3] == ["app-server", "--stdio", "--strict-config"]
settings = dict(v.split("=", 1) for v in args[4::2])
policy = {}
for path_key, encoded in settings.items():
    table = policy
    *parents, key = path_key.split(".")
    for parent in parents:
        table = table.setdefault(parent, {})
    table[key] = tomllib.loads("value=" + encoded)["value"]
features = {
    k.removeprefix("features."): v == "true"
    for k, v in settings.items()
    if k.startswith("features.")
}
assert features["shell_tool"] is False and features["multi_agent_v2"] is False
thread = "fixture-isolated-thread"
turn = "fixture-turn"


def emit(msg):
    print(json.dumps(msg), flush=True)


def event(method, params):
    emit({"method": method, "params": params})


for line in sys.stdin:
    call = json.loads(line)
    if "method" not in call:
        assert call["error"]["code"] == -32601
        continue
    method, params = call["method"], call.get("params", {})
    if method == "initialized":
        continue
    result = {}
    if method == "initialize":
        if scenario == "bad_config":
            print("error loading config: private-canary", file=sys.stderr, flush=True)
            sys.exit(1)
        assert params["capabilities"]["experimentalApi"]
        result = {"userAgent": "marvin/0.173.0 (fixture)"}
    elif method == "windowsSandbox/readiness":
        assert "params" not in call
        result = {"status": "ready"}
    elif method == "config/read":
        result = {
            "config": {
                **policy,
                "permissions": {
                    "marvin_analysis": {
                        "filesystem": {":workspace_roots": "read"},
                        "network": {"enabled": False},
                    }
                },
                "default_permissions": "marvin_analysis",
                "forced_login_method": "chatgpt",
                "web_search": "disabled",
                "approval_policy": "never",
                "agents": {"enabled": False},
                "features": features,
            }
        }
        config = result["config"]
        if scenario == "unsafe_notify":
            config["notify"] = ["private-canary"]
        elif scenario == "unsafe_stop_hook":
            config["hooks"]["Stop"] = [{"command": "private-canary"}]
        elif scenario == "unsafe_exporter":
            config["otel"]["headers_helper"] = "private-canary"
        elif scenario == "unsafe_plugin":
            config["plugins"]["private-canary"] = {"enabled": True}
    elif method == "experimentalFeature/list":
        result = {
            "data": [
                {
                    "name": k,
                    "enabled": v or (scenario == "unsafe" and k == "shell_tool"),
                }
                for k, v in features.items()
            ]
        }
    elif method == "account/read":
        result = (
            {"account": None}
            if scenario == "logged_out"
            else {
                "account": {"type": "chatgpt", "planType": "pro"},
                "userId": "fixture-user",
            }
        )
    elif method == "model/list":
        result = {
            "data": [
                {
                    "model": "fixture-model",
                    "isDefault": True,
                    "inputModalities": ["text", "image"],
                    "supportedReasoningEfforts": [{"reasoningEffort": "low"}],
                }
            ]
        }
        if scenario in ("assistant", "assistant-wait", "native-desktop"):
            result["data"].append(dict(result["data"][0], model="fixture-sol", isDefault=False,
                supportedReasoningEfforts=[{"reasoningEffort": x} for x in ("high", "low")]))
        if (path / "visual-quota").exists():
            result["data"][0]["supportedReasoningEfforts"] = [
                {"reasoningEffort": level} for level in ("low", "medium", "high")
            ]
    elif method == "account/rateLimits/read":
        result = {
            "rateLimits": {
                "primary": {"usedPercent": 100 if scenario == "quota" else 12}
            }
        }
        if (path / "visual-quota").exists():
            instant = int(time.time())
            result["rateLimits"]["primary"].update(
                windowDurationMins=300, resetsAt=instant + 7200
            )
            result["rateLimits"]["secondary"] = {
                "usedPercent": 38,
                "windowDurationMins": 10080,
                "resetsAt": instant + 345600,
            }
    elif method == "mcpServerStatus/list":
        result = {"data": []}
    elif method in {"thread/start", "thread/resume"}:
        assert (
            params["permissions"] == "marvin_analysis"
            and params["approvalPolicy"] == "never"
        )
        if method == "thread/start":
            if type(params["ephemeral"]) is not bool or scenario == "bad-thread-params":
                emit({"id": call["id"], "error": {"code": -32600, "message": "fixture-private-data"}})
                continue
            assert params["environments"] == []
            tools = {t["name"]: t for t in params["dynamicTools"]}
            if tools:
                assert scenario in ("assistant", "native-desktop") and params["ephemeral"]
                assert all(t["type"] == "function" for t in tools.values())
                assert set(tools) == {"gaming_list_views", "gaming_query_view",
                                      "gaming_get_source_status", "gaming_get_overview"}
        else:
            assert params["threadId"] == thread and params["excludeTurns"]
        result = {
            "thread": {"id": thread},
            "activePermissionProfile": {"id": "marvin_analysis"},
            "model": params["model"] if params["model"] == "fixture-sol" else "fixture-model",
            "modelProvider": "openai",
            "cwd": params["cwd"],
            "sandbox": {"type": "readOnly", "networkAccess": False},
            "approvalsReviewer": "user",
            "instructionSources": [],
            "approvalPolicy": "never",
        }
    elif method == "turn/start":
        assert params["threadId"] == thread and params["environments"] == []
        with (path / "dispatch-count").open("ab") as count:
            count.write(b"1")
        emit({"id": call["id"], "result": {"turn": {"id": turn}}})
        address = {"threadId": thread, "turnId": turn}
        if scenario == "crash":
            sys.exit(1)
        if scenario == "approval":
            emit(
                {
                    "id": 999,
                    "method": "item/commandExecution/requestApproval",
                    "params": {},
                }
            )
            continue
        answer = "fixture answer"
        partial = "partial"
        if scenario == "visual-stream":
            partial = "Оба текста называют получателя изображения и требуют согласия на передачу."
            answer = (
                partial
                + "\n\nВо втором тексте указан формат PNG. Это позволяет понять, какой именно файл будет отправлен."
            )
        event("item/agentMessage/delta", dict(address, itemId="msg", delta=partial))
        if scenario == "wait":
            continue
        if scenario == "visual-stream":
            deadline = time.monotonic() + 5
            while not (path / "finish-stream").exists():
                if time.monotonic() >= deadline:
                    raise TimeoutError(
                        "capture did not acknowledge the partial response"
                    )
                time.sleep(0.02)
        if len(params["input"]) == 2:
            image = params["input"][1]
            assert image["type"] == "image"
            # App Server 0.173 sends the entire image back in both notifications.
            for method in ("item/started", "item/completed"):
                event(method, dict(address, item={"type": "userMessage", "id": "echo",
                                                 "content": params["input"]}))
            data = base64.b64decode(
                image["url"].removeprefix("data:image/png;base64,"), validate=True
            )
            if scenario != "native-desktop":
                assert data == (path / "expected.png").read_bytes()
            assert "probe_code" not in line and "localImage" not in line
            # Pixel-derived code from a synthetic 6x1 PNG; no OCR/model claim.
            from PySide6.QtGui import QImage

            bitmap = QImage.fromData(data, "PNG")
            code = "".join(format(bitmap.pixelColor(x, 0).red(), "X") for x in range(6))
            if scenario == "native-desktop":
                from desktop_marker import decode
                rgb = bitmap.convertToFormat(QImage.Format.Format_RGB888)
                code = decode(bytes(rgb.constBits()), rgb.width(), rgb.height(), rgb.bytesPerLine())
            if scenario == "ocr":
                read = subprocess.run(
                    ["tesseract", "stdin", "stdout", "--psm", "6"],
                    input=data,
                    capture_output=True,
                    check=True,
                    timeout=4,
                )
                match = re.search(r"\b[0-9A-F]{6}\b", read.stdout.decode().upper())
                code = match.group() if match else "unreadable"
            assert code not in params["input"][0]["text"]
            answer = json.dumps(
                {
                    "code": code if scenario != "wrong" else "incorrect",
                    "observation": "OCR of the Qt probe"
                    if scenario == "ocr"
                    else "six pixels",
                }
            )
            if "outputSchema" not in params:
                assert params["effort"] == "low"
                if scenario != "native-desktop":
                    (path / "assistant-input").write_text(params["input"][0]["text"], encoding="utf-8")
                prompt = params["input"][0]["text"]
                if "урожай" in prompt:
                    info = json.loads(prompt.split("\n")[1])["game"]
                    assert "corn" not in prompt and info["views"] == ["harvest"]
                    assert "gaming_query_view" in tools and "gaming_query_view" in info["tools"]
                    emit({"id": 920, "method": "item/tool/call", "params": dict(address,
                        tool="gaming_query_view", callId="harvest", arguments={
                            "source_id":info["source_id"], "snapshot_id":info["snapshot_id"],
                            "view_id":"harvest", "limit":1})})
                    receipt = json.loads(next(sys.stdin))
                    assert receipt["id"] == 920 and receipt["result"]["success"]
                    page = json.loads(receipt["result"]["contentItems"][0]["text"])
                    cells = page["data"]["items"][0]["cells"]
                    value = next(c["value"] for c in cells if c["field_id"] == "yield")
                    code += " / " + str(int(value))
                answer = code
                if "урожай" in prompt or "marker 1" in prompt:
                    assert "```marvin" in prompt
                    rich = {"version": 1, "blocks": [{"type": "metrics", "items": [
                        {"label": "Урожай", "value": int(value) if "урожай" in prompt else 42}]}]}
                    answer += "\n```marvin\n" + json.dumps(rich) + "\n```"
                event("item/started", dict(address, item={"type":"agentMessage", "id":"msg", "phase":"final_answer"}))
                event("item/agentMessage/delta", dict(address, itemId="msg", delta=code))
                if answer != code:
                    event("item/agentMessage/delta", dict(address, itemId="msg", delta=answer[len(code):]))
                if scenario == "assistant-wait":
                    continue
            elif set(params["outputSchema"]["required"]) == {"observation"}:
                observation = code if scenario == "native-desktop" else "single permitted frame"
                answer = json.dumps({"observation": observation})
        event(
            "item/completed",
            dict(address, item={"id": "msg", "type": "agentMessage", "text": answer}),
        )
        event(
            "turn/completed",
            {"threadId": thread, "turn": {"id": turn, "status": "completed"}},
        )
        continue
    elif method == "turn/interrupt":
        (path / "interrupt").touch()
        event(
            "turn/completed",
            {"threadId": thread, "turn": {"id": turn, "status": "interrupted"}},
        )
    else:
        raise AssertionError(method)
    emit({"id": call["id"], "result": result})
