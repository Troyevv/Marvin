"""Internal contracts assembled exclusively from trusted providers in this build."""

import hashlib
import json
import re
from functools import cached_property
from dataclasses import asdict, dataclass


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
    schema: tuple | None = None
    provider: str | None = None
    builtin: bool = False
    default_enabled: bool = True


class Catalog:
    def __init__(self, manifests):
        self.modules = {}
        self.owners = {}
        self.permissions = {}
        self.bindings = {}
        self.schemas = {}
        application_ids = set()
        tools = set()
        for module in manifests:
            if (module.name in self.modules or module.api_version != 1
                    or type(module.version) is not int or module.version < 1
                    or not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", module.name)):
                raise ValueError(f"invalid_module: {module.name}")
            if module.schema:
                application_id, migrations = module.schema
                if application_id in application_ids or not migrations:
                    raise ValueError(f"invalid_schema: {module.name}")
                application_ids.add(application_id)
                self.schemas[module.name] = module.schema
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



    @cached_property
    def fingerprint(self):
        contracts = [asdict(self.modules[name]) for name in sorted(self.modules)]
        return hashlib.sha256(json.dumps(contracts, sort_keys=True).encode()).hexdigest()
