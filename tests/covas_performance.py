"""Paired measurements of the real Qt panel with an explicit synthetic flight.

Example (the baseline checkout must already exist):
    python tests/covas_performance.py --baseline ../marvin-baseline --output out/perf

Each revision/profile runs in its own process with the same interpreter and Qt
backend. Runtime IPC/collectors are deliberately absent: this measures the native
UI process, not Elite FPS, GPU load, installed startup, or the whole runtime.
"""

from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import statistics
import subprocess
import sys
import time


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seconds", type=float, default=12)
    parser.add_argument("--profile", choices=("marvin", "covas", "both"), default="both")
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--label", choices=("baseline", "current"), default="current")
    args = parser.parse_args()
    if not 1 <= args.seconds <= 60:
        parser.error("--seconds must be between 1 and 60")
    args.root = args.root.resolve()
    args.output = args.output.resolve()
    if args.baseline:
        args.baseline = args.baseline.resolve()
    return args


def percentile(values, fraction):
    return round(sorted(values)[max(0, math.ceil(len(values) * fraction) - 1)], 3) if values else None


def revision(root):
    def git(*args):
        result = subprocess.run(["git", "-C", str(root), *args], check=True, text=True,
                                capture_output=True)
        return result.stdout.strip()

    return {"commit": git("rev-parse", "HEAD"),
            "dirty": bool(git("status", "--porcelain", "--untracked-files=no"))}


def fixture():
    # Use the collector/projection fixture from the selected revision. The UI is
    # given its actual local read result, rather than a decorative mock screen.
    from test_edgpt_cockpit import Flight

    flight = Flight("runTest")
    flight.setUp()
    try:
        stops = [
            {"StarSystem": "A" if i == 0 else f"Test system {i}", "SystemAddress": i + 1,
             "StarClass": "K" if i % 2 else "M", "StarPos": [i * 3, (i % 4) * 2, i / 2]}
            for i in range(16)
        ]
        flight.append(("NavRoute", {"Route": stops}),
                      ("FSDJump", {**stops[1], "JumpDist": 3.64, "FuelLevel": 12.3}))
        return flight.page(dashboard=True)
    finally:
        flight.doCleanups()


