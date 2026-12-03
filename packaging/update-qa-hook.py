"""Loaded only by the three disposable packages built by windows-update-test.ps1."""
import json
import os
import sys
import time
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
                    time.sleep(.006)
                    yield chunk
    def fixture(request):
        if (lab / "offline").exists():
            raise httpx.ConnectError("offline recovery test", request=request)
        if request.url.host == "api.github.com":
            version = (lab / "offer").read_text()
            files = (lab / version).iterdir()
            return httpx.Response(200, json=[dict(draft=False, prerelease="-preview." in version, tag_name=version,
                                                   assets=[dict(name=p.name) for p in files])])
        tag, name = request.url.path.split("/")[-2:]
        return httpx.Response(200, stream=Body(lab / tag / name))
    service.client = lambda: httpx.Client(transport=httpx.MockTransport(fixture))
    original = RuntimePanel.display
    def display(self, data):
        original(self, data)
        update = data.get("updates", {})
        phase = update.get("phase")
        if phase in {"download", "waiting", "error"} and self.window.property("page") == "settings":
            path = evidence / (self.prefs.assistant + "-" + phase + ".png")
            if not path.exists() and (phase != "download" or update.get("received")):
                self.window.grabWindow().save(str(path))
        command = lab / "panel-action"
        if not command.exists():
            return
        action = command.read_text()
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
                theme = "marvin" if update["target"] == "v0.1.0" else "covas"
                self.preference("assistant", theme)
                def confirm():
                    self.window.grabWindow().save(str(evidence / (theme + "-offer.png")))
                    self.window.resize(470, 350)
                    def compact():
                        parent = button.parentItem()
                        while parent is not None:
                            if parent.property("contentHeight") is not None and parent.property("contentY") is not None:
                                center = button.mapToItem(parent, QPointF(0, button.height()/2))
                                parent.setProperty("contentY", min(max(0, parent.property("contentHeight") - parent.height()),
                                                                   max(0, parent.property("contentY") + center.y() - parent.height()/2)))
                            parent = parent.parentItem()
                        QTimer.singleShot(200, finish)
                    QTimer.singleShot(250, compact)
                def finish():
                    self.window.grabWindow().save(str(evidence / (theme + "-compact.png")))
                    self.window.resize(1920, 1080)
                    QTimer.singleShot(500, click)
                def click():
                    pos = button.mapToScene(QPointF(button.width() / 2, button.height() / 2)).toPoint()
                    QTest.mouseClick(self.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, pos)
                QTimer.singleShot(800, confirm)
    RuntimePanel.display = display


# CPython processes site .pth before setting the arguments to -m. Arm only
# when the packaged interpreter is inside a disposable QA installation.
if os.environ.get("MARVIN_QA_RELEASES") and "marvinapp" in str(sys.executable).lower():
    attach()
