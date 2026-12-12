"""Run the headless Core in the foreground with local MCP."""

import argparse
import asyncio
import json
import signal
import sys
from pathlib import Path


async def serve(core, port):
    from .transport import local_server

    async with local_server(core, port) as (server, listener):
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
    parser.add_argument("--port", type=int, default=0, help="Порт 127.0.0.1, по умолчанию выбирает ОС")
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("Требуется порт от 0 до 65535")
    if sys.platform != "linux":
        parser.error("Требуется Linux")

    import pysqlite3 as sql

    from .runtime import open_core

    try:
        with open_core(args.profile) as core:
            asyncio.run(serve(core, args.port))
    except BlockingIOError:
        parser.exit(1, "Профиль уже занят.\n")
    except (OSError, ValueError, RuntimeError, sql.Error) as exc:
        parser.exit(1, f"Не удалось запустить или остановить Core ({type(exc).__name__}). "
                       "Проверьте профиль, права, политику, SQLite и порт.\n")


if __name__ == "__main__":
    main()
