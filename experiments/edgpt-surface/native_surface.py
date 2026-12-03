"""Windows-only probe for embedding a trusted module's native Qt surface in a Core window."""
import ctypes
import json
import os
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path

import psutil
from PySide6.QtCore import QUrl, Qt
from PySide6.QtGui import QGuiApplication, QWindow
from PySide6.QtQuick import QQuickView
from PySide6.QtTest import QTest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "edgpt"))
from render import FIXTURE


def native():
    user = ctypes.WinDLL("user32", use_last_error=True)
    user.GetParent.argtypes = [wintypes.HWND]
    user.GetParent.restype = wintypes.HWND
    user.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user.GetClientRect.restype = wintypes.BOOL
    user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user.GetWindowThreadProcessId.restype = wintypes.DWORD
    user.IsWindow.argtypes = [wintypes.HWND]
    user.IsWindow.restype = wintypes.BOOL
    return user


def child(root):
    app = QGuiApplication([])
    view = QQuickView()
    view.setFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool)
    view.engine().addImportPath(str(root / "visual/imports"))
    view.rootContext().setContextProperty("panel", {"preferences": {"assistant": "covas", "animations": False}})
    view.setResizeMode(QQuickView.SizeRootObjectToView)
    view.setInitialProperties({"record": FIXTURE, "overlay": True})
    view.resize(480, 200)
    view.setSource(QUrl.fromLocalFile(str(root / "installed/ui/GameplayCard.qml")))
    assert view.status() == QQuickView.Ready, view.errors()
    view.show()
    QTest.qWaitForWindowExposed(view, 5000)
    assert not view.grabWindow().isNull()
    print(json.dumps({"hwnd": int(view.winId()), "pid": os.getpid()}), flush=True)
    app.exec()


def size(user, hwnd):
    rect = wintypes.RECT()
    assert user.GetClientRect(hwnd, ctypes.byref(rect))
    return [rect.right, rect.bottom]


def measure(root):
    app = QGuiApplication([])
    shell = QQuickView()
    shell_qml = root / "native-shell.qml"
    shell_qml.write_text('import QtQuick\nRectangle { color: "#15120f"; property int revision: 1 }')
    shell.setSource(QUrl.fromLocalFile(str(shell_qml)))
    assert shell.status() == QQuickView.Ready
    shell.resize(920, 600)
    shell.show()
    assert QTest.qWaitForWindowExposed(shell, 5000)
    user = native()
    shell_id = int(shell.winId())
    result = {"shell_dpr": shell.devicePixelRatio(), "sessions": []}
    for _ in range(2):
        before = time.perf_counter()
        proc = subprocess.Popen([sys.executable, "-IB", __file__, "child", str(root)], stdout=subprocess.PIPE)
        try:
            identity = json.loads(proc.stdout.readline())
            hwnd = identity["hwnd"]
            owner = wintypes.DWORD()
            assert user.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
            assert owner.value == identity["pid"]
            tree = psutil.Process(proc.pid)
            assert owner.value in {tree.pid, *(p.pid for p in tree.children(recursive=True))}
            process = psutil.Process(owner.value)
            foreign = QWindow.fromWinId(hwnd)
            assert foreign is not None
            foreign.setParent(shell)
            sizes = []
            for w, h in ((480, 200), (600, 260)):
                foreign.setGeometry(24, 60, w, h)
                foreign.show()
                QTest.qWait(120)
                assert user.GetParent(hwnd) == shell_id
                actual = size(user, hwnd)
                expected = [round(w * shell.devicePixelRatio()), round(h * shell.devicePixelRatio())]
                assert actual == expected, (actual, expected)
                sizes.append(actual)
                if len(sizes) == 1:
                    attach_ms = (time.perf_counter() - before) * 1000
            memory = process.memory_full_info()
            result["sessions"].append({"attach_ms_including_120ms_settle": attach_ms,
                "client_sizes_px": sizes, "rss_bytes": memory.rss, "uss_bytes": memory.uss})
            # Simulate the death of a presentation process while its surface is attached.
            process.kill()
            proc.wait(timeout=10)
            QTest.qWait(120)
            assert not user.IsWindow(hwnd)
            assert shell.isExposed() and int(shell.winId()) == shell_id
            revision = shell.rootObject().property("revision")
            assert shell.rootObject().setProperty("revision", revision + 1)
            assert not shell.grabWindow().isNull()
            del foreign
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=10)
    result["shell_revision_after_crashes"] = shell.rootObject().property("revision")
    assert result["shell_revision_after_crashes"] == 3
    (root / "native-surface.json").write_text(json.dumps(result, indent=2))
    print(json.dumps(result, indent=2))
    shell.close()


if __name__ == "__main__":
    assert sys.platform == "win32"
    (child if sys.argv[1] == "child" else measure)(Path(sys.argv[2]).resolve())
