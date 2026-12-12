"""Run the headless Core in the foreground without a network listener."""

import argparse
import asyncio
import json
import signal
import sys
from pathlib import Path


async def serve(core):
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    await core.jobs.start()
    try:
        print(json.dumps({"device_id": core.device_id, "instance_id": core.instance_id}), flush=True)
        await stop.wait()
    finally:
        await core.jobs.stop()


def main():
    parser = argparse.ArgumentParser(description="Запуск ядра Marvin Server")
    parser.add_argument("--profile", required=True, type=Path, help="Отдельный каталог Marvin Server")
    args = parser.parse_args()
    if sys.platform != "linux":
        parser.error("Требуется Linux")

    import pysqlite3 as sql

    from .runtime import open_core

    try:
        with open_core(args.profile) as core:
            asyncio.run(serve(core))
    except BlockingIOError:
        parser.exit(1, "Профиль уже занят.\n")
    except (OSError, ValueError, RuntimeError, sql.Error) as exc:
        parser.exit(1, f"Не удалось запустить или остановить Core ({type(exc).__name__}). "
                       "Проверьте профиль, права, политику доступа и SQLite.\n")


if __name__ == "__main__":
    main()
