"""Automation overlay installed only into this disposable runner's Preview package."""
import os
from pathlib import Path

def attach():
    from PySide6.QtCore import QTimer
    from PySide6.QtQuick import QQuickItem
    from PySide6.QtQml import QQmlApplicationEngine
    lab = Path(os.environ['MARVIN_84_LAB'])
    import sys, traceback
    def trace(*exc):
        with (lab/'driver-error').open('a', encoding='utf8') as out:
            traceback.print_exception(*exc,file=out)
    sys.excepthook = trace
    from marvin.pr_testing import session
    from marvin.updates import transaction as tx
    original_copy=session.copy_profile
    def copy(source, target):
        size=original_copy(source,target)
        if (lab/'migration').is_file():
            import pysqlite3 as sql
            from contextlib import closing
            with closing(sql.connect(target/'core.sqlite')) as db, db:
                db.execute('PRAGMA user_version=100000')
            (lab/'migration-injected').touch()
        return size
    session.copy_profile=copy
    original = QQmlApplicationEngine.load

    def find(item, name):
        if item.objectName() == name and item.isVisible():
            return item
        for child in item.childItems():
            target = find(child, name)
            if target is not None:
                return target

    def load(engine, url):
        result = original(engine, url)
        name = url.fileName() if hasattr(url, 'fileName') else ''
        if name not in ('Main.qml', 'PrTesting.qml') or not engine.rootObjects():
            return result
        window = engine.rootObjects()[0]
        panel = engine.rootContext().contextProperty('panel')
        timer = QTimer(window)
        def poll():
            cmd = lab / ('product-action' if name == 'Main.qml' else 'test-action')
            if name=='PrTesting.qml' and panel.complete and (lab/'close-complete').exists():
                (lab/'close-complete').unlink()
                window.close()
                return
            if name=='PrTesting.qml':
                (lab/'test-status.txt').write_text(panel.status,encoding='utf8')
            if not cmd.exists():
                return
            try:
                action = cmd.read_text()
                if name == 'Main.qml' and action == 'open':
                    if window.property('page') != 'settings' or window.property('settingsTab') != 4:
                        window.go('settings','',4)
                        return
                    btn = find(window.contentItem(),'openPrTesting')
                elif name == 'PrTesting.qml' and action == 'accept':
                    btn = find(window.contentItem(),'confirmPr')
                    if btn is None or not btn.isEnabled():
                        return
                    if not window.property('confirmed'):
                        btn.click()
                        return
                elif name == 'PrTesting.qml' and action == 'return':
                    btn = find(window.contentItem(),'returnProduct')
                else:
                    return
                if btn is not None and btn.isEnabled():
                    cmd.unlink()
                    btn.click()
            except Exception as exc:
                (lab/'driver-error').write_text(repr(exc))
        timer.timeout.connect(poll)
        timer.start(200)
        return result
    QQmlApplicationEngine.load = load
