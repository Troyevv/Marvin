"""Trusted composition root for this build."""
from .contract import Catalog, Manifest, Permission
from .schema import CORE_SCHEMA, SYSTEM_SCHEMA, EDGPT_SCHEMA

CORE = Manifest("core", 1, schema=CORE_SCHEMA, builtin=True, permissions=(
    Permission("read", "Чтение тестового маркера и состояния ядра", "read"),
    Permission("message", "Ответы ChatGPT и квитанции доставки", "write"),
    Permission("jobs", "Проверка хранилищ и чтение результата", "write"),
    Permission("write", "Изменение тестового маркера", "write"),
))
SYSTEM = Manifest("system", 1, ("module_health",), schema=SYSTEM_SCHEMA, builtin=True, permissions=(
    Permission("operations", "Планы системных операций", "control"),
), ui=("Система", "Диагностика Windows", "Оборудование, ресурсы и состояние Windows", "WINDOWS", "cpu"))
EDGPT = Manifest("edgpt", 1, ("journal_source_health",), schema=EDGPT_SCHEMA, permissions=(
    Permission("edgpt_read", "Чтение состояния источника EDGPT", "read"),
), ui=("EDGPT", "Elite Dangerous", "Корабль, сессии и игровые данные Elite Dangerous", "ELITE DANGEROUS", "planet"))
DESKTOP = Manifest("desktop", 1, builtin=True, permissions=(
    Permission("image", "Запрос одного снимка тестового окна", "capture"),
), ui=("Desktop", "Рабочий стол", "Наблюдение и управление рабочим столом", "РАБОЧИЙ СТОЛ", "cursor"))

CATALOG = Catalog((CORE, SYSTEM, EDGPT, DESKTOP))
