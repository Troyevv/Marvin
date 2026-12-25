from base64 import b64encode
from unittest import TestCase

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from peer import Pair


class PairTests(TestCase):
    def setUp(self):
        self.pair = Pair()
        self.key = ec.generate_private_key(ec.SECP256R1())
        public = self.key.public_key().public_bytes(serialization.Encoding.DER,
                                                   serialization.PublicFormat.SubjectPublicKeyInfo)
        self.body = {"code": self.pair.code, "key": b64encode(public).decode()}

    def test_once(self):
        challenge = self.pair.request("/pair", self.body)["challenge"]
        with self.assertRaises(ValueError):
            self.pair.request("/pair", self.body)
        signature = self.key.sign(f"marvin-lab-v1/{challenge}".encode(), ec.ECDSA(hashes.SHA256()))
        reply = dict(challenge=challenge, signature=b64encode(signature).decode())
        self.assertTrue(self.pair.request("/verify", reply)["verified"])
        with self.assertRaises(ValueError):
            self.pair.request("/verify", reply)

    def test_reconnect_after_code_expires_requires_original_key_and_fresh_challenge(self):
        with self.assertRaises(ValueError):
            self.pair.request("/resume", {})
        self.test_once()
        self.pair.deadline = 0
        challenge = self.pair.request("/resume", {})["challenge"]

        def sign(key):
            sig = key.sign(f"marvin-lab-resume-v1/{challenge}".encode(), ec.ECDSA(hashes.SHA256()))
            return dict(challenge=challenge, signature=b64encode(sig).decode())

        with self.assertRaises(InvalidSignature):
            self.pair.request("/status", sign(ec.generate_private_key(ec.SECP256R1())))
        response = sign(self.key)
        self.assertTrue(self.pair.request("/status", response)["verified"])
        with self.assertRaises(ValueError):
            self.pair.request("/status", response)
        challenge = self.pair.request("/resume", {})["challenge"]
        self.pair.resume_deadline = 0
        with self.assertRaises(ValueError):
            self.pair.request("/status", sign(self.key))
        self.assertEqual(self.pair.resumed, 1)

    def test_expiry_and_limit(self):
        self.pair.deadline = 0
        with self.assertRaises(ValueError):
            self.pair.request("/pair", self.body)
        self.pair = Pair()
        self.body["code"] = self.pair.code
        for _ in range(5):
            with self.assertRaises(ValueError):
                self.pair.request("/pair", dict(self.body, code="invalid"))
        with self.assertRaises(ValueError):
            self.pair.request("/pair", self.body)
