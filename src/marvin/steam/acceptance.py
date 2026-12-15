"""Local PR Testing entry point. Never accepts an API key on the command line."""

import argparse
import base64
import getpass
import json
import re
import sys
import time
from pathlib import Path

from pydantic import ValidationError

from marvin.core import ipc
from marvin.core.config import protect_key
from marvin.pr_testing.session import ROOT

from .fx import Preferences
from .profile import Profile
from .tools import TOOLS


def key():
    if not sys.stdin.isatty():
        raise UsageError("Для ввода нужен локальный терминал")
    value = getpass.getpass("Steam Web API key (Enter — без ключа): ").strip()
    return base64.b64encode(protect_key(value)).decode() if value else None


class UsageError(ValueError):
    """Only static, local instructions may be printed verbatim."""


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse normally echoes unknown arguments, including mistyped secrets.
        flag = message.split(":")[0] if message.startswith("argument --") else ""
        hint = (
            flag.split(" ", 1)[1] if flag and re.fullmatch("argument --[a-z-]+(?:/--[a-z-]+)?", flag) else ""
        )
        raise UsageError(f"Проверьте параметры {hint}".rstrip() + ". Список параметров доступен по --help.")


def explain(exc):
    if isinstance(exc, UsageError):
        return str(exc)
    if isinstance(exc, json.JSONDecodeError):
        return f"Некорректный JSON в --options, строка {exc.lineno}, столбец {exc.colno}. В PowerShell используйте отдельные параметры или --options-file."
    if isinstance(exc, ValidationError):
        return "Проверьте параметры команды, SteamID64, AppID и диапазон дат UTC."
    if isinstance(exc, (ConnectionError, FileNotFoundError)):
        return "Проверьте, что запущена одна копия PR Testing и файл параметров доступен."
    return {
        "source_unavailable": "Включите модуль Steam и проверьте, что задание относится к этой копии.",
        "invalid_argument": "Проверьте AppID, диапазон дат UTC и параметры запроса.",
        "permission_denied": "Проверьте подключение Steam, разрешение источника и принадлежность игры текущему профилю.",
        "not_found": "В доступном снимке нет игры с указанным AppID.",
        "unavailable": "Источник ещё не готов. Проверьте подключение и выполните view.",
        "cursor_expired": "Снимок изменился или курсор истёк. Начните с первой страницы.",
        "queue_full": "Очередь заполнена. Дождитесь завершения текущих заданий.",
        "ipc_size": "Ответ слишком велик. Уменьшите --limit или --achievement-limit.",
    }.get(
        str(exc), "Проверка не завершена. Проверьте состояние Runtime и подключение Steam в тестовой копии."
    )


def parse_args(argv=None):
    parser = Parser(description="Проверка Steam в активной копии Marvin PR Testing", allow_abbrev=False)
    parser.add_argument(
        "action", choices=["connect", "key", "fx", "disconnect", "clear", "sync", "job", "view", "detect"]
    )
    parser.add_argument("target", nargs="?", help="Имя steam_*, источник sync или ID задания job")
    parser.add_argument("--app", "--app-id", type=int, help="Числовой AppID игры")
    parser.add_argument("--wait", type=int, help="Секунды ожидания задания, для sync по умолчанию 30")
    files = parser.add_mutually_exclusive_group()
    files.add_argument("--options", help="JSON с параметрами для view или fx")
    files.add_argument("--options-file", type=Path, help="UTF-8 файл с объектом JSON")
    for name in (
        "query",
        "scope",
        "type",
        "country",
        "currency",
        "sort",
        "direction",
        "played",
        "cursor",
        "achievement-after",
        "status",
        "from",
        "to",
        "bucket",
        "mode",
        "manual",
        "until",
        "adjustment",
    ):
        parser.add_argument("--" + name)
    for name in ("limit", "achievement-limit", "category", "genre"):
        parser.add_argument("--" + name, type=int)
    for name in ("installed", "on-sale", "share-manual"):
        parser.add_argument("--" + name, action=argparse.BooleanOptionalAction)
    for name, flag in (
        ("achievements", "include_achievements"),
        ("price", "include_price"),
        ("estimate", "include_display_estimate"),
    ):
        parser.add_argument(
            "--" + name, "--" + flag.replace("_", "-"), dest=flag, action="store_true", default=None
        )
    args = parser.parse_args(argv)
    if args.app is not None and not 0 < args.app <= 4294967295:
        raise UsageError("Для --app требуется положительный AppID Steam.")
    if args.wait is not None and (args.action not in ("sync", "job") or not 0 <= args.wait <= 300):
        raise UsageError("--wait от 0 до 300 секунд применим к sync и job.")
    if args.action == "view":
        args.target = args.target or "steam_status"
        if args.target not in TOOLS:
            raise UsageError("Укажите инструмент из списка " + ", ".join(TOOLS))
    elif args.action == "sync":
        if args.target not in {
            "library",
            "wishlist",
            "store",
            "news",
            "schema",
            "progress",
            "achievements",
            "fx",
        }:
            raise UsageError(
                "Укажите источник sync — library, wishlist, store, news, achievements, schema, progress или fx."
            )
        if (args.target in {"store", "news", "schema", "progress", "achievements"}) != bool(args.app):
            raise UsageError("--app обязателен только для store, news, achievements, schema и progress.")
    elif args.action == "job":
        if not re.fullmatch("[a-f0-9]{32}", args.target or ""):
            raise UsageError("После job укажите job_id из результата sync.")
    elif args.target:
        raise UsageError("Эта команда не принимает дополнительную цель.")
    flags = {
        k: v
        for k, v in vars(args).items()
        if k not in {"action", "target", "app", "options", "options_file", "wait"} and v is not None
    }
    if args.app and args.action != "sync":
        if args.target in {"steam_get_game", "steam_list_sessions", "steam_get_activity_stats"}:
            flags["game_key"] = f"steam:{args.app}"
        else:
            flags["app_id"] = args.app
    if args.action not in ("view", "fx"):
        if flags or args.options_file or args.options is not None:
            raise UsageError("Параметры чтения и курса применимы только к view и fx.")
        return args
    raw = args.options_file.read_text(encoding="utf-8-sig") if args.options_file else args.options
    options = json.loads(raw) if raw is not None else {}
    if not isinstance(options, dict) or flags.keys() & options.keys():
        raise UsageError("Нужен объект JSON без повторения параметров командной строки.")
    options.update(flags)
    model = Preferences if args.action == "fx" else TOOLS[args.target][0]
    try:
        model.model_validate(options)
    except ValidationError as exc:
        names = {f.alias or k for k, f in model.model_fields.items()}
        fields = sorted(
            {str(e["loc"][0]) for e in exc.errors(include_input=False) if e["loc"] and e["loc"][0] in names}
        )
        hint = ", ".join(
            "--app" if k in {"game_key", "app_id"} else "--" + k.replace("_", "-") for k in fields
        )
        if args.target == "steam_get_game" and not hint:
            hint = "для --estimate нужен --price, для --achievement-after нужен --achievements"
        raise UsageError("Проверьте параметры " + (hint or "для выбранной команды") + ".") from None
    args.options = options
    return args


