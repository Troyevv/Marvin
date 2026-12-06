"""Render the standalone design fixture with QtWebEngine; no Marvin runtime.

Requires PySide6 with QtWebEngineWidgets. Run from any directory:
    python docs/design/system-file-analysis/render_mockup.py
"""

from __future__ import annotations

import json
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu")
# Only the trusted, local fixture is loaded. This supports container rendering.
os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")

from PySide6.QtCore import QEventLoop, QTimer, QUrl
from PySide6.QtWebEngineCore import QWebEnginePage
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parent
SCREENS = ROOT / "screens"
SCREENS.mkdir(exist_ok=True)


class Page(QWebEnginePage):
    errors = []

    def javaScriptConsoleMessage(self, level, message, line, source):
        if level == QWebEnginePage.JavaScriptConsoleMessageLevel.ErrorMessageLevel:
            self.errors.append(f"JavaScript: {message}, line {line}")


app = QApplication([])
view = QWebEngineView()
view.setPage(Page(view))
view.show()


def settle(milliseconds=100):
    loop = QEventLoop()
    QTimer.singleShot(milliseconds, loop.quit)
    loop.exec()


def js(source):
    loop = QEventLoop()
    result = []

    def receive(value):
        result.append(value)
        loop.quit()

    view.page().runJavaScript(source, receive)
    QTimer.singleShot(5000, loop.quit)
    loop.exec()
    assert result, "JavaScript callback timed out"
    return result[0]


def load(theme="marvin", state="ready", width=1920, height=1080):
    view.resize(width, height)
    loop = QEventLoop()
    result = []

    def loaded(ok):
        result.append(ok)
        loop.quit()

    view.loadFinished.connect(loaded)
    url = QUrl.fromLocalFile(str(ROOT / "File-Analysis.html"))
    url.setQuery(f"theme={theme}&state={state}&motion=off")
    view.setUrl(url)
    QTimer.singleShot(10000, loop.quit)
    loop.exec()
    view.loadFinished.disconnect(loaded)
    assert result == [True], f"Could not load {url.toString()}"
    settle()
    if state in {"ready", "scan", "partial"}:
        assert js("document.querySelectorAll('#rows tr').length") > 0
    assert not view.page().errors, view.page().errors
    assert js("document.documentElement.scrollWidth <= innerWidth"), "Body overflow"
    assert js("$('#main-scroll').scrollWidth <= $('#main-scroll').clientWidth"), "Main overflow"


def capture(name):
    settle()
    assert view.grab().save(str(SCREENS / f"{name}.png"))


report = {"renderer": "QtWebEngine", "fixture_only": True, "checks": []}
for theme in ("marvin", "covas"):
    load(theme)
    assert js("$('#rows tr').dataset.id") == "users"
    capture(f"{theme}-ready-1920")
    load(theme, "ready", 470, 350)
    assert js("$('#analyze').getBoundingClientRect().bottom <= $('.app-footer').getBoundingClientRect().top")
    capture(f"{theme}-minimum-470")
    js("$('#main-scroll').scrollTop = $('.table-scroll').offsetTop - $('#main-scroll').offsetTop")
    capture(f"{theme}-minimum-table-470")
    report["checks"].append(f"{theme}: desktop 1920×1080; minimum 470×350, no horizontal overflow")

for state in ("scan", "partial", "deferred", "empty", "denied"):
    load("marvin", state)
    capture(f"marvin-{state}-1920")

load()
js("document.querySelector('[data-id=users]').dispatchEvent(new MouseEvent('dblclick',{bubbles:true}))")
assert js("current") == "users"
js("document.querySelector('[data-id=user]').dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}))")
assert js("current") == "user"
js("document.querySelector('[data-id=appdata]').dispatchEvent(new MouseEvent('dblclick',{bubbles:true}))")
assert js("current") == "appdata"
assert js("$('#crumbs').textContent.includes('AppData')")
capture("marvin-drilldown-1920")
js("document.querySelector('[data-path=root]').click()")
assert js("current") == "root"
report["checks"].append("Directory double-click, Enter, breadcrumb return")

js("document.querySelector('[data-sort=name]').click()")
assert js("$('#rows tr').dataset.id") == "games"
js("$('#search').value='no such name'; $('#search').dispatchEvent(new Event('input'))")
assert js("$('#rows').children.length") == 0
assert js("!$('#no-matches').hidden && $('#detail').hidden")
js("$('#search').value=''; $('#search').dispatchEvent(new Event('input'))")
report["checks"].append("Sorting, search, empty search result")

js("document.querySelector('[data-view=files]').click()")
assert js("view") == "files"
js("document.querySelector('[data-view=candidates]').click()")
assert js("view") == "candidates"
js("$('#detail-open').click()")
assert js("$('#cleanup-dialog').open")
assert js("$('#cleanup-dialog').textContent.includes('Ничего')")
js("$('#cleanup-dialog').close()")
report["checks"].append("File and cleanup tabs, non-executing cleanup preview")

js("$('#scope-open').click()")
assert js("$('#scope-dialog').open")
js("document.querySelector('[data-root=downloads]').click()")
assert js("scope === 'downloads' && state === 'ready'")
js("setState('empty')")
js("$('#analyze').click()")
assert js("state === 'scan' && !$('#cancel').hidden && $('#analyze').disabled")
js("$('#cancel').click()")
assert js("state === 'cancelled' && !$('#results').hidden && !$('#cancel-note').hidden")
report["checks"].append("Scope selection reuses available descendants; request, cancellation keeps partial result")

js("setState('deferred'); $('#analyze').click()")
assert js("state") == "scan"
js("setState('deferred'); $('#cancel').click()")
assert js("state") == "empty"
js("setState('expired')")
assert js("$('#results').hidden && $('#empty-title').textContent.includes('недоступен')")
js("document.querySelector('[data-theme-choice=covas]').click()")
assert js("document.documentElement.dataset.theme") == "covas"
report["checks"].append("Deferred request: run now / cancel; expired result; theme toggle")

assert not view.page().errors, view.page().errors
print(json.dumps(report, ensure_ascii=False, indent=2))
view.close()
