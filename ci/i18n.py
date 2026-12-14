"""Check sources, translator catalogs and shipped binaries against one another."""
import argparse
import ast
import base64
from collections import Counter
import gettext
import io
import json
from pathlib import Path
import re
import subprocess
import tempfile
import xml.etree.ElementTree as ET
import zlib

from babel.messages.mofile import write_mo
from babel.messages.pofile import read_po
from PySide6.QtCore import QTranslator

SRC = Path("src/marvin")
UI = SRC / "ui"
DEPLOY = Path("packaging/server/deploy")
INSTALL = DEPLOY / "install.py"
PO = SRC / "core/locale/ru/LC_MESSAGES/marvin.po"
CYRILLIC = re.compile("[а-яА-ЯёЁ]")
errors = []


def check(ok, *detail):
    if not ok:
        errors.append(" ".join(map(str, detail)))


def same(label, expected, actual):
    for key in sorted(expected - actual, key=str):
        check(False, label, "missing", repr(key))
    for key in sorted(actual - expected, key=str):
        check(False, label, "obsolete", repr(key))


def validate(key, source, translation):
    fields = r"\{[\w.\[\]]+\}|%L?(?:[1-9]\d*|n)"
    check(bool(source.strip()) and not CYRILLIC.search(source), key, "invalid source", repr(source))
    check(bool(translation.strip()), key, "empty translation", repr(source))
    check(Counter(re.findall(fields, source)) == Counter(re.findall(fields, translation)),
          key, "placeholder mismatch", repr(source), repr(translation))


def qt_keys(path, translator=None):
    result = set()
    for ctx in ET.parse(path).findall("context"):
        for row in ctx.findall("message"):
            key = ctx.findtext("name"), row.findtext("source"), row.findtext("comment", "")
            check(key not in result, "duplicate Qt translation", key)
            result.add(key)
            if translator is None:
                continue
            node = row.find("translation")
            check(node is not None and not node.get("type"), key, "unfinished")
            if node is None:
                continue
            forms = node.findall("numerusform")
            plural = row.get("numerus") == "yes"
            check(len(forms) == (3 if plural else 0), key, "plural forms")
            for form, count in zip(forms or [node], (1, 2, 5) if plural else (-1,)):
                validate(key[0], key[1], form.text or "")
                check(translator.translate(*key, count) == form.text, "stale QM", key)
    return result


def qt(paths, build):
    ts = UI / "marvin_ru.ts"
    qm = ts.with_suffix(".qm")
    with tempfile.TemporaryDirectory() as temporary:
        extracted = Path(temporary) / "qt.ts"
        subprocess.run(["pyside6-lupdate", UI / "qml", *paths, "-tr-function-alias",
                        "translate+=qt_tr", "-locations", "none", "-target-language", "ru_RU",
                        "-ts", extracted], check=True)
        if build:
            subprocess.run(["pyside6-lrelease", ts, "-qm", qm], check=True)
        translator = QTranslator()
        check(translator.load(str(qm)), "Cannot load", qm)
        keys = qt_keys(extracted)
        same("Qt", keys, qt_keys(ts, translator))
        print("Qt messages", len(keys))


def gettext_catalog(path, keys, build):
    with path.open("rb") as stream:
        catalog = read_po(stream, locale="ru", abort_invalid=True)
    found = set()
    for entry in catalog:
        if not entry.id:
            continue
        key = entry.context, entry.id
        found.add(key)
        check(not entry.fuzzy, key, "fuzzy")
        if entry.pluralizable:
            check(len(entry.string) == 3, key, "plural forms")
            for value in entry.string:
                for source in entry.id:
                    validate(entry.context, source, value)
        else:
            validate(entry.context, entry.id, entry.string)
    same(str(path), keys, found)
    out = io.BytesIO()
    write_mo(out, catalog)
    if path == PO:
        mo = path.with_suffix(".mo")
        if build:
            mo.write_bytes(out.getvalue())
        data = mo.read_bytes()
    else:
        text = INSTALL.read_text("utf8")
        line = re.search(r'^CATALOG = b"(.+)"$', text, re.M)
        if build:
            encoded = base64.b64encode(zlib.compress(out.getvalue())).decode()
            INSTALL.write_text(text[:line.start(1)] + encoded + text[line.end(1):], "utf8")
            text = INSTALL.read_text("utf8")
        data = zlib.decompress(base64.b64decode(re.search(r'^CATALOG = b"(.+)"$', text, re.M)[1]))
    check(data == out.getvalue(), "stale MO", path)
    reader = gettext.GNUTranslations(io.BytesIO(data))
    check([reader.plural(n) for n in (1, 2, 5, 11, 21, 22)] == [0, 1, 2, 2, 0, 1], path, "plural rule")
    print(path, len(found))


