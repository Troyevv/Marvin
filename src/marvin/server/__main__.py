"""Run the headless Core in the foreground with local MCP."""

import argparse
import asyncio
import json
import signal
import sys
from pathlib import Path


async def serve(core, port, systemd, directory=None, provision=False):
    from .n8n.runtime import workflows
    from .transport import local_server

    async with (
        local_server(core, port, systemd=systemd) as (server, listener),
        workflows(core, directory, provision),
    ):
        def stop(*_):
            server.should_exit = True

        # Uvicorn re-raises the captured signal after draining the listener.
        # Return through Jobs.stop and open_core's final audit on either signal.
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, stop)
        listener.listen()
        print(json.dumps({"device_id": core.device_id, "instance_id": core.instance_id,
                          "port": listener.getsockname()[1]}), flush=True)
        await server.serve(sockets=[listener])


def main():
    parser = argparse.ArgumentParser(description="Запуск ядра Marvin Server")
    parser.add_argument("--profile", required=True, type=Path, help="Отдельный каталог Marvin Server")
    parser.add_argument("--systemd", action="store_true", help="LoadCredential=marvin-route, 127.0.0.1:8766")
    parser.add_argument("--port", type=int, help="Автономный порт 127.0.0.1, по умолчанию выбирает ОС")
    parser.add_argument("--workflows", type=Path, help="Доверенный каталог настроек регистрации n8n")
    parser.add_argument("--provision-workflows", action="store_true", help="Только начальная подготовка каталога")
    args = parser.parse_args()
    if args.provision_workflows and not args.workflows:
        parser.error("Укажите --workflows")
    if args.systemd and args.port not in (None, 8766):
        parser.error("Для службы требуется порт 8766")
    port = 8766 if args.systemd else args.port or 0
    if not 0 <= port <= 65535:
        parser.error("Требуется порт от 0 до 65535")
    if sys.platform != "linux":
        parser.error("Требуется Linux")

    import pysqlite3 as sql

    from .runtime import open_core

    try:
        with open_core(args.profile, create=not args.systemd) as core:
            asyncio.run(serve(core, port, args.systemd, args.workflows, args.provision_workflows))
    except BlockingIOError:
        parser.exit(1, "Профиль уже занят.\n")
    except (OSError, ValueError, RuntimeError, sql.Error) as exc:
        parser.exit(1, f"Не удалось запустить или остановить Core ({type(exc).__name__}). "
                       "Проверьте профиль, права, политику, SQLite, порт и секрет маршрута.\n")


if __name__ == "__main__":
    main()
