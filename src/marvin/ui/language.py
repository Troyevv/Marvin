"""Keep translators alive for the lifetime of each Qt application."""

from pathlib import Path

from PySide6.QtCore import QCoreApplication, QLibraryInfo, QTranslator

from marvin.core import language


def install(code, engine=None):
    app = QCoreApplication.instance()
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
    if engine:
        engine.setUiLanguage(language.LOCALES[code])
        engine.retranslate()
