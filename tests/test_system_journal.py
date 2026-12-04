"""Determine read-only NTFS capabilities on the disposable standard Windows account."""
import json
import os
import struct
import tempfile
import unittest
from contextlib import closing
from pathlib import Path


@unittest.skipUnless(os.environ.get("MARVIN_REQUIRE_STANDARD_DIAGNOSTICS") == "1"
                     and os.name == "nt", "Disposable standard Windows account required")
class JournalCapabilities(unittest.TestCase):
    def test_scoped_standard_account(self):
        import ctypes
        import pywintypes
        import win32file

        self.assertFalse(ctypes.windll.shell32.IsUserAnAdmin())
        share = 7  # Permit concurrent reads, writes and renames.
        backup_semantics = 0x02000000  # Directory handle; no backup privilege is requested.
        query, read_unprivileged, enumerate_mft = 0x900F4, 590763, 0x900B3
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            volume = directory.drive
            marker = directory / "capability-test.txt"
            fixture = {}
            with closing(win32file.CreateFile(str(directory), 1, share, None, 3,
                                              backup_semantics, None)) as handle:
                self.assertTrue(handle)
            for label, path, access in [
                    ("volume-zero", "\\\\.\\" + volume, 0),
                    ("root-attributes", volume + "\\", 0x80)]:
                try:
                    handle = win32file.CreateFile(path, access, share, None, 3, backup_semantics, None)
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
                        with closing(win32file.CreateFile(str(marker), 0x80, share, None, 3, 0, None)) as file:
                            record = win32file.DeviceIoControl(file, 0x900EB, struct.pack("<HH", 2, 2), 4096)
                        usn = struct.unpack_from("<q", record, 24)[0]
                        rows = win32file.DeviceIoControl(handle, enumerate_mft,
                            struct.pack("<Qqq", st.st_ino, usn, usn), 4096)
                        result["mft_fixture"] = len(rows) >= 68 and struct.unpack_from("<Q", rows, 16)[0] == st.st_ino
                    except pywintypes.error as exc:
                        result["mft_error"] = exc.winerror
                    # Only the test marker is matched. No other names or IDs are retained.
                    wire = struct.pack("<qIIQQQHH4x", start, 0xffffffff, 0, 0, 0, journal, 2, 2)
                    try:
                        rows = win32file.DeviceIoControl(handle, read_unprivileged, wire, 65536)
                        found = named = False
                        pos = 8
                        while pos + 60 <= len(rows):
                            size, version = struct.unpack_from("<IH", rows, pos)
                            if size < 60 or pos + size > len(rows):
                                break
                            if version == 2 and struct.unpack_from("<Q", rows, pos+8)[0] == st.st_ino:
                                found = True
                                length, offset = struct.unpack_from("<HH", rows, pos+56)
                                named |= rows[pos+offset:pos+offset+length] == marker.name.encode("utf-16le")
                            pos += size
                        result.update(journal_read=True, observed_file_id=found, observed_fixture_name=named)
                    except pywintypes.error as exc:
                        result["read_error"] = exc.winerror
            print("STANDARD_NTFS " + json.dumps(fixture), flush=True)
            self.assertTrue(marker.exists() or all("query_error" in v or "open_error" in v for v in fixture.values()))

