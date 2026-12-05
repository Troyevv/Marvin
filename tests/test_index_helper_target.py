import hashlib
import json
import unittest

from marvin.system.index_helper_target import _match_identity


class ProtectedHelperIdentity(unittest.TestCase):
    def test_size_product_protocol_and_contents_bind_the_installed_pair(self):
        image = b"native fixture"
        receipt = dict(product="MarvinFileIndex", protocol=1, version="1.0.0", revision="a" * 40,
                       size=len(image), sha256=hashlib.sha256(image).hexdigest())
        _match_identity(json.dumps(receipt).encode(), image)
        for field, replacement in (("product", "other"), ("version", "2.0.0"), ("protocol", True),
                                   ("sha256", "0" * 64), ("revision", ""), ("size", 0)):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "helper_integrity"):
                _match_identity(json.dumps(receipt | {field: replacement}).encode(), image)
        with self.assertRaisesRegex(ValueError, "helper_integrity"):
            _match_identity(json.dumps(receipt).encode(), image[::-1])
