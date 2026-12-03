"""Internal contracts assembled exclusively from trusted providers in this build."""

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Permission:
    id: str
    title: str
    risk: str
    revision: int = 1


@dataclass(frozen=True)
class Manifest:
    name: str
    version: int
    capabilities: tuple[str, ...] = ()
    api_version: int = 1
    dependencies: tuple[str, ...] = ()
    tools: tuple[str, ...] = ()
    permissions: tuple[Permission, ...] = ()
    ui: tuple[str, ...] = ()
    builtin: bool = False
    default_enabled: bool = True


class Catalog:
    def __init__(self, manifests):
        self.modules = {}
        self.owners = {}
        self.permissions = {}
        self.bindings = {}
        tools = set()
        for module in manifests:
            if (module.name in self.modules or module.api_version != 1
                    or type(module.version) is not int or module.version < 1
                    or not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", module.name)):
                raise ValueError(f"invalid_module: {module.name}")
            for tool in module.tools:
                if tool in tools:
                    raise ValueError(f"duplicate_tool: {tool}")
                tools.add(tool)
            self.modules[module.name] = module
            for permission in module.permissions:
                if (permission.id in self.owners or permission.revision < 1 or not permission.risk
                        or not re.fullmatch(r"[a-z][a-z0-9_.-]{0,79}", permission.id)):
                    raise ValueError(f"invalid_permission: {permission.id}")
                self.owners[permission.id] = module.name
                self.permissions[permission.id] = permission
                self.bindings[permission.id] = f"{module.name}/{permission.revision}/{permission.risk}"
        complete = set()
        def visit(name, path):
            if name in complete:
                return
            if name in path or name not in self.modules:
                raise ValueError(f"invalid_dependency: {name}")
            for dependency in self.modules[name].dependencies:
                visit(dependency, path | {name})
            complete.add(name)
        for name in self.modules:
            visit(name, set())


CORE = Manifest("core", 1, builtin=True, permissions=(
    Permission("read", "Чтение тестового маркера и состояния ядра", "read"),
    Permission("message", "Ответы ChatGPT и квитанции доставки", "write"),
    Permission("jobs", "Проверка хранилищ и чтение результата", "write"),
    Permission("write", "Изменение тестового маркера", "write"),
))
SYSTEM = Manifest("system", 1, ("module_health",), builtin=True, permissions=(
    Permission("operations", "Планы системных операций", "control"),
), ui=("Система", "Диагностика Windows", "Оборудование, ресурсы и состояние Windows", "WINDOWS", "cpu"))
EDGPT = Manifest("edgpt", 1, ("journal_source_health",), permissions=(
    Permission("edgpt_read", "Чтение состояния источника EDGPT", "read"),
), ui=("EDGPT", "Elite Dangerous", "Корабль, сессии и игровые данные Elite Dangerous", "ELITE DANGEROUS", "planet"))
DESKTOP = Manifest("desktop", 1, builtin=True, permissions=(
    Permission("image", "Запрос одного снимка тестового окна", "capture"),
), ui=("Desktop", "Рабочий стол", "Наблюдение и управление рабочим столом", "РАБОЧИЙ СТОЛ", "cursor"))

CATALOG = Catalog((CORE, SYSTEM, EDGPT, DESKTOP))