def worker(args):
    # Delay all application/Qt imports until the requested source tree is first.
    sys.path[:0] = [str(args.root / "src"), str(args.root / "tests")]
    import platform
    import tempfile
    from contextlib import nullcontext
    from types import SimpleNamespace
    from unittest.mock import Mock, patch

    import psutil
    import PySide6
    from PySide6.QtCore import QEventLoop, QPointF, QTimer, Qt, qVersion
    from PySide6.QtQuick import QQuickWindow
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from marvin.mcp.access import LocalAccess
    from marvin.ui import panel as panel_module
    from marvin.ui.panel import RuntimePanel

    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    process = psutil.Process()
    cpu_count = psutil.cpu_count() or 1

    class FixtureDesktop:
        # Inject only the external foreground/geometry observation. Host state,
        # layout, show/hide and QML rendering use the actual product pipeline.
        enabled = False
        foreground_id = 0

        def __init__(self):
            screen = app.primaryScreen()
            area = screen.availableGeometry()
            self.target = SimpleNamespace(hwnd=1, identity=(1, 1, 1), screen=screen,
                                          area=area, physical=(area.x(), area.y(), area.right(), area.bottom()))

        def foreground(self):
            return self.foreground_id if self.enabled else 0

        def same_process(self, target):
            return self.enabled and target.identity == self.target.identity

        def game(self, hwnd=None):
            return self.target if self.enabled and (hwnd or self.foreground_id) == self.target.hwnd else None

        def restore(self, target, command):
            if target and target.identity == self.target.identity and self.foreground_id == int(command.winId()):
                self.foreground_id = self.target.hwnd
                return True
            return False

    desktop = FixtureDesktop()
    flight_host = getattr(panel_module, "FlightHost", None)

    def fixture_host(panel):
        host = flight_host(panel, desktop=desktop)
        # This worker measures the Qt shell, not OS hotkey registration. Match
        # a successful external registration so the passive hint has the normal
        # text/geometry. Do not replace sync, layout, opening or rendering.
        host.active_hotkey = host.hotkey_value = panel.prefs.gameplayHotkey
        host.hotkey_error = ""
        host._settings_hotkey = panel.prefs.gameplayHotkey
        return host

    host_fixture = patch.object(panel_module, "FlightHost", fixture_host) if flight_host else nullcontext()
    result = {
        "schema_version": 2,
        "label": args.label,
        "profile": args.profile,
        "source": revision(args.root),
        "platform": platform.platform(),
        "python": platform.python_version(),
        "qt": qVersion(),
        "pyside": PySide6.__version__,
        "qt_platform": app.platformName(),
        "logical_cpus": cpu_count,
        "interval_seconds_requested": args.seconds,
        "scope": "Actual RuntimePanel/QML; synthetic EDGPT collector/projection; UI process only",
        "external_observations": {
            "foreground_and_geometry": "injected game window observation" if flight_host else "legacy notification",
            "hotkey_registration": "injected successful Ctrl+F10 registration; no WM_HOTKEY delivery" if flight_host else "not applicable",
        },
        "limitations": [
            "Runtime IPC, collectors and network are not part of the measured UI process.",
            "Explicit-open latency starts at the product handler; physical Windows input is a separate test.",
            "Qt mouse-release latency uses QTest delivery to the real product control, not a hardware mouse.",
            "The new hotkey-only journey has no Qt mouse opening sample; actual RegisterHotKey is measured separately by cockpit_windows.py.",
            "HUD foreground, geometry and successful hotkey registration are injected observations; native Win32 input is tested separately.",
            "GPU utilization, Elite FPS/frame time and installed process startup are not measured.",
            "Short sampling interval does not establish the five-minute idle CPU acceptance budget.",
        ],
        "screens": [{"name": s.name(), "width": s.geometry().width(),
                     "height": s.geometry().height(), "dpr": s.devicePixelRatio()}
                    for s in app.screens()],
        "cases": {},
    }

    def wait(milliseconds):
        loop = QEventLoop()
        timer = QTimer()
        timer.setSingleShot(True)
        timer.setTimerType(Qt.TimerType.PreciseTimer)
        timer.timeout.connect(loop.quit)
        timer.start(round(milliseconds))
        loop.exec()

    with (tempfile.TemporaryDirectory(prefix="marvin-covas-perf-") as directory,
          patch.object(RuntimePanel, "tick", lambda self: None),
          patch.object(RuntimePanel, "request", lambda self, *a, **kw: None),
          host_fixture):
        profile = Path(directory)
        (profile / "appearance.json").write_text(json.dumps({
            "version": 1, "assistant": args.profile, "sound": False,
            "animations": True, "startHidden": True,
        }), encoding="utf-8")
        started = time.perf_counter()
        panel = RuntimePanel(Mock(), LocalAccess(), profile, Mock(), Mock(), "")
        constructed = time.perf_counter()
        if getattr(panel, "flight_host", None) is not None:
            command_window = panel.flight_host.command
            command_window.visibleChanged.connect(
                lambda: setattr(desktop, "foreground_id", int(command_window.winId()))
                if command_window.isVisible() and desktop.enabled else None)
        frames = {}
        callbacks = []
        windows = [window for window in app.allWindows() if isinstance(window, QQuickWindow)]
        for index, window in enumerate(windows):
            key = window.objectName() or f"window-{index}"
            frames[key] = []

            def swapped(k=key):
                frames[k].append(time.perf_counter())

            window.frameSwapped.connect(swapped, Qt.ConnectionType.QueuedConnection)
            callbacks.append((window, swapped))

        def open_frame(window, action, origin=None):
            at = time.perf_counter() if origin is None else origin
            observed = []
            loop = QEventLoop()
            deadline = QTimer()
            deadline.setSingleShot(True)
            deadline.timeout.connect(loop.quit)

            def first():
                if not observed:
                    observed.append((time.perf_counter() - at) * 1000)
                loop.quit()

            window.frameSwapped.connect(first, Qt.ConnectionType.QueuedConnection)
            try:
                action()
                window.requestUpdate()
                deadline.start(5000)
                loop.exec()
            finally:
                window.frameSwapped.disconnect(first)
            if not observed:
                raise RuntimeError(f"No observed frame for {window.objectName()}")
            return round(observed[0], 3)

        def hide_all():
            desktop.enabled = False
            desktop.foreground_id = 0
            for window in windows:
                window.hide()
            wait(250)

        def item_named(window, name):
            def walk(item):
                if item.objectName() == name and item.isVisible():
                    return item
                for child in item.childItems():
                    result = walk(child)
                    if result is not None:
                        return result

            item = walk(window.contentItem())
            if item is None:
                raise AssertionError(f"Visible product control missing: {name}")
            return item

        def click_position(item):
            center = QPointF(item.width() / 2, item.height() / 2)
            parent = item.parentItem()
            while parent is not None:
                if parent.clip() and parent.metaObject().indexOfProperty("contentY") >= 0:
                    local = item.mapToItem(parent, center)
                    for axis, point, span, extent in (
                        ("contentX", local.x(), parent.width(), "contentWidth"),
                        ("contentY", local.y(), parent.height(), "contentHeight"),
                    ):
                        if not 0 <= point < span:
                            end = max(0, parent.property(extent) - span)
                            parent.setProperty(axis, min(end, max(0, parent.property(axis) + point - span / 2)))
                parent = parent.parentItem()
            return item.mapToScene(center).toPoint()

        def measure(case, window=None):
            # Settle one-shot reveal motion before measuring the stable surface.
            wait(700)
            if window and (not window.isVisible() or not window.isExposed()):
                raise AssertionError(f"Measured surface is hidden before {case}")
            cuts = {k: len(v) for k, v in frames.items()}
            rss = [process.memory_info().rss]
            sampler = QTimer()
            sampler.timeout.connect(lambda: rss.append(process.memory_info().rss))
            sampler.start(250)
            wall, cpu = time.perf_counter(), time.process_time()
            wait(args.seconds * 1000)
            cpu_seconds = time.process_time() - cpu
            seconds = time.perf_counter() - wall
            sampler.stop()
            if window and (not window.isVisible() or not window.isExposed()):
                raise AssertionError(f"Measured surface became hidden during {case}")
            per_window = {key: len(values) - cuts[key] for key, values in frames.items()}
            gaps = [1000 * (b - a) for key, values in frames.items()
                    for a, b in zip(values[cuts[key]:], values[cuts[key] + 1:])]
            entry = {
                "wall_seconds": round(seconds, 3),
                "cpu_seconds": round(cpu_seconds, 6),
                "cpu_one_core_percent": round(cpu_seconds / seconds * 100, 3),
                "cpu_machine_percent": round(cpu_seconds / seconds / cpu_count * 100, 4),
                "rss_start_mib": round(rss[0] / 2**20, 2),
                "rss_peak_mib": round(max(rss) / 2**20, 2),
                "rss_end_mib": round(process.memory_info().rss / 2**20, 2),
                "frame_swaps": per_window,
                "frame_gap_p95_ms": percentile(gaps, .95),
                "frame_gap_max_ms": round(max(gaps), 3) if gaps else None,
            }
            if window:
                entry["window"] = {"width": window.width(), "height": window.height(),
                                   "dpr": window.devicePixelRatio(), "exposed": window.isExposed()}
            result["cases"][case] = entry

        try:
            result["cold_panel_construct_ms"] = round((constructed - started) * 1000, 3)
            result["cold_panel_first_observed_frame_ms"] = open_frame(panel.window, panel.window.show, started)
            result["graphics_api"] = str(panel.window.rendererInterface().graphicsApi())
            wait(1600)
            panel.window.finishStartup()
            snapshot = fixture()
            panel.display({"modules": [{"name": "edgpt", "state": "running", "collecting": True},
                                       {"name": "dot", "state": "stopped"},
                                       {"name": "codex", "state": "stopped"}]})
            panel.gameplay.dashboard = snapshot["dashboard"]
            panel.gameplayChanged.emit()
            modern = hasattr(panel, "flight_host") and panel.flight_host is not None
            result["surface"] = "native_hud_command" if modern else "legacy_notice_tracker"
            hide_all()
            measure("hidden_idle")

            if modern:
                # Issue 115 starts the contextual deadline on admission.
                # Deliver after the idle interval to both revisions.
                snapshot = fixture()
                panel.flight.accept(snapshot["flight"])
                panel.flight_host.publish()
                hud = panel.flight_host.hud

                def show_hud():
                    desktop.enabled = True
                    desktop.foreground_id = desktop.target.hwnd
                    panel.flight_host.sync()
            else:
                hud = panel.notification

                def show_hud():
                    hud.presentGame(snapshot["dashboard"]["route"], round((args.seconds + 10) * 1000))
                    panel.place_overlay()
            result["hud_explicit_open_to_frame_ms"] = open_frame(hud, show_hud)
            measure("stable_hud", hud)
            hide_all()

            command = panel.flight_host.command if modern else panel.window

            def show_command():
                if modern:
                    desktop.enabled = True
                    desktop.foreground_id = desktop.target.hwnd
                    panel.flight_host.sync()
                    panel.flight_host.open(section="navigation", from_game=True)
                else:
                    panel.window.go("modules", "edgpt", 7)
                    panel.window.show()
                    item_named(panel.window, "moduleDetail").setProperty("tab", 7)
                    panel.window.requestActivate()

            openings = []
            for index in range(6):
                elapsed = open_frame(command, show_command)
                if index:
                    openings.append(elapsed)
                else:
                    result["cold_details_open_to_frame_ms"] = elapsed
                wait(250)
                if modern:
                    panel.flight_host.close_command(keyboard=True)
                else:
                    panel.window.hide()
                wait(120)
            result["details_open"] = {
                "entrypoint": "FlightHost.open" if modern else "ModuleDetail.tab = 7 (Полёт)",
                "measure": "explicit product handler to first observed frame; not physical input",
                "samples_ms": openings,
                "p50_ms": round(statistics.median(openings), 3),
                "p95_ms": percentile(openings, .95),
            }
            open_frame(command, show_command)
            measure("stable_details", command)
            if modern:
                panel.flight_host.close_command(keyboard=True)
            hide_all()
            releases = []
            # The approved journey no longer has a clickable Command entry.
            # Preserve the old mouse baseline without substituting a QTest key
            # event for the Windows RegisterHotKey/WM_HOTKEY path.
            for _ in range(0 if modern else 5):
                panel.window.go("modules", "edgpt", 7)
                panel.window.show()
                item_named(panel.window, "moduleDetail").setProperty("tab", 0)
                wait(250)
                control = item_named(panel.window, "tab-7")
                if not control.isEnabled():
                    raise AssertionError("Product entry control is disabled")
                position = click_position(control)
                QTest.mousePress(panel.window, Qt.MouseButton.LeftButton,
                                 Qt.KeyboardModifier.NoModifier, position)
                # Render the held state before timing release -> resulting page.
                wait(80)
                releases.append(open_frame(command, lambda: QTest.mouseRelease(
                    panel.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, position)))
                item_named(panel.window, "gameplayPage")
                wait(120)
            result["qt_input_open"] = None if modern else {
                "control": "ModuleDetail tab-7",
                "measure": "QTest mouse release to first observed result frame",
                "samples_ms": releases,
                "p50_ms": round(statistics.median(releases), 3),
                "p95_ms": percentile(releases, .95),
            }
            result["input_comparison"] = "Both versions measure FlightHost.open. Native hotkey latency is measured separately."
            hide_all()
            measure("hidden_after_close")
        finally:
            for window, callback in callbacks:
                window.frameSwapped.disconnect(callback)
            panel.close()
            app.processEvents()
    args.output.mkdir(parents=True, exist_ok=True)
    destination = args.output / f"{args.label}-{args.profile}.json"
    destination.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"result": str(destination), "surface": result["surface"],
                      "details_p95_ms": result["details_open"]["p95_ms"]}), flush=True)


