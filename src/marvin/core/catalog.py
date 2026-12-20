"""Trusted composition root. A build may omit any optional package."""
import logging
from importlib import import_module

from .contract import Catalog, Manifest, Permission
from .schema import CORE_SCHEMA
from .initiative import KINDS
from marvin.system.descriptor import DESCRIPTOR as SYSTEM
from marvin.media.descriptor import DESCRIPTOR as MEDIA

CORE = Manifest("core", 1, schema=CORE_SCHEMA, event_kinds=KINDS, builtin=True, permissions=(
    Permission("read", "Чтение тестового маркера и состояния ядра", "read"),
    Permission("message", "Ответы ChatGPT и квитанции доставки", "write"),
    Permission("jobs", "Проверка хранилищ и чтение результата", "write"),
    Permission("write", "Изменение тестового маркера", "write"),
))
DESKTOP = Manifest("desktop", 1, ("capture_targets", "single_screenshot"), builtin=True, permissions=(
    Permission("desktop_metadata", "Список мониторов и окон Windows", "read"),
    Permission("desktop_capture", "Однократная передача снимка Windows", "capture"),
    Permission("image", "Запрос одного снимка тестового окна", "capture"),
), ui=("Desktop", "Рабочий стол", "Окна, мониторы и разовые снимки Windows", "РАБОЧИЙ СТОЛ", "desktop-focus"))


def compose():
    manifests = [CORE, SYSTEM, DESKTOP, MEDIA]
    for name in ("edgpt", "dot", "codex", "steam", "gaming"):
        try:
            provider = import_module(f"marvin.{name}.descriptor")
            Catalog((*manifests, provider.DESCRIPTOR))
        except Exception as exc:
            logging.getLogger(__name__).warning("Module %s unavailable (%s)", name, type(exc).__name__)
        else:
            manifests.append(provider.DESCRIPTOR)
    return Catalog(manifests)


CATALOG = compose()
