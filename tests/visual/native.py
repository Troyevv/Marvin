"""Capture the real QQuickWindow through the same panel signals that IPC uses."""

from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QObject, QPointF, qInstallMessageHandler
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from control_center_capture import click, visual_item

from marvin.mcp.access import LocalAccess
from marvin.ui.panel import RuntimePanel


def counters():
    # The 61 observations in the approved Overview.jsx, including its final sample.
    series = []
    for i in range(61):
        series.append(
            dict(
                x=i / 60,
                cpu=round(
                    13
                    + 5 * math.sin(i / 3)
                    + 3 * math.sin(i * 1.7)
                    + 14 * (24 < i < 32)
                ),
                gpu=round(
                    37 + 9 * math.sin(i / 7) + 5 * math.cos(i / 2) + 16 * (43 < i < 50)
                ),
                ram=45 + 1.5 * math.sin(i / 11),
                vram=38 + 2 * math.sin(i / 8),
            )
        )
    final = dict(cpu=18, gpu=42, ram=45.625, vram=38.75)
    series[-1].update(final)
    return dict(
        **final,
        cpuName="AMD Ryzen 7 7800X3D",
        gpuName="NVIDIA RTX 4070 Ti SUPER",
        cpuTemp=54,
        gpuTemp=61,
        ramUsed=round(14.6 * 2**30),
        ramTotal=32 * 2**30,
        vramUsed=round(6.2 * 2**30),
        vramTotal=16 * 2**30,
        series=series,
    )


