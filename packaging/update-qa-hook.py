"""Loaded only by the three disposable packages built by windows-update-test.ps1."""
import json
import os
import sys
from pathlib import Path


def attach():
    import httpx
    from marvin.updates import feed, service
    from marvin.ui.panel import RuntimePanel
    from PySide6.QtCore import Qt, QPointF, QTimer
    from PySide6.QtTest import QTest

    lab = Path(os.environ["MARVIN_QA_RELEASES"])
    evidence = Path(os.environ["MARVIN_QA_EVIDENCE"])
    class Body(httpx.SyncByteStream):
        def __init__(self, path):
            self.path = path
        def __iter__(self):
            with self.path.open("rb") as stream:
                while chunk := stream.read(262144):
                    yield chunk
    def fixture(request):
        if request.url.host == "api.github.com":
            version = (lab / "offer").read_text()
            files = (lab / version).iterdir()
            return httpx.Response(200, json=[dict(draft=False, prerelease=True, tag_name=version,
                                                   assets=[dict(name=p.name) for p in files])])
        tag, name = request.url.path.split("/")[-2:]
        return httpx.Response(200, stream=Body(lab / tag / name))
    service.client = lambda: httpx.Client(transport=httpx.MockTransport(fixture))
    original = RuntimePanel.display
    def display(self, data):
        original(self, data)
        command = lab / "panel-action"
        if not command.exists():
            return
        action = command.read_text()
        update = data.get("updates", {})
        self.window.go("settings", "", 4)
        if action == "preview":
            command.unlink()
            self.updateAction("channel", "Preview")
        elif action == "check":
            command.unlink()
            self.updateAction("check", "")
        elif action == "confirm" and update.get("phase") == "available":
            def visible(item):
                if item.objectName() == "confirmMarvinUpdate" and item.isVisible():
                    return item
                for child in item.childItems():
                    found = visible(child)
                    if found is not None:
                        return found
            button = visible(self.window.contentItem())
            if button is not None and button.property("visible"):
                command.unlink()
                self.window.setMaximumSize(self.window.maximumSize().expandedTo(self.window.size() * 3))
                self.window.resize(1920, 1080)
                theme = "marvin" if update["target"].endswith(".2") else "covas"
                self.preference("assistant", theme)
                def confirm():
                    self.window.grabWindow().save(str(evidence / (theme + "-offer.png")))
                    pos = button.mapToScene(QPointF(button.width() / 2, button.height() / 2)).toPoint()
                    QTest.mouseClick(self.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, pos)
                QTimer.singleShot(800, confirm)
    RuntimePanel.display = display


# CPython processes site .pth before setting the arguments to -m. Arm only
# when the packaged interpreter is inside a disposable QA installation.
if os.environ.get("MARVIN_QA_RELEASES") and "marvinapp" in str(sys.executable).lower():
    attach()
