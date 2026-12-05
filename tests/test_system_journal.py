"""Determine read-only NTFS capabilities on the disposable standard Windows account."""

import json
import os
import struct
import tempfile
import unittest
from contextlib import closing
from pathlib import Path


@unittest.skipUnless(
    os.environ.get("MARVIN_REQUIRE_STANDARD_DIAGNOSTICS") == "1" and os.name == "nt",
    "Disposable standard Windows account required",
)
class JournalCapabilities(unittest.TestCase):
    def test_scoped_walk_cost_and_directory_timestamps(self):
        import time
        from marvin.system.disk_scan import scan
        from marvin.system.file_scope import FileScope

        with tempfile.TemporaryDirectory(
            dir=os.environ["MARVIN_TEST_NTFS_ROOT"]
        ) as temp:
            root = Path(temp)
            dirs = [root / f"d{index}" for index in range(32)]
            for folder in dirs:
                folder.mkdir()
                for n in range(64):
                    (folder / f"{n}.bin").write_bytes(b"0123456789")
            scope = FileScope(Path(tempfile.gettempdir()) / "isolated-profile")
            scope.select(root)
            started = time.perf_counter()
            result, _ = scan(scope, scope.selection, ".", lambda: None, lambda n: None)
            legacy = time.perf_counter() - started
            started = time.perf_counter()
            total = 0
            for folder in dirs:
                with (
                    scope.pinned(folder.name, scope.selection, directory=True),
                    os.scandir(folder) as listing,
                ):
                    for entry in listing:
                        total += entry.stat(follow_symlinks=False).st_size
            scoped_walk = time.perf_counter() - started
            self.assertEqual(total, result["logical_bytes"])
            self.assertEqual(result["entries"], 2048)
            before = dirs[0].stat().st_mtime_ns
            (dirs[0] / "0.bin").write_bytes(b"expanded file with the same name")
            print(
                "STANDARD_WALK "
                + json.dumps(
                    dict(
                        entries=2048,
                        directories=32,
                        legacy_seconds=legacy,
                        scoped_metadata_seconds=scoped_walk,
                        parent_mtime_changed=before != dirs[0].stat().st_mtime_ns,
                    )
                ),
                flush=True,
            )

    def test_scoped_standard_account(self):
        import ctypes
        import pywintypes
        import win32file

        self.assertFalse(ctypes.windll.shell32.IsUserAnAdmin())
        share = 7  # Permit concurrent reads, writes and renames.
        backup_semantics = (
            0x02000000  # Directory handle; no backup privilege is requested.
        )
        query, read_unprivileged, enumerate_mft = 0x900F4, 590763, 0x900B3
        with tempfile.TemporaryDirectory(
            dir=os.environ.get("MARVIN_TEST_NTFS_ROOT")
        ) as tmp:
            directory = Path(tmp)
            volume = directory.drive
            marker = directory / "capability-test.txt"
            fixture = {}
            with closing(
                win32file.CreateFile(
                    str(directory), 1, share, None, 3, backup_semantics, None
                )
            ) as handle:
                self.assertTrue(handle)
            for label, path, access in [
                ("volume-zero", "\\\\.\\" + volume, 0),
                ("root-attributes", volume + "\\", 0x80),
            ]:
                try:
                    handle = win32file.CreateFile(
                        path, access, share, None, 3, backup_semantics, None
                    )
                except pywintypes.error as exc:
                    fixture[label] = {"open_error": exc.winerror}
                    continue
                with closing(handle):
                    result = fixture[label] = {}
                    try:
                        data = win32file.DeviceIoControl(handle, query, None, 128)
                        journal, _, start = struct.unpack_from("<Qqq", data)
                    except pywintypes.error as exc:
                        result["query_error"] = exc.winerror
                        continue
                    marker.write_bytes(label.encode())
                    st = marker.stat()
                    # Restrict the enumeration range to the test file's own USN and ID.
                    try:
                        with closing(
                            win32file.CreateFile(
                                str(marker), 0x80, share, None, 3, 0, None
                            )
                        ) as file:
                            record = win32file.DeviceIoControl(
                                file, 0x900EB, struct.pack("<HH", 2, 2), 4096
                            )
                        usn = struct.unpack_from("<q", record, 24)[0]
                        rows = win32file.DeviceIoControl(
                            handle,
                            enumerate_mft,
                            struct.pack("<Qqq", st.st_ino, usn, usn),
                            4096,
                        )
                        result["mft_fixture"] = (
                            len(rows) >= 68
                            and struct.unpack_from("<Q", rows, 16)[0] == st.st_ino
                        )
                    except pywintypes.error as exc:
                        result["mft_error"] = exc.winerror
                    # Only the test marker is matched. No other names or IDs are retained.
                    wire = struct.pack(
                        "<qIIQQQHH4x", start, 0xFFFFFFFF, 0, 0, 0, journal, 2, 2
                    )
                    try:
                        rows = win32file.DeviceIoControl(
                            handle, read_unprivileged, wire, 65536
                        )
                        found = named = False
                        pos = 8
                        while pos + 60 <= len(rows):
                            size, version = struct.unpack_from("<IH", rows, pos)
                            if size < 60 or pos + size > len(rows):
                                break
                            if (
                                version == 2
                                and struct.unpack_from("<Q", rows, pos + 8)[0]
                                == st.st_ino
                            ):
                                found = True
                                length, offset = struct.unpack_from(
                                    "<HH", rows, pos + 56
                                )
                                named |= rows[
                                    pos + offset : pos + offset + length
                                ] == marker.name.encode("utf-16le")
                            pos += size
                        result.update(
                            journal_read=True,
                            observed_file_id=found,
                            observed_fixture_name=named,
                        )
                    except pywintypes.error as exc:
                        result["read_error"] = exc.winerror
            print("STANDARD_NTFS " + json.dumps(fixture), flush=True)
            self.assertTrue(
                marker.exists()
                or all(
                    "query_error" in v or "open_error" in v for v in fixture.values()
                )
            )


