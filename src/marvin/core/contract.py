"""Internal contracts assembled exclusively from trusted providers in this build."""

import hashlib
import json
import re
from functools import cached_property
from dataclasses import asdict, dataclass

from .observations import EventKind, EventRegistry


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
    event_kinds: tuple[EventKind, ...] = ()
    auxiliary_databases: tuple[tuple[str, int, int], ...] = ()
    # The catalog switch may park durable grants; explicit revocation is separate.
    preserve_grants_on_disable: bool = False


class Catalog:
    def __init__(self, manifests):
        self.modules = {}
        self.owners = {}
        self.permissions = {}
        self.bindings = {}
        self.schemas = {}
        self.auxiliary_databases = {}
        application_ids = set()
        tools = set()
        for module in manifests:
            if (module.name in self.modules or module.api_version != 1
                    or type(module.version) is not int or module.version < 1
                    or not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", module.name)):
                raise ValueError(f"invalid_module: {module.name}")
            if module.name in self.auxiliary_databases:
                raise ValueError(f"duplicate_store: {module.name}")
            if module.schema:
                application_id, migrations = module.schema
                if application_id in application_ids or not migrations:
                    raise ValueError(f"invalid_schema: {module.name}")
                application_ids.add(application_id)
                self.schemas[module.name] = module.schema
            for name, identity, version in module.auxiliary_databases:
                if (not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", name) or name in self.modules
                        or name == module.name or name in self.auxiliary_databases or identity in application_ids
                        or type(identity) is not int or not 0 < identity <= 2**31-1 or type(version) is not int or version < 1):
                    raise ValueError(f"invalid_auxiliary_database: {name}")
                self.auxiliary_databases[name] = (identity, version)
                application_ids.add(identity)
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
        self.events = EventRegistry(self.modules.values())
        for _, kind in self.events.kinds.values():
            if kind.read_permission not in self.permissions:
                raise ValueError("unknown_event_permission")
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
        contracts = []
        for name in sorted(self.modules):
            item = asdict(self.modules[name])
            kinds = item.pop("event_kinds")
            if kinds:
                item["event_kinds"] = [dict(k, facts=k["facts"].model_json_schema()) for k in kinds]
            contracts.append(item)
        return hashlib.sha256(json.dumps(contracts, sort_keys=True).encode()).hexdigest()
