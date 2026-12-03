"""Resolve the same Windows Saved Games known folder the game uses."""

import ctypes
import os
from pathlib import Path
from uuid import UUID


def journal_directory():
    override = os.environ.get("ELITE_JOURNAL_DIR")
    if override:
        return Path(override)
    saved = Path.home() / "Saved Games"
    if os.name == "nt":
        guid = ctypes.create_string_buffer(
            UUID("4c5c32ff-bb9d-43b0-b5b4-2d72e54eaaa4").bytes_le
        )
        path = ctypes.c_wchar_p()
        if (
            ctypes.windll.shell32.SHGetKnownFolderPath(
                guid, 0, None, ctypes.byref(path)
            )
            == 0
        ):
            try:
                saved = Path(path.value)
            finally:
                ctypes.windll.ole32.CoTaskMemFree(path)
    return saved / "Frontier Developments" / "Elite Dangerous"
