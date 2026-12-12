"""Run the headless Core in the foreground without a network listener."""

import argparse
import json
import signal
import sys
from pathlib import Path
from threading import Event


def main():
    parser = argparse.ArgumentParser(description="Запуск ядра Marvin Server")
    parser.add_argument("--profile", required=True, type=Path, help="Отдельный каталог Marvin Server")
    args = parser.parse_args()
    if sys.platform != "linux":
        parser.error("Требуется Linux")

    import pysqlite3 as sql

    from .runtime import open_core

    stop = Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    try:
        with open_core(args.profile) as core:
            print(json.dumps({"device_id": core.device_id, "instance_id": core.instance_id}), flush=True)
            stop.wait()
    except BlockingIOError:
        parser.exit(1, "Профиль уже занят.\n")
    except (OSError, ValueError, RuntimeError, sql.Error) as exc:
        parser.exit(1, f"Не удалось запустить или остановить Core ({type(exc).__name__}). "
                       "Проверьте профиль, права, политику доступа и SQLite.\n")


if __name__ == "__main__":
    main()
