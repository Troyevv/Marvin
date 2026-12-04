"""Wall-clock capture of the native page, panel commands, automatic check and manual retry."""

import asyncio
import json
import os
import secrets
import shutil
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import itertools
from types import SimpleNamespace

from control_center_capture import click, visual_item
from test_codex import AdapterTests

from marvin.codex.app_server import AppServer, elevated
from marvin.ui.panel import RuntimePanel

native_spawn = asyncio.create_subprocess_exec
native_locate = AppServer.locate


class Recording(AdapterTests):
    async def runTest(self):
        if native:
            (self.root / "signed-out").mkdir()
            self.enterContext(patch.object(AppServer, "locate", native_locate))
            self.enterContext(patch("asyncio.create_subprocess_exec", native_spawn))
            self.enterContext(
                patch.dict(
                    os.environ,
                    {
                        "CODEX_HOME": str(self.root / "signed-out"),
                        "MARVIN_CODEX_EXECUTABLE": native,
                    },
                )
            )
        token = secrets.token_hex(32)
        module = self.module
        await module.stop()

        async def handle(cmd):
            if cmd.op == "module":
                self.assertEqual(cmd.name, "codex")
                await (module.start() if cmd.running else module.stop())
                display()
                return {}
            self.assertEqual(cmd.panel_token, token)
            if cmd.op == "codex_page":
                return await module.page(cmd.before, cmd.model_offset)
            if cmd.op == "codex_refresh":
                module.refresh()
                return module.connection_view()
            return {}

        def display():
            panel.display({"pid": os.getpid(), "modules": [module.health()]})

        pending = set()

        def request(_panel, op, fields=None, callback=None, **_):
            async def dispatch():
                value = await handle(
                    SimpleNamespace(op=op, panel_token=token, **(fields or {}))
                )
                if op == "module":
                    panel.busy = ""
                    panel.busyChanged.emit()
                if callback:
                    callback(value)

            task = asyncio.create_task(dispatch())
            pending.add(task)
            task.add_done_callback(pending.discard)

        self.enterContext(patch.object(RuntimePanel, "request", request))
        self.enterContext(patch.object(RuntimePanel, "tick", lambda self: None))
        panel = RuntimePanel(Mock(), self.access, self.root, Mock(), Mock(), token)
        try:
            display()
            panel.preference("assistant", profile)
            win = panel.window
            width = round(1920 / win.devicePixelRatio())
            height = round(1080 / win.devicePixelRatio())
            win.setMinimumWidth(width)
            win.setMaximumWidth(width)
            win.setMinimumHeight(height)
            win.setMaximumHeight(height)
            win.resize(width, height)
            win.go("modules", "codex", 0)
            folder = self.root / "frames"
            folder.mkdir()
            snapshots = []
            traces = []
            stages_seen = set()
            clock = time.monotonic
            started = clock()
            auto = manual = last_finish = None
            while clock() - started < 45:
                app.processEvents()
                visual_item(win, "codexPage")
                button = visual_item(win, "codexRefresh")
                stage = visual_item(win, "codexHero").property("headline")
                stages_seen.add(stage)
                instant = clock()
                if not snapshots or instant - snapshots[-1] >= 1 / 18:
                    image = win.grabWindow()
                    self.assertEqual((image.width(), image.height()), (1920, 1080))
                    self.assertTrue(
                        image.save(
                            str(folder / f"frame{len(snapshots)}.jpg"), "JPG", 94
                        )
                    )
                    snapshots.append(instant)
                if auto is None and instant - started > 0.8:
                    click(win, "moduleDetailSwitch")
                    auto = instant
                finished = module.discovery and module.discovery.done()
                expected = "Требуется вход" if native else "Готов к запросу"
                if finished and stage == expected and button.isEnabled():
                    if len(traces) < module.attempt:
                        traces.append(module.connection_view())
                        last_finish = instant
                    if (
                        module.attempt == 1
                        and manual is None
                        and instant - last_finish >= 1.4
                    ):
                        click(win, "codexRefresh")
                        manual = instant
                    if module.attempt == 2 and instant - last_finish >= 1.4:
                        break
                await asyncio.sleep(0.009)
            self.assertEqual(len(traces), 2, (module.stage, stages_seen, panel.problem))
            self.assertTrue(
                {
                    "Поиск Codex",
                    "Проверка версии",
                    "Запуск App Server",
                    "Инициализация протокола",
                    "Проверка авторизации",
                    "Получение моделей и reasoning",
                    "Проверка безопасного режима",
                }
                & stages_seen,
                stages_seen,
            )
            stem = profile + ("-native" if native else "-ready")
            dest.mkdir(parents=True, exist_ok=True)
            manifest = folder / "frames.txt"
            manifest.write_text(
                "".join(
                    f"file 'frame{i}.jpg'\nduration {t1 - t0:.6f}\n"
                    for i, (t0, t1) in enumerate(itertools.pairwise(snapshots))
                )
                + f"file 'frame{len(snapshots) - 1}.jpg'\n"
            )
            ffmpeg = shutil.which("ffmpeg")
            if not ffmpeg:
                import imageio_ffmpeg

                ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
            await asyncio.to_thread(
                subprocess.run,
                [
                    ffmpeg,
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-y",
                    "-f",
                    "concat",
                    "-safe",
                    "0",
                    "-i",
                    str(manifest),
                    "-vf",
                    "fps=25",
                    "-threads",
                    "2",
                    "-c:v",
                    "libx264",
                    "-crf",
                    "18",
                    "-pix_fmt",
                    "yuv420p",
                    "-movflags",
                    "+faststart",
                    str(dest / (stem + ".mp4")),
                ],
                check=True,
            )
            report = {
                "profile": profile,
                "peer": "official signed-out 0.173.0"
                if native
                else "scripted stdio subscription",
                "platform": sys.platform,
                "size": [1920, 1080],
                "auto_click_s": auto - started,
                "manual_click_s": manual - started,
                "screen_headings": sorted(stages_seen),
                "attempts": traces,
            }
            (dest / (stem + ".json")).write_text(
                json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
        finally:
            await asyncio.gather(*pending, return_exceptions=True)
            panel.close()


if __name__ == "__main__":
    app = QApplication([])
    dest = Path(sys.argv[1]).resolve()
    for native in [None] + (
        [os.environ["MARVIN_TEST_CODEX_RELEASE"]]
        if os.getenv("MARVIN_TEST_CODEX_RELEASE") and not elevated()
        else []
    ):
        for profile in ("marvin", "covas"):
            result = unittest.TextTestRunner().run(
                unittest.TestSuite([Recording("runTest")])
            )
            if not result.wasSuccessful():
                sys.exit(1)