def summary(results, paired):
    lines = ["# Измерения оболочки COVAS", "",
             "Измерен настоящий RuntimePanel/QML с синтетической телеметрией EDGPT. "
             "Каждая ревизия и тема запускаются в отдельном процессе с одним интерпретатором и backend Qt.", ""]
    for key, result in results.items():
        source = result["source"]
        lines.append(f"- **{key}**: `{source['commit']}`{'; есть незакоммиченные изменения' if source['dirty'] else ''}; "
                     f"{result['platform']}; Qt {result['qt']}; {result['qt_platform']}/{result['graphics_api']}; "
                     f"{result['logical_cpus']} логических CPU; по {result['interval_seconds_requested']:g} с на состояние.")
    lines.extend(["", "CPU нормирован на все логические процессоры: время CPU / время наблюдения / число CPU. "
                  "В JSON также сохранён процент одного ядра. RSS — память процесса. "
                  "Ноль frameSwapped у неподвижного окна означает отсутствие лишних перерисовок, а не нулевой FPS.", ""])
    labels = {"hidden_idle": "Скрыто после загрузки", "stable_hud": "HUD без изменений",
              "stable_details": "Command без изменений", "hidden_after_close": "Скрыто после открытия и закрытия"}
    for profile, pair in paired.items():
        before, after = results[f"baseline-{profile}"], results[f"current-{profile}"]
        lines.extend([f"## Тема {profile}", "",
                      "| Измерение | База | Текущая | Разница |", "| --- | ---: | ---: | ---: |"])
        for label, field in (("Создание RuntimePanel, мс", "cold_panel_construct_ms"),
                             ("Первый кадр панели от начала создания, мс", "cold_panel_first_observed_frame_ms"),
                             ("Первое открытие подробного окна, мс", "cold_details_open_to_frame_ms")):
            lines.append(f"| {label} | {before[field]:.3f} | {after[field]:.3f} | {after[field] - before[field]:+.3f} |")
        for label, field in (("Обработчик → первый кадр, p95 мс", "details_open"),):
            a, b = before[field]["p95_ms"], after[field]["p95_ms"]
            lines.append(f"| {label} | {a:.3f} | {b:.3f} | {b - a:+.3f} |")
        mouse_before, mouse_after = before.get("qt_input_open"), after.get("qt_input_open")
        if mouse_before and mouse_after:
            a, b = mouse_before["p95_ms"], mouse_after["p95_ms"]
            lines.append(f"| QTest release → первый кадр, p95 мс | {a:.3f} | {b:.3f} | {b - a:+.3f} |")
        elif mouse_before:
            lines.append(f"| Прежний QTest mouse release → первый кадр, p95 мс | {mouse_before['p95_ms']:.3f} | — | — |")
        lines.extend(["", "Пять повторных открытий; p95 рассчитан методом ближайшего ранга "
                      "(при пяти наблюдениях это максимальное значение). Первое открытие вынесено отдельно. "
                      "Новый Command открывается горячей клавишей: реальный RegisterHotKey измеряется отдельно "
                      "в cockpit_windows.py. Его задержка не вычитается из старого измерения мыши.", "",
                      "| Состояние | CPU %, база → текущая | RSS peak MiB, база → текущая | Кадров, база → текущая |",
                      "| --- | ---: | ---: | ---: |"])
        for state, label in labels.items():
            a, b = before["cases"][state], after["cases"][state]
            lines.append(f"| {label} | {a['cpu_machine_percent']:.4f} → {b['cpu_machine_percent']:.4f} | "
                         f"{a['rss_peak_mib']:.2f} → {b['rss_peak_mib']:.2f} | "
                         f"{sum(a['frame_swaps'].values())} → {sum(b['frame_swaps'].values())} |")
        lines.append("")
    lines.extend(["## Границы результатов", "",
                  "- Сравниваются HUD и Command до и после #115. Штатный tick выключен для изоляции QML. Истечение проверяется в нативном тесте.",
                  "- IPC, сборщики и сеть отключены в измеряемом UI-процессе. Сборка синтетической проекции исключена из интервалов.",
                  "- Для HUD подставлены наблюдения foreground, геометрии и успешная внешняя регистрация Ctrl+F10; "
                  "штатные host.sync, layout и QML работают без подмены. RegisterHotKey и пассивный ввод Windows проверяются отдельным тестом.",
                  "- QTest доставляет мышь реальному элементу Qt. Это не физический ввод, не проверка Win32 SendInput и не измерение задержки устройства.",
                  "- Для новой ревизии нет фиктивного mouse-entry или QTest-замены RegisterHotKey. Сопоставляется открытие через обработчик, CPU, RSS и перерисовки.",
                  "- Загрузка Python и импорт приложения не входят в cold panel. Запуск установленного EXE измеряется отдельно.",
                  "- Короткие интервалы не подтверждают пятиминутный бюджет CPU. GPU, FPS и frame time Elite Dangerous не измерены.",
                  "- Offscreen/software — только стенд Qt, не доказательство работы Windows compositor, DPI и фокуса в игре.", ""])
    return "\n".join(lines)


