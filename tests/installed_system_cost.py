"""Measure the installed runtime and Qt client on a disposable Windows host."""

import json
import os
from pathlib import Path
import sys
import time
import traceback
from unittest.mock import patch

import psutil
from PySide6.QtCore import QEventLoop, QPointF, QTimer
from PySide6.QtWidgets import QApplication
from marvin.core import ipc
from marvin.ui.panel import RuntimePanel

sys.path.append(str(Path(__file__).resolve().parent))
import installed_module_audit as audit
from control_center_capture import click, visual_item


def wait_ms(ms):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def until(check, description, timeout=90):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if result := check():
            return result
        wait_ms(250)
    raise AssertionError(description)


def snapshot(processes, profile):
    cpu = reads = writes = rss = 0
    for process in processes:
        with process.oneshot():
            counter = process.cpu_times()
            io = process.io_counters()
            cpu += counter.user + counter.system
            rss += process.memory_info().rss
            reads += io.read_bytes
            writes += io.write_bytes
    sizes = {p.name: p.stat().st_size for p in profile.glob("*.sqlite*") if p.is_file()}
    return dict(cpu=cpu, rss=rss, reads=reads, writes=writes, database=sizes)


def operate(channel, access, profile, focus, shutdown, token, opened=None):
    app = QApplication([])
    panel = RuntimePanel(channel, access, profile, focus, shutdown, token, opened)
    w = panel.window
    out = Path(os.environ["MARVIN_AUDIT_OUTPUT"])
    proof = {}
    folder = Path.cwd().resolve()  # Real source tree on the runner. No owner profile.

    def system():
        return next(
            (m for m in panel.snapshot.get("modules", []) if m["name"] == "system"), {}
        )

    def variant(item, key):
        value = item.property(key)
        return value.toVariant() if hasattr(value, "toVariant") else value

    try:
        until(lambda: system().get("state") == "running", "startup")
        processes = [psutil.Process(panel.snapshot["pid"]), psutil.Process()]

        def phase(name, action):
            before = snapshot(processes, profile)
            start = time.perf_counter()
            result = action()
            elapsed = time.perf_counter() - start
            after = snapshot(processes, profile)
            proof[name] = dict(
                seconds=elapsed,
                cpu_seconds=after["cpu"] - before["cpu"],
                rss_before=before["rss"],
                rss_after=after["rss"],
                read_bytes=after["reads"] - before["reads"],
                write_bytes=after["writes"] - before["writes"],
                db_before=before["database"],
                db_after=after["database"],
            )
            (out / "measurements.json").write_text(json.dumps(proof, indent=2))
            return result

        w.hide()
        panel.module("system", False)
        until(lambda: system().get("state") == "stopped", "System did not stop")
        phase("hidden_system_off", lambda: wait_ms(30000))
        panel.module("system", True)
        until(lambda: system().get("state") == "running", "System did not restart")
        for grant in (
            "jobs",
            "system_inventory",
            "system_network",
            "system_file_metadata",
            "system_app_inventory",
        ):
            panel.grantPolicy(grant, "session")
        wait_ms(5000)
        phase("hidden_monitor", lambda: wait_ms(70000))

        def index_tree():
            ipc.request(profile, "file_folder", path=str(folder), panel_token=token)
            scopes = until(lambda: system().get("file_scopes"), "Granted scope missing")
            scope = next(s["id"] for s in scopes if Path(s["path"]) == folder)

            def read():
                r = ipc.request(
                    profile, "file_index", scope_id=scope, panel_token=token
                )
                if r.get("error"):
                    raise AssertionError(r["error"])
                return r if r.get("state") == "ready" else None

            return until(read, "Index did not complete", 150)

        report = phase("background_index", index_tree)
        assert report["latest"]["used"] and report["files"] and report["folders"]
        proof["index"] = {k: report[k] for k in ("processed", "skipped", "mechanism")}
        w.showNormal()
        w.setMaximumWidth(4096)
        w.setMaximumHeight(2160)
        w.resize(1920, 1080)
        w.go("modules", "system", 0)
        wait_ms(350)
        click(w, "tab-2")
        life = visual_item(w, "lifecyclePage")
        until(lambda: variant(life, "page").get("items"), "Empty process page")
        phase("open_processes", lambda: wait_ms(35000))
        click(w, "tab-1")
        detail = visual_item(w, "moduleDetail")
        detail.setProperty("selectedDisk", folder.anchor)
        for theme in ("marvin", "covas"):
            panel.preference("assistant", theme)
            wait_ms(750)
            view = visual_item(w, "fileIndexAnalytics")
            until(lambda: variant(view, "result").get("latest"), "Index not displayed")
            current = variant(view, "result")
            counts = {
                k: int("".join(visual_item(w, k).property("value").split()))
                for k in ("indexFiles", "indexFolders")
            }
            assert counts["indexFolders"] == current["directory_count"] > 0
            assert (
                counts["indexFiles"]
                == sum(row["count"] for row in current["categories"])
                > 0
            )
            proof["index"].update(
                files=counts["indexFiles"], directories=counts["indexFolders"]
            )
            for width, height, suffix in ((1920, 1080, ""), (470, 350, "-compact")):
                w.resize(width, height)
                wait_ms(350)
                scroll = visual_item(w, "pageScroll")
                scroll.setProperty(
                    "contentY",
                    min(
                        max(0, scroll.property("contentHeight") - scroll.height()),
                        max(
                            0,
                            scroll.property("contentY")
                            + view.mapToScene(QPointF()).y()
                            - (52 if suffix else 85),
                        ),
                    ),
                )
                wait_ms(300)
                assert w.grabWindow().save(
                    str(out / (theme + "-index" + suffix + ".png"))
                )
            w.resize(1920, 1080)
        (out / "verified.json").write_text(json.dumps(proof, indent=2))
    except Exception:
        (out / "failure.txt").write_text(traceback.format_exc(), encoding="utf-8")
    finally:
        panel.quitRuntime()
        wait_ms(750)
        panel.close()
        assert app


if __name__ == "__main__":
    with patch.object(audit, "operate", operate):
        audit.main()
