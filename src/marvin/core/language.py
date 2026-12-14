"""Profile language. No dependency on Qt or process-wide locale changes."""

import gettext
import json
import locale
import logging
import os
from functools import cache
from pathlib import Path

from .config import atomic_write

LOCALES = {"ru": "ru_RU", "en": "en_US"}
FILE = "ui-language.json"
_active = "ru"
log = logging.getLogger(__name__)


def system_language():
    try:
        if os.name == "nt":
            import ctypes
            tag = locale.windows_locale.get(ctypes.windll.kernel32.GetUserDefaultUILanguage(), "")
        else:
            tag = locale.getlocale()[0] or ""
    except (ValueError, OSError):
        tag = ""
    return "ru" if tag.lower().replace("-", "_").split("_")[0] == "ru" else "en"


def save(profile, code):
    if code not in LOCALES:
        raise ValueError("unsupported language")
    atomic_write(profile / FILE, json.dumps({"language": code}).encode())


def resolve(profile, *, initialize=False):
    try:
        code = json.loads((profile / FILE).read_bytes())["language"]
        if code not in LOCALES:
            raise ValueError
        return code
    except FileNotFoundError:
        existing = any(profile.glob("*.sqlite")) or any(
            (profile / name).exists() for name in (
                "appearance.json", "settings.json", "onboarding.json", "access-policy.json"
            )
        )
        code = "ru" if existing else system_language()
    except (OSError, ValueError, TypeError, KeyError):
        log.warning("Cannot read %s, using Russian", FILE, exc_info=True)
        return "ru"
    if initialize:
        try:
            save(profile, code)
        except OSError:
            log.warning("Cannot initialize %s", FILE, exc_info=True)
    return code


def activate(code):
    global _active
    if code not in LOCALES:
        raise ValueError("unsupported language")
    _active = code


def current():
    return _active


@cache
def catalog(code):
    return gettext.translation("marvin", Path(__file__).with_name("locale"), [code], fallback=True)


def tr(context, message):
    return catalog(current()).pgettext(context, message)


def plural(context, singular, multiple, count):
    return catalog(current()).npgettext(context, singular, multiple, count)
