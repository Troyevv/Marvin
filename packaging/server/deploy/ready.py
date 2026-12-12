"""Bounded startup check for systemd. Never forward proxy environment or credentials."""

import time
from http.client import HTTPConnection, HTTPException


def ready():
    conn = HTTPConnection("127.0.0.1", 8766, timeout=1)
    try:
        conn.request("GET", "/readyz")
        return conn.getresponse().status == 200
    except (OSError, HTTPException):
        return False
    finally:
        conn.close()


if __name__ == "__main__":
    deadline = time.monotonic() + 45
    while not ready():
        if time.monotonic() >= deadline:
            raise SystemExit("Marvin Server не готов на 127.0.0.1:8766")
        time.sleep(0.5)
