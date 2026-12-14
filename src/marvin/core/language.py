"""Profile language. No dependency on Qt or process-wide locale changes."""

import gettext
import json
import locale
import logging
import os
import stat
from contextlib import contextmanager
from contextvars import ContextVar
from functools import cache, wraps
from pathlib import Path


LOCALES = {"ru": "ru_RU", "en": "en_US"}
FILE = "ui-language.json"
_active = "ru"
_projection = ContextVar("marvin_projection_language", default=None)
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
    from .config import atomic_write
    atomic_write(profile / FILE, json.dumps({"language": code}).encode())


def server_profile(profile=Path("/var/lib/marvin-server/state")):
    # The two systemd identities can read this non-secret, root-owned preference.
    # Neither needs access to the other's private data or credentials.
    installation = Path("/opt/marvin-server")
    if profile == Path("/var/lib/marvin-server/state") and (installation / FILE).is_file():
        return installation
    return profile


def resolve(profile, *, initialize=False):
    try:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(profile / FILE, flags), "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > 1024:
                raise ValueError("invalid language file")
            code = json.loads(stream.read(1025))["language"]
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
    refresh()


def entrypoint(main):
    """An embedded CLI invocation must not change its caller's language."""
    @wraps(main)
    def wrapped(*args, **kwargs):
        previous = current()
        try:
            return main(*args, **kwargs)
        finally:
            if current() != previous:
                activate(previous)
    return wrapped


def formatted_number(formatted):
    """Render a grouped Python format result without changing the source value."""
    return formatted.translate(str.maketrans({",": " ", ".": ","})) if current() == "ru" else formatted


def timestamp(value, pattern="%d.%m.%Y %H:%M"):
    if current() == "en":
        pattern = pattern.replace("%d.%m.%Y", "%Y-%m-%d")
    return value.strftime(pattern)


@contextmanager
def projection(code):
    """Pin one read snapshot without changing other readers or the UI."""
    token = _projection.set(code)
    try:
        yield
    finally:
        _projection.reset(token)


def current():
    return _projection.get() or _active


@cache
def catalog(code):
    return gettext.translation("marvin", Path(__file__).with_name("locale"), [code], fallback=True)


def tr(context, message):
    return catalog(current()).pgettext(context, message)


class Notice(str):
    """Keep a cached update message readable by the worker and re-renderable by the panel."""

    def __new__(cls, context, source, *values):
        template = catalog(current()).pgettext(context, source)
        message = template.format(*(render(v) for v in values)) if values else template
        value = super().__new__(cls, message)
        value.args = (context, source, *values)
        return value

    def __getnewargs__(self):
        return self.args


def render(value):
    return type(value)(*value.args) if isinstance(value, Notice) else value


def plural(context, singular, multiple, count):
    return catalog(current()).npgettext(context, singular, multiple, count)


_tables = []


def messages(factory):
    """Keep imported label dictionaries current without replacing their identity."""
    labels = factory()
    _tables.append((labels, factory))
    return labels


def refresh():
    for labels, factory in _tables:
        labels.update(factory())


