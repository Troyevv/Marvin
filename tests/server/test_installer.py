import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

DEPLOY = Path(__file__).resolve().parents[2] / "packaging/server/deploy"
with patch.object(sys, "path", [str(DEPLOY), str(DEPLOY / "kit"), *sys.path]):
    import wizard
    import releases
    from common import secret, digest


class InstallerTest(unittest.TestCase):
    def test_profile_requires_explicit_components_and_no_secrets(self):
        self.assertEqual(wizard.profile(dict(schema=1, profile="core")), {"core"})
        for value in (dict(schema=2), dict(schema=1, profile="core", key="fake"),
                      dict(schema=1, profile="core", components=["vpn"]),
                      dict(schema=1, profile="custom", files={"key": "../unsafe"})):
            with self.assertRaises(ValueError):
                wizard.profile(value)
        with self.assertRaises(ValueError):
            secret(Path("relative"))

    def test_manifest_binds_order_version_and_all_bytes(self):
        with tempfile.TemporaryDirectory() as work, patch.object(releases, "run") as verify:
            root = Path(work)
            sha = "a" * 40
            names = ["install.py", f"marvin-server-{sha}.tar.gz", "marvin", "release.json", "Marvin-Forms.cmd"]
            for name in names:
                (root / name).write_text(name)
            (root / names[3]).write_text(json.dumps(dict(platform="debian13-amd64", format=1,
                revision=sha, version="1.0.0", history=[dict(version="1.0.0")])))
            (root / "SHA256SUMS").write_text("".join(f"{digest(root / n)}  {n}\n" for n in names))
            self.assertEqual(releases.metadata(root, "qa")["revision"], sha)
            verify.assert_called_once()
            for name in names:
                path = root / name
                original = path.read_bytes()
                path.write_bytes(b"replaced")
                with self.assertRaises(ValueError):
                    releases.metadata(root, "qa")
                path.write_bytes(original)

    def test_versions(self):
        self.assertGreater(releases.version("0.10.0"), releases.version("0.2.9"))
        for name in ("v1.0.0", "1.02.3", "1.0.0-preview"):
            with self.assertRaises(ValueError):
                releases.version(name)