class DirectoryEnumeration(unittest.TestCase):
    def test_extended_ntfs_page_retains_128bit_identity_and_unknown_timestamps(self):
        from marvin.system.directory_metadata import directory_page

        def entry(name, fid, attrs, *, more):
            encoded = name.encode("utf-16le")
            length = 88 + len(encoded)
            stride = (length + 7) & ~7
            wire = bytearray(stride)
            struct.pack_into("<II6qII", wire, 0, stride if more else 0, 0,
                             0, 0, 116444736000000001, 0, 100, 16, attrs, len(encoded))
            wire[72:88] = fid.to_bytes(16, "little")
            wire[88:length] = encoded
            return wire

        fid = (1 << 102) + 3
        junction = entry("junction", 1, 0x410, more=True)
        leaf = entry("данные.bin", fid, 0x200, more=False)
        self.assertEqual(list(directory_page(junction + leaf)),
                         [("данные.bin", fid, False, 100, 16, 100, None, True)])
        for bad in (leaf[:87], leaf[:89], bytes([8]) + leaf[1:]):
            with self.subTest(size=len(bad)), self.assertRaises(OSError):
                list(directory_page(bad))

    def test_protected_children_and_old_temp_candidates_under_either_provider(self):
        import time
        from unittest.mock import patch
        from marvin.system.directory_metadata import records
        from marvin.system.file_scope import FileScope

        with tempfile.TemporaryDirectory(dir=os.environ.get("MARVIN_TEST_NTFS_ROOT")) as root:
            root = Path(root).resolve()
            scope = FileScope(root / "private-profile")
            folder = root / "CrashDumps"
            folder.mkdir()
            token = scope.select(root)
            scope.protected.add(folder / "private")
            for name in ("private", ".hidden", "Startup", "keep.txt", "old.TMP", "old.dmp"):
                path = folder / name
                path.write_bytes(b"x")
                old = time.time() - 9 * 86400
                os.utime(path, (old, old))
            with patch.object(tempfile, "tempdir", str(folder)), patch.dict(os.environ, LOCALAPPDATA=str(root)):
                rows = list(records(scope, token, folder.name, lambda: None))
            self.assertEqual({row[0]: (row[7], row[8]) for row in rows}, {
                "keep.txt": ("Документы", False),
                "old.TMP": ("Временные файлы", True),
                "old.dmp": ("Временные файлы", True),
            })

    def test_directory_identity_falls_back_only_for_missing_identity(self):
        from unittest.mock import Mock, patch
        from marvin.system import file_scope

        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            st = directory.stat()
            expected = (st.st_dev, st.st_ino)
            # A provider can return zero for identities it does not expose.
            for unavailable in (None, (0, 7), (17, 0)):
                with self.subTest(unavailable=unavailable), patch.object(
                    file_scope, "handle_identity", return_value=unavailable
                ):
                    self.assertEqual(file_scope._directory_identity(directory, 100), expected)
            path = Mock(spec=Path)
            native = (2**60 + 123, 2**117 + 123456)
            with patch.object(file_scope, "handle_identity", return_value=native):
                self.assertEqual(file_scope._directory_identity(path, 100), native)
            with patch.object(file_scope, "handle_identity", side_effect=PermissionError):
                with self.assertRaises(PermissionError):
                    file_scope._directory_identity(path, 100)
            path.stat.assert_not_called()

    @unittest.skipUnless(os.name == "nt" and os.environ.get("MARVIN_TEST_NTFS_ROOT"),
                         "Requires the native NTFS fixture")
    def test_deep_listing_uses_held_directory_ids_and_rejects_replaced_root(self):
        from unittest.mock import patch
        from marvin.system import file_scope

        with tempfile.TemporaryDirectory(dir=os.environ["MARVIN_TEST_NTFS_ROOT"]) as base:
            base = Path(base).resolve()
            root = base / "granted"
            rel = Path(*[f"d{i}" for i in range(12)])
            leaf = root / rel
            leaf.mkdir(parents=True)
            grants = file_scope.FileScope(base / "profile")
            token = grants.select(root)
            info = leaf.stat(follow_symlinks=False)
            ancestors = set(file_scope.directories(leaf))
            reopened = []
            original_stat = Path.stat

            def count_component_stat(path, *args, **kwargs):
                if path in ancestors and kwargs.get("follow_symlinks") is False:
                    reopened.append(path)
                return original_stat(path, *args, **kwargs)

            with patch.object(Path, "stat", count_component_stat):
                with grants.pinned_listing(str(rel), token) as (folder, handle):
                    self.assertEqual(folder, leaf)
                    self.assertEqual(file_scope.handle_identity(handle), (info.st_dev, info.st_ino))
            self.assertEqual(reopened, [])

            with patch.object(file_scope, "handle_identity", return_value=None), patch.object(
                Path, "stat", count_component_stat
            ):
                with grants.pinned_listing(str(rel), token):
                    pass
            self.assertEqual(set(reopened), ancestors)
            # The already-held handles still protect the private profile boundary.
            (leaf.parent / "core.sqlite").touch()
            (leaf.parent / "settings.json").touch()
            with self.assertRaisesRegex(ValueError, "permission_denied"):
                with grants.pinned_listing(str(rel), token):
                    pass
            root.rename(base / "retired")
            leaf.mkdir(parents=True)
            with self.assertRaisesRegex(ValueError, "stale_target"):
                with grants.pinned_listing(str(rel), token):
                    pass

    @unittest.skipUnless(os.name == "nt", "Native fallback needs Windows filesystem IDs")
    def test_unsupported_driver_falls_back_with_real_ids_but_access_denied_stops(self):
        import ctypes
        from unittest.mock import patch
        from marvin.system import directory_metadata as metadata
        from marvin.system.file_scope import FileScope

        with tempfile.TemporaryDirectory(dir=os.environ.get("MARVIN_TEST_NTFS_ROOT")) as root:
            root = Path(root).resolve()
            scope = FileScope(root / "profile")
            token = scope.select(root)
            leaf = root / "fixture.txt"
            leaf.write_bytes(b"ab")

            def unsupported(*_):
                ctypes.set_last_error(50)
                return 0

            def denied(*_):
                ctypes.set_last_error(5)
                return 0

            with patch.object(metadata, "_directory_query", return_value=unsupported):
                rows = list(metadata.records(scope, token, ".", lambda: None))
                self.assertEqual([(r[0], r[1], r[3]) for r in rows],
                                 [(leaf.name, str(leaf.stat().st_ino), 2)])
            with patch.object(metadata, "_directory_query", return_value=denied):
                with self.assertRaises(PermissionError):
                    list(metadata.records(scope, token, ".", lambda: None))
