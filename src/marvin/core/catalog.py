"""Trusted composition root. A build may omit any optional package."""
import logging
from importlib import import_module

from .contract import Catalog, Manifest, Permission
from .schema import CORE_SCHEMA, SYSTEM_SCHEMA

CORE = Manifest("core", 1, schema=CORE_SCHEMA, builtin=True, permissions=(
    Permission("read", "Чтение тестового маркера и состояния ядра", "read"),
    Permission("message", "Ответы ChatGPT и квитанции доставки", "write"),
    Permission("jobs", "Проверка хранилищ и чтение результата", "write"),
    Permission("write", "Изменение тестового маркера", "write"),
))
SYSTEM = Manifest("system", 1, ("module_health",), builtin=True, schema=SYSTEM_SCHEMA, permissions=(
    Permission("operations", "Планы системных операций", "control"),
), ui=("Система", "Диагностика Windows", "Оборудование, ресурсы и состояние Windows", "WINDOWS", "cpu"))
DESKTOP = Manifest("desktop", 1, ("capture_targets", "single_screenshot"), builtin=True, permissions=(
    Permission("desktop_metadata", "Список мониторов и окон Windows", "read"),
    Permission("desktop_capture", "Однократная передача снимка Windows", "capture"),
    Permission("image", "Запрос одного снимка тестового окна", "capture"),
), ui=("Desktop", "Рабочий стол", "Окна, мониторы и разовые снимки Windows", "РАБОЧИЙ СТОЛ", "desktop-focus"))


def compose():
    manifests = [CORE, SYSTEM, DESKTOP]
    for name in ("edgpt", "dot", "codex"):
        try:
            provider = import_module(f"marvin.{name}.descriptor")
            Catalog((*manifests, provider.DESCRIPTOR))
        except Exception as exc:
            logging.getLogger(__name__).warning("Module %s unavailable (%s)", name, type(exc).__name__)
        else:
            manifests.append(provider.DESCRIPTOR)
    return Catalog(manifests)


CATALOG = compose()
