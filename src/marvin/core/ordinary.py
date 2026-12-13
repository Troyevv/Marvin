"""Ordinary providers never impersonate a user or change the process token."""

from contextlib import contextmanager
import os


def elevated():
    # Process creation uses the primary token, even during impersonation.
    if os.name != "nt":
        return False
    import win32api
    import win32security as security
    process = security.OpenProcessToken(win32api.GetCurrentProcess(), 8)
    try:
        return bool(security.GetTokenInformation(process, security.TokenElevation))
    finally:
        process.Close()


@contextmanager
def ordinary_access():
    if elevated():
        raise PermissionError("ordinary_token_required")
    yield


def create_process(*args):
    import win32process
    with ordinary_access():
        return win32process.CreateProcess(*args)
