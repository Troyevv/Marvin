import os
from pathlib import Path
import struct
import tempfile
import time
import unittest
from unittest.mock import patch

from marvin.system import native_directory_scan as native


def header(*, count=1, done=0, error=0, skipped=0):
    # Independent ABI definition also fixes phase/counter order and header width.
    return struct.pack('<QQIIII10Q', 17, 1000, error, skipped, count, done,
                       10, 20, 30, 40, 50, 500, 6, 7, 8, 9)


def record(name='x.bin', low=23, high=2, flags=6, size=123, allocated=4096):
    raw = name.encode('utf-16le')
    return struct.pack('<HHQQqqqq', len(raw)//2, flags, low, high, size, allocated, -1900, 1200) + raw


def category(name, directory, modified):
    return 'data', False


def ordinary_windows(test):
    required = os.environ.get('MARVIN_REQUIRE_STANDARD_DIAGNOSTICS') == '1'
    if os.name != 'nt' or not Path(native.__file__).with_name('MarvinDirectoryScan.dll').is_file():
        if required:
            test.fail('packaged Windows acceptance requires MarvinDirectoryScan.dll')
        test.skipTest('packaged ordinary Windows reader')
    try:
        native.require_ordinary_token()
    except PermissionError:
        if required:
            test.fail('packaged Windows acceptance requires an ordinary user')
        test.skipTest('the ordinary-user VHDX matrix covers this on elevated runners')


class NativeDirectoryAbi(unittest.TestCase):
    def test_full_page_can_include_eof_and_hidden_child_count(self):
        page = native._decode(header(done=1, skipped=2) + record(), category)
        self.assertEqual((page.job, page.done, page.skipped, page.error), (17, True, 2, 0))
        self.assertEqual(page.rows, [('x.bin', str((2 << 64) + 23), False, 123, 4096, -1900, 1200, 'data', False)])
        self.assertEqual(page.worker_timing_ns['backpressure'], 500)
        self.assertEqual((page.cache_hits, page.cache_misses, page.page_facts, page.live_size_reads), (6, 7, 8, 9))

    def test_unknown_sizes_times_and_terminal_errors(self):
        p = native._decode(header() + record(flags=1, size=0, allocated=-1), category)
        self.assertEqual(p.rows[0][2:7], (True, 0, None, None, None))
        p = native._decode(header(count=0, done=1, error=5), category)
        self.assertTrue(p.done)
        self.assertEqual((p.error, p.rows), (5, []))

    def test_rejects_malformed_records_before_delivery(self):
        for raw in (header(count=129), header(done=2), header(error=5) + record(), header() + record()[:-1],
                    header() + record() + b'!', header() + record(flags=8), header() + record(low=0, high=0),
                    header() + record(name='..'), header() + record(name='bad:stream'),
                    header() + record(name='dir\\secret'), header() + record(name='.private'),
                    header() + record(allocated=-20), header() + record(flags=1)):
            with self.subTest(length=len(raw)), self.assertRaises(ValueError):
                native._decode(raw, category)

    def test_denied_security_context_is_checked_before_library_fallback(self):
        with patch.object(native, 'require_ordinary_token', side_effect=PermissionError('ordinary_token_required')), \
             patch.object(native, '_library') as load:
            with self.assertRaises(PermissionError):
                native.NativeDirectoryScan(None, 'token')
            load.assert_not_called()

    def test_real_regular_token_frame_and_policy(self):
        ordinary_windows(self)
        from marvin.system.file_scope import FileScope
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'root'
            root.mkdir()
            (root / 'normal.txt').write_bytes(b'abc')
            (root / '.hidden').touch()
            scope = FileScope(Path(temp) / 'outside', persist=False)
            token = scope.select(root)
            scanner = native.NativeDirectoryScan(scope, token, workers=2)
            try:
                self.assertTrue(scanner.submit(1, '.', root.stat().st_ino))
                deadline = time.monotonic() + 20
                names = []
                while time.monotonic() < deadline:
                    page = scanner.poll(100)
                    if page is None:
                        continue
                    self.assertEqual(page.error, 0)
                    names.extend(r[:4] for r in page.rows)
                    if page.done:
                        break
                else:
                    self.fail('no directory EOF')
                self.assertEqual(names, [('normal.txt', str((root / 'normal.txt').stat().st_ino), False, 3)])
            finally:
                scanner.close()

    def test_real_sibling_cache_and_hardlink_sizing(self):
        ordinary_windows(self)
        from marvin.system.file_scope import FileScope
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'root'
            root.mkdir()
            folders = [root / name for name in ('warm', 'ordinary', 'link-one', 'link-two')]
            for folder in folders:
                folder.mkdir()
            # At most four worker pages can be held. This first ticket has more
            # than four pages, so all siblings can be admitted before draining.
            for i in range(520):
                (folders[0] / f'entry-{i:04d}').touch()
            (folders[1] / 'simple.bin').write_bytes(b'ordinary metadata')
            link = folders[2] / 'one.bin'
            link.write_bytes(b'linked bytes')
            os.link(link, folders[3] / 'two.bin')
            scope = FileScope(Path(temp) / 'state', persist=False)
            token = scope.select(root)
            scanner = native.NativeDirectoryScan(scope, token, workers=1)
            try:
                for job, folder in enumerate(folders, 1):
                    self.assertTrue(scanner.submit(job, folder.name, folder.stat().st_ino))
                pages = {k: [] for k in range(1, 5)}
                done = set()
                deadline = time.monotonic() + 60
                while len(done) < 4 and time.monotonic() < deadline:
                    page = scanner.poll(200)
                    if page is None:
                        continue
                    self.assertEqual((page.error, page.skipped), (0, 0))
                    pages[page.job].append(page)
                    if page.done:
                        done.add(page.job)
                self.assertEqual(done, set(pages))
                siblings = pages[2] + pages[3] + pages[4]
                self.assertGreater(sum(p.cache_hits for p in siblings), 0)
                self.assertEqual(sum(p.page_facts for p in pages[2]), 1)
                self.assertEqual(sum(p.live_size_reads for p in pages[2]), 0)
                for job in (3, 4):
                    self.assertEqual(sum(p.live_size_reads for p in pages[job]), 1)
                    rows = [row for page in pages[job] for row in page.rows]
                    self.assertEqual([(r[1], r[3]) for r in rows], [(str(link.stat().st_ino), 12)])
            finally:
                scanner.close()
