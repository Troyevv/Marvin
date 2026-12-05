"""The Python boundary stays bounded and cannot outlive or bypass its grant."""

import ctypes
from pathlib import PureWindowsPath
import struct
import threading
import unittest
from unittest.mock import Mock, patch

from marvin.system import native_file_snapshot as native


def page(path="folder\\file.bin", *, revision=3, flags=10, allocated=4096):
    encoded = path.encode("utf-16le")
    return (struct.pack("<IIIIQQQ", 40, 1, 1, 0, revision, 1, 1)
            + struct.pack("<8Q2q4I", 7, 2, 42, 0, 100, allocated, 1, 0, 123, 0,
                          flags, 0, len(encoded) // 2, 0) + encoded)


class SnapshotBoundary(unittest.TestCase):
    def setUp(self):
        self.granted = True
        self.scope = Mock(protected=set(), private_roots=set(), volumes={"scope": "volume"})
        self.scope.current.side_effect = self.current
        self.scope.identity_for.return_value = (19, "42")
        self.lib = Mock()
        self.lib.marvin_snapshot_open.side_effect = self.open
        self.lib.marvin_snapshot_control.return_value = 0
        for mocker in (patch.object(native, "require_ordinary_token"),
                       patch.object(native, "_snapshot_library", return_value=self.lib)):
            mocker.start()
            self.addCleanup(mocker.stop)
        self.scan = native.NativeFileSnapshot(self.scope, "scope")
        self.addCleanup(self.scan.close)

    def current(self, token):
        if not self.granted:
            raise PermissionError("scope_revoked")
        return PureWindowsPath("C:/fixture"), {}

    @staticmethod
    def open(*args):
        ctypes.cast(args[-1], ctypes.POINTER(ctypes.c_void_p))[0] = 123
        return 0

    @staticmethod
    def write_page(raw):
        def query(handle, kind, parent, revision, offset, limit, destination, capacity, length):
            ctypes.memmove(destination, raw, len(raw))
            ctypes.cast(length, ctypes.POINTER(ctypes.c_uint32))[0] = len(raw)
            return 0
        return query

    def test_only_a_bounded_page_is_materialized_and_buffer_reused(self):
        self.lib.marvin_snapshot_query.side_effect = self.write_page(page())
        before = ctypes.addressof(self.scan._buffer)
        first = self.scan.query()
        self.assertEqual(first["items"][0]["path"], "folder\\file.bin")
        self.assertEqual(first["items"][0]["file_id"], "42")
        self.assertEqual(first["items"][0]["modified_ns"], 123)
        self.assertIsNone(first["next_offset"])
        self.scan.query("files", parent_id=2, revision=3, limit=1)
        self.assertEqual(ctypes.addressof(self.scan._buffer), before)
        with self.assertRaisesRegex(ValueError, "invalid_snapshot_query"):
            self.scan.query(limit=1_000_000)
        with self.assertRaisesRegex(ValueError, "snapshot_revision_required"):
            self.scan.query(offset=1)
        self.assertEqual(self.lib.marvin_snapshot_query.call_count, 2)

    def test_revocation_before_or_during_a_read_discards_the_page(self):
        self.granted = False
        with self.assertRaises(PermissionError):
            self.scan.query()
        self.lib.marvin_snapshot_query.assert_not_called()
        self.granted = True

        def revoked_during_read(*args):
            self.granted = False
            return self.write_page(page())(*args)

        self.lib.marvin_snapshot_query.side_effect = revoked_during_read
        with self.assertRaises(PermissionError):
            self.scan.query()
        self.scan.cancel()  # A revoked grant must not strand native workers.
        self.scan.close()
        self.lib.marvin_snapshot_close.assert_called_once()

    def test_close_cancels_then_waits_for_inflight_native_call(self):
        entered, release, closed = threading.Event(), threading.Event(), threading.Event()
        failures = []

        def blocked_query(*args):
            entered.set()
            if not release.wait(2):
                raise TimeoutError("test_release")
            self.assertFalse(closed.is_set())
            return self.write_page(page())(*args)

        def query():
            try:
                self.scan.query()
            except BaseException as exc:
                failures.append(exc)

        self.lib.marvin_snapshot_query.side_effect = blocked_query
        self.lib.marvin_snapshot_close.side_effect = lambda _: closed.set()
        reader = threading.Thread(target=query)
        closer = threading.Thread(target=self.scan.close)
        reader.start()
        self.assertTrue(entered.wait(2))
        closer.start()
        self.assertFalse(closed.wait(.02))
        release.set()
        reader.join(2)
        closer.join(2)
        self.assertFalse(reader.is_alive())
        self.assertFalse(closer.is_alive())
        self.assertEqual(failures, [])
        self.assertTrue(closed.is_set())
        with self.assertRaisesRegex(ValueError, "snapshot_closed"):
            self.scan.query()

    def test_revision_error_restarts_pagination_without_retry_loop(self):
        self.lib.marvin_snapshot_query.return_value = 1237
        with self.assertRaises(native.SnapshotChanged):
            self.scan.query(revision=2, offset=1)
        self.lib.marvin_snapshot_query.assert_called_once()

    def test_native_data_cannot_smuggle_absolute_or_escaping_paths(self):
        for path in ("C:\\secret", "\\\\server\\share", "..\\secret", "folder\\..\\secret",
                     "folder/file", "folder\\file:stream", "folder\\NUL", "folder\\"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                native._decode_page(page(path), 100)
        with self.assertRaises(ValueError):
            native._decode_page(page() + b"trailing", 100)

    def test_unknown_allocation_is_not_a_zero(self):
        row = native._decode_page(page(allocated=(1 << 64) - 1), 1)["items"][0]
        self.assertIsNone(row["allocated_bytes"])
        self.assertIsNone(row["created_ns"])


if __name__ == "__main__":
    unittest.main()