def job_result(request, identifier, wait):
    end = time.monotonic() + wait
    while True:
        result = request("job", target=identifier)
        if result["state"] not in ("running", "queued") or time.monotonic() >= end:
            return result
        time.sleep(0.5)


def main(argv=None):
    args = parse_args(argv)
    roots = [
        p.parent for p in ROOT.glob("session-*/profile/instance.json") if (p.parent / ".pr-testing").is_file()
    ]
    if len(roots) != 1:
        raise UsageError("Ожидался один активный сеанс PR Testing")
    root = roots[0]

    def request(action, **fields):
        return ipc.request(root, "steam", action=action, **fields)

    if args.action == "connect":
        detected = request("detect")["steam_id"]
        account = input(f"SteamID64 [{detected or 'введите вручную'}]: ").strip() or detected

        def yes(question):
            return input(question + " [y/N] ").strip().lower() == "y"

        library = yes("Получать библиотеку через Steam Web API?")
        folders = []
        if yes("Наблюдать запуски локально?"):
            while folder := input("Корень библиотеки с steamapps, Enter завершает список: ").strip():
                folders.append(folder)
        options = dict(
            steam_id=account,
            library=library,
            activity=bool(folders),
            folders=folders,
            wishlist=yes("Разрешить разовую проверку wishlist по команде sync?"),
            store=yes("Разрешить разовые проверки Store по AppID через sync?"),
            news=yes("Получать официальные новости для известных игр?"),
            alerts=yes("Сохранять локальные уведомления о ценах и релизах?"),
            country=input("Витрина KZ/DE/JP/US [KZ]: ").strip().upper() or "KZ",
            fx={"mode": "auto" if yes("Оценивать KZT в RUB по курсу НБК?") else "off"},
        )
        Profile.model_validate(options)
        if not yes("Сохранить выбор в тестовой копии и начать сбор?"):
            return
        result = request("connect", options=options, sealed=key() if library else None)
    elif args.action == "fx":
        result = request("fx", options=args.options)
    elif args.action == "key":
        result = request("key", sealed=key())
    elif args.action == "sync":
        item = request("sync", target=args.target, app_id=args.app or 0)
        result = job_result(request, item["job_id"], 30 if args.wait is None else args.wait)
    elif args.action == "job":
        result = job_result(request, args.target, args.wait or 0)
    elif args.action == "view":
        result = request("view", target=args.target, options=args.options)
    else:
        if (
            args.action == "clear"
            and input(
                "Отключить и удалить историю текущего аккаунта Steam в тестовой копии? Введите DELETE: "
            )
            != "DELETE"
        ):
            return
        result = request(args.action)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if args.action in ("sync", "job") and result["state"] in {"failed", "interrupted", "cancelled"}:
        raise SystemExit(1)


if __name__ == "__main__":
    from PySide6.QtCore import QCoreApplication

    application = QCoreApplication([])
    try:
        main()
    except Exception as exc:
        sys.exit(explain(exc))