def sources():
    qt_paths, keys, installer, literals = [], set(), set(), set()
    for path in sorted([*SRC.rglob("*.py"), *DEPLOY.glob("*.py")]):
        text = path.read_text("utf8")
        if "qt_tr(" in text:
            qt_paths.append(path)
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and CYRILLIC.search(node.value):
                literals.add((path.as_posix(), "literal", node.value))
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "id", getattr(node.func, "attr", ""))
            if name in {"tr", "Notice", "plural", "qt_tr"}:
                args = [ast.literal_eval(a) for a in node.args[:3 if name == "plural" else 2]]
                if name != "qt_tr":
                    (installer if path == INSTALL else keys).add((args[0], tuple(args[1:]) if name == "plural" else args[1]))
            if name in {"setText", "setTitle", "setToolTip", "setWindowTitle", "addAction", "showMessage",
                        "MessageBoxW", "setPlaceholderText", "setStatusTip", "setAccessibleName", "add_argument"}:
                values = [a.value for a in node.keywords if a.arg == "help"] if name == "add_argument" else node.args
                for a in values:
                    if isinstance(a, ast.Constant) and isinstance(a.value, str) and re.search("[a-zA-Z]", a.value):
                        literals.add((path.as_posix(), name, a.value))
    for path in [*UI.rglob("*.qml"), *UI.rglob("*.js"), *SRC.glob("server/**/*.js")]:
        text = path.read_text("utf8")
        for line in text.splitlines():
            if CYRILLIC.search(line):
                literals.add((path.as_posix(), "syntax", line.strip()))
        for field, value in re.findall(r'''\b(text|title|label|hint|placeholderText|description|Accessible.name|textContent)\s*[:=]\s*["']([^"'\n]+)["']''', text):
            if re.search("[a-zA-Z]", value):
                literals.add((path.as_posix(), field, value))
    return qt_paths, keys, installer, literals


def game():
    directory = SRC / "edgpt/locales"
    total = 0
    for path in directory.glob("*.ru.json"):
        ru = json.loads(path.read_bytes())
        en = json.loads(path.with_suffix("").with_suffix(".en.json").read_bytes())
        same(str(path), ru.keys(), en.keys())
        for token in ru.keys() & en.keys():
            a, b = ru[token], en[token]
            if isinstance(a, list):
                check(a[1:] == b[1:], path, token, "module metadata")
                a, b = a[0], b[0]
            validate(token, b, a)
        total += len(ru)
    data = json.loads((SRC / "edgpt/edexo/species.json").read_bytes())
    species = [row for genus in data["genera"].values() for row in genus["species"]]
    for row in species:
        validate(row["id"], row["appearance_en"], row["appearance_ru"])
    print("Game IDs", total, "EDEXO species", len(species))


def delivery():
    from marvin import release_notes as notes

    translations = notes.local_translations()
    ids = set()
    for path in Path("changes").glob("*/*.json"):
        item = notes.fragment(notes.decode(path.read_bytes()))
        key = item["id"]
        ids.add(key)
        if key in translations:
            digest, title, detail = translations[key]
            check(digest == notes.checksum(notes.encode(item)), key, "stale release translation")
            notes.fragment(dict(item, title=title, detail=detail))
            validate(key, title, item["title"])
            validate(key, detail, item["detail"])
    same("release translations", ids, translations.keys())
    launcher = Path("packaging/launcher/Marvin.cpp").read_text("utf8")
    pairs = re.findall(r'startup_error\(L"(.+?)",\s*L"(.+?)",', launcher)
    check(launcher.count("startup_error(") == len(pairs) + 1 and len(pairs) >= 3, "launcher translations")
    check(launcher.count("MessageBox") == 1, "launcher dialogs must use startup_error")
    for en, escaped in pairs:
        ru = escaped.encode("ascii").decode("unicode_escape")
        validate("launcher", en, ru)
        check(CYRILLIC.search(ru), en, "missing Russian launcher text")
    for script in Path("packaging").glob("windows-*.ps1"):
        text = script.read_text("utf8")
        check(not re.search(r"(?i)MessageBox|ShowDialog|Read-Host", text), script, "uncatalogued dialog")
    print("Release notes", len(ids), "launcher errors", len(pairs))


def main(build):
    paths, keys, installer, literals = sources()
    qt(paths, build)
    gettext_catalog(PO, keys, build)
    gettext_catalog(DEPLOY / "install.ru.po", installer, build)
    game()
    delivery()
    approved = json.loads(Path("ci/i18n-literals.json").read_bytes())
    same("literal exemption", literals, {(path, field, value) for path, field, value, reason in approved if reason})
    if errors:
        raise SystemExit("\n".join(errors))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--build", action="store_true")
    main(parser.parse_args().build)
