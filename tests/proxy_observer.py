"""Bounded observation of a real tunnel-client's HTTP proxy request."""

from collections import deque
import json
import re
import time


EXPECTED_CONNECT = b"CONNECT api.openai.com:443 HTTP/1."


def _first_line(data):
    parts = bytes(data).partition(b"\r\n")[0].split(b" ")
    if (len(parts) == 3 and parts[0] == b"CONNECT"
            and re.fullmatch(rb"HTTP/[0-9]+\.[0-9]+", parts[2])):
        target = "api.openai.com:443" if parts[1] == b"api.openai.com:443" else "<redacted>"
        return "CONNECT " + target + " " + parts[2].decode("ascii")
    return "<redacted>" if data else "<empty>"


def confirm_proxy_connect(observer):
    """Ignore empty TCP probes within one existing six-second deadline.

    A partial or unexpected nonempty request is a failure, not another probe.
    Failure text retains bounded byte counts and a sanitized request line, never
    peer addresses, arbitrary authorities, HTTP headers or credentials.
    """
    deadline = time.monotonic() + 6
    previous_timeout = observer.gettimeout()
    samples = deque(maxlen=32)
    accepted = empty = 0

    def record(data, complete):
        samples.append({"bytes": len(data), "first_line": _first_line(data), "complete": complete})

    def fail(reason):
        evidence = {"accepted": accepted, "empty_probes": empty, "samples": list(samples)}
        raise AssertionError("No CONNECT from the configured tunnel-client; " + reason
                             + "; observations=" + json.dumps(evidence, ensure_ascii=True))

    try:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                fail("six-second deadline expired")
            observer.settimeout(remaining)
            try:
                conn, _ = observer.accept()
            except TimeoutError:
                fail("six-second deadline expired")
            except OSError as exc:
                fail(type(exc).__name__)
            accepted += 1
            with conn:
                data = bytearray()
                read_deadline = min(deadline, time.monotonic() + 2)
                while b"\r\n" not in data:
                    remaining = read_deadline - time.monotonic()
                    if remaining <= 0:
                        record(data, False)
                        fail("CONNECT line read deadline expired")
                    conn.settimeout(remaining)
                    try:
                        chunk = conn.recv(512)
                    except OSError as exc:
                        record(data, False)
                        fail(type(exc).__name__ + " while reading CONNECT")
                    if not chunk:
                        break
                    data.extend(chunk)
                    if len(data) >= 4096 and b"\r\n" not in data:
                        record(data, False)
                        fail("unterminated CONNECT line exceeds limit")
            line, end, _ = bytes(data).partition(b"\r\n")
            record(data, bool(end))
            if not data:
                empty += 1
                continue
            if not end:
                fail("incomplete CONNECT line")
            if not line.startswith(EXPECTED_CONNECT):
                fail("unexpected CONNECT line")
            return
    finally:
        observer.settimeout(previous_timeout)
