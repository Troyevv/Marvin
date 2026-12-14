"""Capture the real first-run panel against an isolated runtime. No OpenAI login."""
import asyncio
import os
import socket
import sys
import tempfile
import time
import traceback
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from control_center_capture import click, visual_item
from marvin import runtime
from marvin.core.component import MSI_SHA256
from marvin.core.config import prepare_profile
from marvin.core.onboarding import Onboarding
from marvin.ui.panel import RuntimePanel


def capture(*args):
    out = Path(os.environ["MARVIN_SETUP_EVIDENCE"])
    app = QApplication([])
    panel = RuntimePanel(*args)
    win = panel.window

    def spin(seconds=0.2):
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            app.processEvents()
            time.sleep(0.005)

    def wait(condition):
        until = time.monotonic() + 15
        while time.monotonic() < until:
            spin(0.05)
            if condition():
                return
        raise AssertionError("Истекло ожидание перехода мастера")

    def shot(name):
        spin(0.3)
        assert win.grabWindow().save(str(out / (name + ".png")))

    def page():
        return visual_item(win, "onboardingPage")

    try:
        win.setMaximumWidth(4096)
        win.setMaximumHeight(2160)
        win.resize(1920, 1080)
        wait(lambda: win.property("page") == "onboarding")
        wait(lambda: page().property("step") == "welcome")
        shot("marvin-welcome")
        welcome = page()
        for theme in ("marvin", "covas"):
            panel.preference("assistant", theme)
            for code in ("en", "ru"):
                panel.chooseLanguage(code)
                wait(lambda: not panel.savingLanguage and panel.language == code)
                assert page() == welcome and page().property("step") == "welcome"
                if panel.tray:
                    labels = [a.text() for a in panel.menu.actions()]
                    assert labels[0] == ("Open Control Center" if code == "en" else "Открыть центр управления"), labels
                    if code == "en":
                        assert not any("А" <= char <= "я" for label in labels for char in label), labels
                for width, height in ((470, 350), (1920, 1080)):
                    win.resize(width, height)
                    shot(f"{theme}-{code}-{width}")
        panel.preference("assistant", "marvin")
        click(win, "startSetupChat")
        wait(lambda: page().property("step") == "account")
        shot("marvin-tunnel")
        click(win, "setupHasNumber")
        wait(lambda: page().property("step") == "key")
        win.resize(470, 350)
        shot("minimum-key")
        click(win, "setupRuntimeKey")
        QTest.keyClick(win, Qt.Key.Key_A)
        secret = visual_item(win, "setupRuntimeKey")
        assert secret.property("text") == "a"
        QTest.keyClick(win, Qt.Key.Key_Backspace)
        assert visual_item(win, "pageScroll").property("contentY") > 0
        shot("minimum-key-field")
        win.resize(1920, 1080)
        shot("marvin-key")
        secret = visual_item(win, "setupRuntimeKey")
        secret.setProperty("text", "synthetic-test-field")
        for code in ("en", "ru"):
            panel.chooseLanguage(code)
            wait(lambda: not panel.savingLanguage and panel.language == code)
            assert page().property("step") == "key"
            assert visual_item(win, "setupRuntimeKey") == secret
            assert secret.property("text") == "synthetic-test-field"
        click(win, "setupBack")
        wait(lambda: page().property("step") == "account")
        assert secret.property("text") == ""
        click(win, "setupHasNumber")
        wait(lambda: page().property("step") == "key")
        click(win, "pauseSetup")
        wait(lambda: win.property("page") == "overview")
        win.go("settings", "", 0)
        wait(lambda: win.property("page") == "settings")
        selector = visual_item(win, "languageChoice")
        for code in ("en", "ru"):
            panel.chooseLanguage(code)
            wait(lambda: not panel.savingLanguage and panel.language == code)
            assert win.property("page") == "settings" and win.property("settingsTab") == 0
            assert visual_item(win, "languageChoice") == selector
            assert selector.property("displayText") == ("English" if code == "en" else "Русский")
            shot(f"settings-{code}")
        click(win, "openOnboarding")
        wait(lambda: page().property("step") == "key")
        panel.preference("assistant", "covas")
        # Navigate to the manual guide without manufacturing remote evidence.
        panel.setupStep("plugin", "visit")
        wait(lambda: page().property("step") == "plugin")
        shot("covas-plugin")
        click(win, "setupPluginInstalled")
        wait(lambda: page().property("step") == "test")
        shot("covas-waiting")
        panel.setupStep("welcome", "visit")
        wait(lambda: page().property("step") == "welcome")
        click(win, "finishSetupLocal")
        wait(lambda: page().property("step") == "ready")
        shot("covas-local")
        click(win, "finishSetup")
        wait(lambda: win.property("page") == "overview")
        assert not any(g["enabled"] for g in panel.flags)
        win.go("modules", "codex", 0)
        spin(1)
        shot("covas-codex")
        (out / "passed").touch()
    except BaseException:
        (out / "error.txt").write_text(traceback.format_exc(), encoding="utf8")
    finally:
        panel.quitRuntime()
        spin(1)
        panel.close()


if __name__ == "__main__":
    out = Path(sys.argv[1]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    os.environ["MARVIN_SETUP_EVIDENCE"] = str(out)
    with tempfile.TemporaryDirectory() as temp, patch.object(runtime, "run_panel", capture):
        profile = Path(temp)
        prepare_profile(profile)
        Onboarding(profile, first_open=True)
        (profile / "helper-install-declined").write_text(MSI_SHA256)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        qt = QCoreApplication([])
        asyncio.run(runtime.run(profile, False, port))
        if (out / "error.txt").exists():
            raise AssertionError((out / "error.txt").read_text(encoding="utf8"))
        assert (out / "passed").exists()
        assert Onboarding(profile).progress.mode == "local"
