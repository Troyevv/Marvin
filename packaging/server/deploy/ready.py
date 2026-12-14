"""Bounded startup check for systemd. Never forward proxy environment or credentials."""

import json
import sys
import time
from http.client import HTTPConnection, HTTPException


def ready():
    conn = HTTPConnection("127.0.0.1", 8766, timeout=1)
    try:
        conn.request("GET", "/readyz")
        reply = conn.getresponse()
        if reply.status != 200:
            return False
        data = json.loads(reply.read(4096))
        return (isinstance(data, dict) and data.get("transport") == "loopback"
                and all(data.get(name) is True for name in ("core", "policy", "gateway")))
    except (OSError, HTTPException, ValueError):
        return False
    finally:
        conn.close()


if __name__ == "__main__":
    deadline = time.monotonic() + (120 if sys.argv[1:] == ["--cold-start"] else 45)
    while not ready():
        if time.monotonic() >= deadline:
            raise SystemExit("Marvin Server не готов на 127.0.0.1:8766")
        time.sleep(0.5)