# Descriptor text is part of the module fingerprint. Translate only for display.
@messages
def _descriptors():
    return {
        "Читать факты завершения задач Codex": tr("Descriptors", "Read Codex task completion information"),
        "Передавать задачи внешней модели OpenAI Codex": tr("Descriptors", "Delegate tasks to the external OpenAI Codex model"),
        "Делегирование задач и анализ изображений": tr("Descriptors", "Task delegation and image analysis"),
        "Чтение тестового маркера и состояния ядра": tr("Descriptors", "Read test marker and Core status"),
        "Ответы ChatGPT и квитанции доставки": tr("Descriptors", "ChatGPT responses and delivery receipts"),
        "Проверка хранилищ и чтение результата": tr("Descriptors", "Check storage and read results"),
        "Изменение тестового маркера": tr("Descriptors", "Modify test marker"),
        "Список мониторов и окон Windows": tr("Descriptors", "List Windows monitors and windows"),
        "Однократная передача снимка Windows": tr("Descriptors", "Share one Windows screenshot"),
        "Запрос одного снимка тестового окна": tr("Descriptors", "Request one test window screenshot"),
        "Рабочий стол": tr("Descriptors", "Desktop"),
        "Окна, мониторы и разовые снимки Windows": tr("Descriptors", "Windows, monitors and one-time screenshots"),
        "РАБОЧИЙ СТОЛ": tr("Descriptors", "DESKTOP"),
        "Раскрывать выбранные проекты Dot и сохранять находки исследований": tr("Descriptors", "Share selected projects with Dot and save research findings"),
        "Передавать выбранные значимые события в Dot": tr("Descriptors", "Send selected significant events to Dot"),
        "Передавать разрешённые факты событий из Dot в Codex": tr("Descriptors", "Share permitted event facts from Dot with Codex"),
        "Читать разрешённые агрегаты": tr("Descriptors", "Read permitted aggregates"),
        "Читать опубликованные карточки разрешённых категорий": tr("Descriptors", "Read published cards in allowed categories"),
        "Публиковать брифинги": tr("Descriptors", "Publish briefings"),
        "Доставлять фоновые уведомления": tr("Descriptors", "Deliver background notifications"),
        "Подписка на локальные запросы и ответы": tr("Descriptors", "Subscribe to local requests and replies"),
        "Передавать один тестовый PNG по согласию": tr("Descriptors", "Share one test PNG with consent"),
        "Персональный фоновый ассистент": tr("Descriptors", "Personal background assistant"),
        "Брифинги, запросы и разрешённые события с этого устройства": tr("Descriptors", "Briefings, requests and permitted events from this device"),
        "Чтение состояния источника EDGPT": tr("Descriptors", "Read EDGPT source status"),
        "Управление целью EDGPT и замена буфера обмена названием системы": tr("Descriptors", "Manage EDGPT target and replace clipboard with system name"),
        "Чтение игровых данных и отчётов EDGPT": tr("Descriptors", "Read EDGPT game data and reports"),
        "Чтение и ведение личного справочника EDGPT": tr("Descriptors", "Read and edit EDGPT personal notebook"),
        "Бортовая телеметрия Elite Dangerous": tr("Descriptors", "Elite Dangerous flight telemetry"),
        "Чтение сведений о сервере": tr("Descriptors", "Read server details"),
        "Подготовка и сопровождение операций сервера": tr("Descriptors", "Prepare and manage server operations"),
        "Чтение каталога и схем доступных workflow": tr("Descriptors", "Read catalogue and available workflow schemas"),
        "Запуск зарегистрированных workflow чтения": tr("Descriptors", "Run registered read-only workflows"),
        "Подготовка изменений через workflow": tr("Descriptors", "Prepare changes via workflows"),
        "Команды Linux в активной сессии": tr("Descriptors", "Linux commands in active session"),
        "Состояние системы, процессов и служб": tr("Descriptors", "System, process and service status"),
        "Чтение разрешённых журналов": tr("Descriptors", "Read permitted logs"),
        "Состояние сети и слушающие порты": tr("Descriptors", "Network status and listening ports"),
        "Состояние разрешённых контейнеров": tr("Descriptors", "Permitted container status"),
        "Чтение разрешённых конфигураций": tr("Descriptors", "Read allowed configurations"),
        "Подготовка изменений конфигураций": tr("Descriptors", "Prepare configuration changes"),
        "Подготовка действий со службами": tr("Descriptors", "Prepare service actions"),
        "Подготовка действий с контейнерами": tr("Descriptors", "Prepare container actions"),
        "Процессы и программы, включая пути запуска": tr("Descriptors", "Processes and applications including launch paths"),
        "CMD и PowerShell с локальным подтверждением команды или сессии": tr("Descriptors", "CMD and PowerShell with local command or session approval"),
        "Административные команды с подтверждением и UAC": tr("Descriptors", "Administrator commands with approval and UAC"),
        "Управление приложениями и процессами по плану": tr("Descriptors", "Manage applications and processes according to plan"),
        "Метаданные файлов в разрешённых областях": tr("Descriptors", "File metadata in permitted locations"),
        "Немедленный ресурсоёмкий анализ файлов по запросу MCP": tr("Descriptors", "Immediate resource-intensive file analysis via MCP"),
        "Содержимое файла по разовому согласию": tr("Descriptors", "File contents with one-time consent"),
        "Файловые операции и очистка по плану": tr("Descriptors", "File operations and cleanup according to plan"),
        "Планы системных операций": tr("Descriptors", "System operation plans"),
        "Диагностика оборудования, программ и состояния Windows": tr("Descriptors", "Hardware, software and Windows status diagnostics"),
        "Сетевые адреса, соединения и локальная проверка доступности": tr("Descriptors", "Network addresses, connections and local connectivity checks"),
        "Метаданные событий системного журнала Windows": tr("Descriptors", "Windows System event log metadata"),
        "Система": tr("Descriptors", "System"),
        "Диагностика Windows": tr("Descriptors", "Windows diagnostics"),
        "Оборудование, ресурсы и состояние Windows": tr("Descriptors", "Windows hardware, resources and status"),
    }


def descriptor(label):
    return _descriptors.get(label, label)