def capture(dest, size):
    issues = []

    def diagnostic(_, ctx, message):
        if (
            ".qml:" in message
            or "Binding loop" in message
            or "is not a type" in message
        ):
            issues.append(message)

    qInstallMessageHandler(diagnostic)
    app = QApplication([])
    with (
        tempfile.TemporaryDirectory() as root,
        patch.object(RuntimePanel, "tick", lambda self: None),
    ):
        p = RuntimePanel(Mock(), LocalAccess(), Path(root), Mock(), Mock(), "")

        def read(operation, fields=None, callback=None, **_):
            if operation in {"history", "task_list"} and callback:
                callback(dict(items=[], counts={}, next=0))

        p.request = read
        try:
            win = p.window
            p.preference("animations", False)
            w, h = map(int, size.split("x"))
            win.resize(w, h)
            assert (
                win.devicePixelRatio() == 1 and win.width() == w and win.height() == h
            )
            folder = dest / size
            out = folder / "qml"
            out.mkdir(exist_ok=True)
            source = json.loads(
                (folder / "observations.json").read_text(encoding="utf8")
            )
            modules = [
                dict(name=m, state="running", sections=source.get(m, {}))
                for m in ["system", "edgpt", "desktop"]
            ]
            modules[-1].update(source["desktop"])
            modules[1]["source_available"] = True
            counters_snapshot = counters()
            counters_snapshot["disks"] = source["system"]["disks"]["cards"]
            p.display(
                dict(
                    pid=1,
                    modules=modules,
                    mcp="listening",
                    jobs=[],
                    operation_activity=[],
                    counts={},
                    storage=source["storage"],
                    settings=dict(
                        tunnel_id="",
                        client_path="tunnel-client",
                        route=dict(mode="direct", host="127.0.0.1", port=1080),
                    ),
                    tunnel=dict(process="stopped", channel="unknown", proxy="direct"),
                )
            )
            p.update_metrics(counters_snapshot)
            geometry = {}

            def shot(name, anchor=None):
                scroll = visual_item(win, "pageScroll")
                scroll.setProperty("contentY", 0)
                QTest.qWait(80)
                if anchor:
                    target = visual_item(win, anchor)
                    top = target.mapToItem(scroll, QPointF(0, 0)).y() - 10
                    scroll.setProperty(
                        "contentY",
                        max(
                            0,
                            min(
                                top, scroll.property("contentHeight") - scroll.height()
                            ),
                        ),
                    )
                QTest.qWait(140)
                img = win.grabWindow()
                assert (
                    img.width() == w
                    and img.height() == h
                    and img.save(str(out / (name + ".png")))
                )
                entries = []

                def visit(item):
                    if not item.isVisible():
                        return
                    pos = item.mapToScene(QPointF(0, 0))
                    if item.metaObject().indexOfProperty("pad") >= 0:
                        entries.append(
                            dict(
                                key=item.objectName(),
                                x=round(pos.x()),
                                y=round(pos.y()),
                                width=round(item.width()),
                                height=round(item.height()),
                            )
                        )
                        return
                    for child in item.childItems():
                        visit(child)

                visit(win.contentItem())
                assert entries and not issues, (name, issues)
                geometry[name] = entries
                scroll.setProperty("contentY", 0)

            for page in ("overview", "modules", "tasks", "history"):
                win.go(page, "", 0)
                shot("catalog" if page == "modules" else page)
                if page == "overview":
                    shot("overview-disks", "overviewDisks")
            for name, count in [("system", 8), ("edgpt", 7), ("desktop", 0)]:
                win.go("modules", name, 0)
                QTest.qWait(80)
                for idx in range(count):
                    # Tabs can scroll at narrow sizes. Route changes must address the same TabBar.
                    tab = win.findChild(QObject, "moduleDetail")
                    tab.setProperty("tab", idx)
                    shot(f"{name}-{idx}")
                    if name == "system" and idx == 1:
                        shot("system-1-drives", "choose-drive-0")
                        shot("system-1-storage", "section-storage")
                        click(win, "choose-drive-1")
                        assert tab.property("drive") == "D:"
                        shot("system-1-d")
                        shot("system-1-d-storage", "section-storage")
                        click(win, "choose-drive-0")
                if count == 0:
                    shot(name)
            for idx in range(5):
                win.go("settings", "", idx)
                shot(f"settings-{idx}")
            win.go("overview", "", 0)
            QTest.qWait(100)
            scenarios = json.loads(
                Path(__file__).with_name("scenarios.json").read_text(encoding="utf8")
            )
            surfaces = json.loads((folder / "surfaces.json").read_text(encoding="utf8"))
            msg = scenarios["message"]
            p.setNumber("width", round(surfaces["answer"]["width"]))
            p.show_message(
                dict(
                    id=msg["id"],
                    title=msg["title"],
                    content_markdown=msg["body"],
                    persistent=True,
                )
            )
            QTest.qWait(180)
            assert p.overlay.grabWindow().save(str(out / "answer.png"))
            p.previewLongAnswer()
            p.show_message(
                dict(
                    title="Длинный ответ",
                    content_markdown=("1. Параметры выбранного монитора\n" * 100),
                    persistent=True,
                )
            )
            for percent in (20, 60, 90):
                p.setNumber("maxHeightPercent", percent)
                QTest.qWait(100)
                assert p.overlay.height() == round(h * percent / 100)
                assert p.overlay.grabWindow().save(str(out / f"height-{percent}.png"))
            p.closeAnswer("dismissed")
            spec = scenarios["plan"]
            plan = dict(
                operation_id=spec["id"],
                scope=spec["scope"],
                steps=spec["steps"],
                reversible=True,
                elevation=False,
                expires=2000000000,
                risk="user_registry",
            )
            for kind, decision in [
                (
                    "plan",
                    dict(
                        kind="plan",
                        state="awaiting_approval",
                        steps=["pending"] * 2,
                        digest="ab" * 32,
                        plan=plan,
                    ),
                ),
                ("capture", dict(kind="capture", requestId="visual-capture")),
            ]:
                p.set_dialog(decision)
                QTest.qWait(100)
                dw, dh = (round(surfaces[kind][k]) for k in ("width", "height"))
                p.consent.setPosition(0, 0)
                p.consent.resize(dw, dh)
                QTest.qWait(170)
                img = p.consent.grabWindow()
                assert (img.width(), img.height()) == (dw, dh), (
                    kind,
                    dw,
                    dh,
                    p.consent.geometry(),
                    img.size(),
                )
                assert img.save(str(out / (kind + ".png")))
                p.set_dialog({})
                assert not issues, issues
            (folder / "qml-geometry.json").write_text(
                json.dumps(geometry, ensure_ascii=False), encoding="utf8"
            )
        finally:
            p.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("--size", choices=["1272x890", "768x650"])
    args = parser.parse_args()
    if args.size:
        capture(args.directory, args.size)
    else:
        for size in ("1272x890", "768x650"):
            width, height = map(int, size.split("x"))
            with tempfile.TemporaryDirectory() as tmp:
                config = {
                    "screens": [
                        dict(
                            name="Primary",
                            x=0,
                            y=0,
                            width=width,
                            height=height,
                            logicalDpi=96,
                            logicalBaseDpi=96,
                            dpr=1,
                        )
                    ]
                }
                (Path(tmp) / "screen.json").write_text(
                    json.dumps(config), encoding="utf8"
                )
                subprocess.run(
                    [
                        sys.executable,
                        str(Path(__file__).resolve()),
                        str(args.directory.resolve()),
                        "--size",
                        size,
                    ],
                    cwd=tmp,
                    check=True,
                    env=os.environ
                    | {
                        "QT_QPA_PLATFORM": "offscreen:configfile=screen.json",
                        "QT_QUICK_BACKEND": "software",
                        "QT_SCALE_FACTOR": "1",
                    },
                )