def main(args):
    if args.worker:
        worker(args)
        return
    args.output.mkdir(parents=True, exist_ok=True)
    script = Path(__file__).resolve()
    profiles = ("marvin", "covas") if args.profile == "both" else (args.profile,)
    sources = [("baseline", args.baseline)] if args.baseline else []
    sources.append(("current", args.root))
    results = {}
    for label, root in sources:
        if not (root / "src/marvin/ui/panel.py").is_file():
            raise ValueError(f"RuntimePanel source missing: {root}")
        for profile in profiles:
            command = [sys.executable, "-u", str(script), "--worker", "--label", label,
                       "--root", str(root), "--profile", profile, "--output", str(args.output),
                       "--seconds", str(args.seconds)]
            print(f"Measuring {label}/{profile} ({args.seconds:g} s per stable state)", flush=True)
            subprocess.run(command, check=True, cwd=root)
            results[f"{label}-{profile}"] = json.loads((args.output / f"{label}-{profile}.json").read_text(encoding="utf-8"))
    paired = {}
    if args.baseline:
        for profile in profiles:
            baseline, current = results[f"baseline-{profile}"], results[f"current-{profile}"]
            for field in ("platform", "python", "qt", "pyside", "qt_platform", "graphics_api", "logical_cpus", "screens"):
                if baseline[field] != current[field]:
                    raise RuntimeError(f"Paired measurement environment differs: {field}")
            paired[profile] = {
                "baseline": baseline["source"], "current": current["source"],
                "details_p95_delta_ms": round(current["details_open"]["p95_ms"] - baseline["details_open"]["p95_ms"], 3),
                "qt_input_p95_delta_ms": (round(current["qt_input_open"]["p95_ms"] - baseline["qt_input_open"]["p95_ms"], 3)
                                          if current.get("qt_input_open") and baseline.get("qt_input_open") else None),
                "input_comparable": bool(current.get("qt_input_open") and baseline.get("qt_input_open")),
                "states": {
                    state: {"cpu_machine_delta_percentage_points": round(
                                current["cases"][state]["cpu_machine_percent"] - baseline["cases"][state]["cpu_machine_percent"], 4),
                            "rss_peak_delta_mib": round(current["cases"][state]["rss_peak_mib"] - baseline["cases"][state]["rss_peak_mib"], 2)}
                    for state in baseline["cases"]
                },
            }
    (args.output / "comparison.json").write_text(json.dumps({"schema_version": 2, "paired": paired,
        "results": results}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (args.output / "summary.md").write_text(summary(results, paired), encoding="utf-8")


if __name__ == "__main__":
    main(arguments())
