import hashlib
import os
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

from marvin.core import component


class ComponentTests(unittest.TestCase):
    def setUp(self):
        self.profile = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.manager = component.Components(self.profile)

    def test_shipped_package_matches_ci_pin(self):
        data = component.PACKAGE.read_bytes()
        self.assertEqual(len(data), component.MSI_SIZE)
        self.assertEqual(hashlib.sha256(data).hexdigest(), component.MSI_SHA256)

    def test_decline_restart_and_local_retry(self):
        with (
            patch.object(component, "installed", return_value=False) as installed,
            patch.object(
                component, "install", side_effect=component.ComponentError("declined")
            ) as install,
        ):
            self.manager.prepare(False)
            self.assertTrue(self.manager.status()["retry"])
            other = component.Components(self.profile)
            other.prepare(False)
            self.assertEqual(other.status()["state"], "declined")
            install.assert_called_once()
            installed.side_effect = [False, True, True]
            install.side_effect = None
            other.prepare(True)
            self.assertEqual(other.status()["state"], "ready")
            self.assertFalse(other.deferred.exists())
            component.Components(self.profile).prepare(False)
            self.assertEqual(install.call_count, 2)

    def test_unsafe_existing_target_never_invokes_installer(self):
        with (
            patch.object(
                component, "installed", side_effect=component.ComponentError("unsafe")
            ),
            patch.object(component, "install") as install,
        ):
            self.manager.prepare(True)
        install.assert_not_called()
        self.assertEqual(self.manager.status()["state"], "unsafe")

    def test_unverified_install_does_not_enable_machine_operations(self):
        with (
            patch.object(component, "installed", return_value=False),
            patch.object(component, "install"),
        ):
            self.manager.prepare(False)
            self.assertEqual(self.manager.status()["state"], "verify_failed")
            from marvin.core.elevation import installed_helper

            with self.assertRaisesRegex(ValueError, "helper_unavailable"):
                installed_helper()

    @unittest.skipUnless(os.name == "nt", "Win32 package locking")
    def test_invalid_source_fails_before_installer(self):
        fake = self.profile / "bad.msi"
        fake.write_bytes(b"invalid")
        with (
            patch.object(component, "PACKAGE", fake),
            self.assertRaisesRegex(component.ComponentError, "package_invalid"),
            component.verified_msi(),
        ):
            self.fail("tampered package accepted")

    @unittest.skipUnless(os.name == "nt", "Windows Installer API")
    def test_installer_uac_cancel_preserves_runtime(self):
        for code in (1223, 1602):
            with (
                self.subTest(code=code),
                patch("ctypes.WinDLL") as library,
                patch.object(
                    component,
                    "verified_msi",
                    return_value=nullcontext(component.PACKAGE),
                ),
                patch.object(component, "installed", return_value=False),
            ):
                library.return_value.MsiInstallProductW.return_value = code
                self.manager.prepare(True)
                self.assertEqual(self.manager.status()["state"], "declined")
                self.assertTrue(self.manager.status()["retry"])
