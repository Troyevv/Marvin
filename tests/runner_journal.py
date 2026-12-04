"""One disposable runner receives only an encrypted, previously anonymized journal sample."""
import base64
import json
import os
import shutil
from pathlib import Path
import sys
import time

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import httpx

oaep = padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None)


def seal(key_file, journal, run, receipt):
    key = AESGCM.generate_key(bit_length=256)
    with receipt.open("xb") as f:
        f.write(key)
    nonce = os.urandom(12)
    public = serialization.load_pem_public_key(Path(key_file).read_bytes())
    wrapped = public.encrypt(key, oaep)
    data = AESGCM(key).encrypt(nonce, Path(journal).read_bytes(), run.encode())
    return wrapped + nonce + data


def main():
    if sys.argv[1] == "seal":
        _, _, public, sample, run, output = sys.argv
        Path(output).write_bytes(seal(public, sample, run, Path(output + ".key")))
        return
    root = Path(os.environ["RUNNER_TEMP"])
    secret = root / "journal-private.pem"
    if sys.argv[1] == "evidence":
        receipt = root / "journal-receipt.key"
        archive = shutil.make_archive(str(root / "module-panels"), "zip", root / "module-panels")
        nonce = os.urandom(12)
        encrypted = AESGCM(receipt.read_bytes()).encrypt(nonce, Path(archive).read_bytes(), b"panel-evidence")
        (root / "panels.enc").write_bytes(nonce + encrypted)
        Path(archive).unlink()
        return
    if sys.argv[1] == "key":
        key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
        secret.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                             serialization.NoEncryption()))
        (root / "journal-public.pem").write_bytes(key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
        return
    if sys.argv[1] != "receive":
        raise ValueError("Unknown command")
    run = os.environ["GITHUB_RUN_ID"] + "-" + os.environ["GITHUB_RUN_ATTEMPT"]
    url = f"https://api.github.com/repos/{os.environ['GITHUB_REPOSITORY']}/contents/sample.enc"
    key = serialization.load_pem_private_key(secret.read_bytes(), password=None)
    secret.unlink()
    with httpx.Client(timeout=15) as client:
        for _ in range(90):
            response = client.get(url, params={"ref":"qa-journal-" + run})
            if response.status_code == 404:
                time.sleep(10)
                continue
            response.raise_for_status()
            metadata = response.json()
            if metadata["size"] > 512 * 1024:
                raise ValueError("Sample exceeds acceptance limit")
            raw = base64.b64decode(metadata["content"])
            wrapped = key.key_size // 8
            session_key = key.decrypt(raw[:wrapped], oaep)
            (root / "journal-receipt.key").write_bytes(session_key)
            content = AESGCM(session_key).decrypt(
                raw[wrapped:wrapped+12], raw[wrapped+12:], run.encode())
            if not all(json.loads(line).get("event") for line in content.splitlines()):
                raise ValueError("Invalid journal records")
            (root / "journal-input.log").write_bytes(content)
            return
    raise TimeoutError("No encrypted sample delivered to this runner")


if __name__ == "__main__":
    main()
