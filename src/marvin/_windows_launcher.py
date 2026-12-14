"""Packaged Windows entry point for the shared application bootstrap."""

from marvin.core.language import entrypoint, tr

import ctypes
import multiprocessing
import os
import sys
import traceback
from pathlib import Path


if __name__ == "__mp_main__" and os.environ.get("MARVIN_QA_PANEL_TRACE"):
    from .ui.startup_trace import begin

    begin(os.environ["MARVIN_QA_PANEL_TRACE"])


@entrypoint
def launch():
    from .core import language
    language.activate(language.system_language())
    log_dir = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Marvin"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / "launcher.log"
    with log_path.open("a", encoding="utf-8", buffering=1) as log:
        sys.stdout = sys.stdout or log
        sys.stderr = sys.stderr or log
        multiprocessing.set_executable(Path(sys.executable).with_name("pythonw.exe"))
        try:
            from .runtime import main
            from .updates.admin import LaunchDenied

            try:
                main()
            except LaunchDenied as exc:
                print(str(exc), file=log)
                show_error(str(exc))
                return 67
        except KeyboardInterrupt:
            return 0
        except SystemExit as exc:
            if not exc.code:
                return 0
            show_error(tr("_windows_launcher", "Check launch options.\n\n{0}").format(log_path))
            return 68
        except Exception:
            traceback.print_exc(file=log)
            if not os.environ.get("MARVIN_UPDATE_PROBE"):
                show_error(tr("_windows_launcher", "Could not start Marvin.\n\n{0}").format(log_path))
            return 67
    return 0


def show_error(message):
    ctypes.windll.user32.MessageBoxW(None, message, "Marvin", 0x10)


if __name__ == "__main__":
    raise SystemExit(launch())
