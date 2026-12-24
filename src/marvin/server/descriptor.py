"""Fixed permission owners. No provider imports, services or tools."""

from marvin.core.contract import Catalog, Manifest, Permission
from marvin.core.schema import CORE_SCHEMA
from marvin.gaming.descriptor import SCHEMA as GAMING_SCHEMA


CATALOG = Catalog((
    Manifest("core", 1, builtin=True, schema=CORE_SCHEMA, permissions=(
        Permission("server_read", "Чтение сведений о сервере", "read"),
        Permission("server_operations", "Подготовка и сопровождение операций сервера", "control"),
    )),
    Manifest("n8n", 1, builtin=True, permissions=(
        Permission("server_workflow_catalog", "Чтение каталога и схем доступных workflow", "read"),
        Permission("server_workflow_read", "Запуск зарегистрированных workflow чтения", "read"),
        Permission("server_workflow_change", "Подготовка изменений через workflow", "control"),
    )),
    Manifest("gaming", 1, default_enabled=False, schema=GAMING_SCHEMA, permissions=(
        Permission("server_gaming", "Gaming · разрешённые игровые источники", "read"),
    )),
    Manifest("linux", 1, builtin=True, permissions=(
        Permission("server_admin", "Стандартное администрирование Linux", "control"),
        Permission("server_command", "Обычные команды Linux и управление их выполнением", "control"),
        Permission("server_system_read", "Состояние системы, процессов и служб", "read"),
        Permission("server_logs_read", "Чтение разрешённых журналов", "read"),
        Permission("server_network_read", "Состояние сети и слушающие порты", "read"),
        Permission("server_container_read", "Состояние разрешённых контейнеров", "read"),
        Permission("server_config_read", "Чтение разрешённых конфигураций", "read"),
        Permission("server_config_change", "Подготовка изменений конфигураций", "control"),
        Permission("server_service_change", "Подготовка действий со службами", "control"),
        Permission("server_container_change", "Подготовка действий с контейнерами", "control"),
    )),
))
