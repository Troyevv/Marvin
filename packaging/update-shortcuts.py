"""Compare Windows Script Host and the updater's Unicode shell link on this runner."""
import ctypes
import sys
import tempfile
from pathlib import Path

import pythoncom
from win32com.client import Dispatch
from win32com.shell import shell

from marvin.updates.transaction import save_recovery_link


def main():
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary) / "Профиль пилота"
        folder.mkdir()
        executable = folder / "Марвин тест.exe"
        executable.touch()
        legacy = Path(temporary) / "Восстановление Marvin.lnk"
        try:
            host = Dispatch("WScript.Shell")
            wsh = host.CreateShortcut(str(legacy))
            wsh.TargetPath = sys.executable
            wsh.Save()
            print("Windows Script Host created the Cyrillic link:", legacy.is_file(), flush=True)
        except (pythoncom.com_error, AttributeError) as error:
            print("Windows Script Host could not save the Cyrillic link:", getattr(error, "excepinfo", str(error)), flush=True)
        print("Windows ANSI code page:", ctypes.windll.kernel32.GetACP(), flush=True)
        path = folder / "Восстановление Marvin.lnk"
        for _ in range(2):
            save_recovery_link(path, executable, folder)
            link = pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None, pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IShellLink)
            link.QueryInterface(pythoncom.IID_IPersistFile).Load(str(path), 0)
            assert Path(link.GetPath(0)[0]).samefile(executable)
            assert Path(link.GetWorkingDirectory()).samefile(folder)
            assert link.GetArguments() == "-I -m marvin.updates.transaction"
            assert link.GetDescription() == "Восстановление Marvin"
            del link
        print("Unicode folder, filename, executable, working directory and replaced link verified", flush=True)


if __name__ == "__main__":
    main()
