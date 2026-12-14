"""Keep translators alive for the lifetime of each Qt application."""

from functools import cache
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QLibraryInfo, QTranslator

from marvin.core import language


def install(code, engine=None):
    app = QCoreApplication.instance()
    if app is None:
        language.activate(code)
        return
    for translator in getattr(app, "_marvin_translators", ()):
        app.removeTranslator(translator)
    language.activate(code)
    app._marvin_translators = []
    if code != "en":
        qt = Path(QLibraryInfo.path(QLibraryInfo.TranslationsPath))
        for path in (qt / "qtbase", qt / "qtdeclarative", Path(__file__).with_name("marvin")):
            translator = QTranslator()
            if translator.load(f"{path}_{code}.qm"):
                app.installTranslator(translator)
                app._marvin_translators.append(translator)
    language.refresh()
    if engine:
        engine.setUiLanguage(language.LOCALES[code])
        engine.retranslate()


def qt_tr(context, source):
    if language.current() == "en":
        return source
    app = QCoreApplication.instance()
    if app and getattr(app, "_marvin_translators", None):
        return QCoreApplication.translate(context, source)
    # UI helpers can be used before the application is created.
    return _catalog(language.current()).translate(context, source) or source


@cache
def _catalog(code):
    translator = QTranslator()
    translator.load(str(Path(__file__).with_name(f"marvin_{code}.qm")))
    return translator
