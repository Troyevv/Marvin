"""One disposable Android Keystore challenge over adb reverse, on loopback only."""
import argparse
from base64 import b64decode
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import secrets
from time import monotonic

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec


class Pair:
    def __init__(self):
        self.code = f"{secrets.randbelow(1_000_000):06}"
        self.deadline = monotonic() + 180
        self.attempts = 0
        self.key = None
        self.challenge = None
        self.done = False
        self.resumed = 0
        self.resume_nonce = None
        self.resume_deadline = 0

    def request(self, path, body):
        if self.done:
            if path == "/resume" and body == {}:
                self.resume_nonce = secrets.token_hex(32)
                self.resume_deadline = monotonic() + 15
                return {"challenge": self.resume_nonce}
            if (path == "/status" and self.resume_nonce and body["challenge"] == self.resume_nonce
                    and monotonic() < self.resume_deadline):
                self.key.verify(b64decode(body["signature"], validate=True),
                                f"marvin-lab-resume-v1/{self.resume_nonce}".encode(), ec.ECDSA(hashes.SHA256()))
                self.resume_nonce = None
                self.resumed += 1
                return {"verified": True}
            raise ValueError
        if monotonic() >= self.deadline:
            raise ValueError
        if path == "/pair" and self.key is None and self.attempts < 5:
            self.attempts += 1
            if not secrets.compare_digest(self.code, body["code"]):
                raise ValueError
            key = serialization.load_der_public_key(b64decode(body["key"], validate=True))
            if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(key.curve, ec.SECP256R1):
                raise ValueError
            self.key = key
            self.challenge = secrets.token_hex(32)
            return {"challenge": self.challenge}
        if path == "/verify" and self.challenge and self.challenge == body["challenge"]:
            self.key.verify(b64decode(body["signature"], validate=True),
                            f"marvin-lab-v1/{self.challenge}".encode(), ec.ECDSA(hashes.SHA256()))
            self.done = True
            return {"verified": True, "message": "Стенд подключён. Ключ устройства подтверждён."}
        raise ValueError


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        try:
            self.connection.settimeout(4)
            length = int(self.headers["Content-Length"])
            if not 0 < length <= 2048:
                raise ValueError
            result = self.server.pair.request(self.path, json.loads(self.rfile.read(length)))
        except (InvalidSignature, ValueError, KeyError, TypeError, TimeoutError):
            self.send_error(403)
            return
        response = json.dumps(result).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(response)))
        self.end_headers()
        self.wfile.write(response)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--qr", type=Path)
    parser.add_argument("--observe", action="store_true", help="keep accepting reconnects for 3 minutes")
    args = parser.parse_args()
    with HTTPServer(("127.0.0.1", 18768), Handler) as server:
        server.timeout = 1
        server.pair = pair = Pair()
        if args.qr:
            import qrcode
            qrcode.make("marvin-lab:" + pair.code).save(args.qr)
        print(pair.code, flush=True)
        while not pair.done and monotonic() < pair.deadline:
            server.handle_request()
        if not pair.done:
            raise SystemExit("expired")
        print("verified", flush=True)
        if args.observe:
            stop = monotonic() + 180
            while monotonic() < stop:
                server.handle_request()
            print("reconnected", pair.resumed, flush=True)
