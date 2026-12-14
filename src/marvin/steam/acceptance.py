"""Local PR Testing entry point. Never accepts an API key on the command line."""

import argparse
import base64
import getpass
import json
import sys

from PySide6.QtCore import QCoreApplication

from marvin.core import ipc
from marvin.core.config import protect_key
from marvin.pr_testing.session import ROOT

from .tools import TOOLS


def key():
    if not sys.stdin.isatty():
        raise ValueError("Для ввода нужен локальный терминал")
    value = getpass.getpass("Steam Web API key (Enter — без ключа): ").strip()
    return base64.b64encode(protect_key(value)).decode() if value else None


def main():
    parser = argparse.ArgumentParser(description="Проверка Steam в активной копии Marvin PR Testing")
    parser.add_argument(
        "action", choices=["connect", "key", "fx", "disconnect", "clear", "sync", "view", "detect"]
    )
    parser.add_argument("target", nargs="?", default="steam_status")
    parser.add_argument("--app", type=int, default=0)
    parser.add_argument("--options", default="{}", help="JSON с параметрами чтения")
    args = parser.parse_args()
    roots = [
        p.parent for p in ROOT.glob("session-*/profile/instance.json") if (p.parent / ".pr-testing").is_file()
    ]
    if len(roots) != 1:
        raise ValueError("Ожидался один активный сеанс PR Testing")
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
        if not yes("Сохранить выбор в тестовой копии и начать сбор?"):
            return
        result = request("connect", options=options, sealed=key() if library else None)
    elif args.action == "fx":
        result = request("fx", options=json.loads(args.options))
    elif args.action == "key":
        result = request("key", sealed=key())
    elif args.action == "sync":
        result = request("sync", target=args.target, app_id=args.app)
    elif args.action == "view":
        if args.target not in TOOLS:
            parser.error("Укажите один из инструментов steam_*")
        result = request("view", target=args.target, options=json.loads(args.options))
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


if __name__ == "__main__":
    application = QCoreApplication([])
    try:
        main()
    except Exception as exc:
        sys.exit(
            f"Проверка не завершена ({type(exc).__name__}). Проверьте профиль и состояние Steam в Marvin."
        )
