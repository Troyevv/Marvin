import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import struct
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, call, patch

from marvin.system import native_directory_scan as native


def header(*, job=17, count=1, done=0, error=0, skipped=0):
    # Independent ABI definition also fixes phase/counter order and header width.
    return struct.pack('<QQIIII10Q', job, 1000, error, skipped, count, done,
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
    def make_scanner(self):
        scope, lib = Mock(), Mock()
        root = Path.cwd()
        scope.current.return_value = root, 'scope'
        scope.identity_for.return_value = 1, 2
        scope.path.return_value = root
        scope.protected, scope.private_roots, scope.volumes = set(), set(), {}
        def open_pool(*args):
            args[-1]._obj.value = 1
            return 0
        lib.marvin_scan_open.side_effect = open_pool
        lib.marvin_scan_submit.return_value = 0
        for mocker in (patch.object(native, 'require_ordinary_token'), patch.object(native, '_library', return_value=lib)):
            mocker.start()
            self.addCleanup(mocker.stop)
        scanner = native.NativeDirectoryScan(scope, 'scope')
        self.addCleanup(scanner.close)
        return scanner, scope, lib

    def test_policy_denial_discards_only_the_affected_ticket(self):
        scanner, scope, lib = self.make_scanner()
        self.assertTrue(scanner.submit(17, 'affected', 3))
        self.assertTrue(scanner.submit(18, 'peer', 4))
        def gate(path, token):
            if path == 'affected':
                raise ValueError('permission_denied')
            return Path.cwd() / path
        scope.path.side_effect = gate
        frames = iter((header() + b'payload withheld', header(job=18, done=1) + record(name='peer.bin'),
                       header(done=1) + b'payload withheld'))
        def read(handle, buffer, capacity, timeout, length):
            frame = next(frames)
            native.c.memmove(buffer, frame, len(frame))
            length._obj.value = len(frame)
            return 0
        lib.marvin_scan_poll.side_effect = read
        denied = scanner.poll()
        self.assertEqual((denied.job, denied.done, denied.rows, denied.error), (17, True, [], 5))
        peer = scanner.poll()
        self.assertEqual((peer.job, peer.done, peer.rows[0][0]), (18, True, 'peer.bin'))
        self.assertIsNone(scanner.poll())
        self.assertEqual(scanner._tickets, {})
        scope.current.side_effect = ValueError('stale_target')
        with self.assertRaisesRegex(ValueError, 'stale_target'):
            scanner.poll()

    def test_poll_reuses_one_buffer_for_data_and_timeouts(self):
        entered, resume = threading.Event(), threading.Event()
        responses = iter((header() + record(name='first.bin'), None, header(done=1) + record(name='last.bin')))
        addresses = []
        def read(handle, buffer, capacity, timeout, length):
            addresses.append(native.c.addressof(buffer))
            raw = next(responses)
            if len(addresses) == 1:
                entered.set()
                self.assertTrue(resume.wait(3))
            if raw is None:
                return 258
            native.c.memmove(buffer, raw, len(raw))
            length._obj.value = len(raw)
            return 0
        with patch.object(native.c, 'create_string_buffer', wraps=native.c.create_string_buffer) as alloc:
            scanner, _, lib = self.make_scanner()
            lib.marvin_scan_poll.side_effect = read
            self.assertTrue(scanner.submit(17, '.', 2))
            with ThreadPoolExecutor(max_workers=1) as pool:
                first = pool.submit(scanner.poll, 2000)
                try:
                    self.assertTrue(entered.wait(3))
                    self.assertIsNone(scanner.poll(0))  # another decoder owns the buffer
                finally:
                    resume.set()
                page = first.result(3)
            self.assertIsNone(scanner.poll(0))  # native queue timeout
            self.assertEqual(scanner.poll(0).rows[0][0], 'last.bin')
            self.assertEqual(page.rows[0][0], 'first.bin')
            self.assertEqual(len(set(addresses)), 1)
            self.assertEqual(alloc.call_args_list.count(call(native._CAPACITY)), 1)

    def test_probe_does_not_open_scanner_or_suppress_token_denial(self):
        with patch.object(native, 'require_ordinary_token'), patch.object(native, '_library') as load:
            self.assertTrue(native.native_available())
            load.return_value.marvin_scan_open.assert_not_called()
            load.side_effect = native.NativeUnavailable()
            self.assertFalse(native.native_available())
        with patch.object(native, 'require_ordinary_token', side_effect=PermissionError), \
             patch.object(native, '_library') as load:
            with self.assertRaises(PermissionError):
                native.native_available()
            load.assert_not_called()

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

    def test_real_cousin_cache_and_hardlink_sizing(self):
        ordinary_windows(self)
        from marvin.system.file_scope import FileScope
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'root'
            root.mkdir()
            folders = [root / name / 'leaf' for name in ('warm', 'ordinary', 'link-one', 'link-two')]
            for folder in folders:
                folder.mkdir(parents=True)
            # At most four worker pages can be held. This first ticket has more
            # than four pages, so all cousins can be admitted before draining.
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
                    self.assertTrue(scanner.submit(job, str(folder.relative_to(root)), folder.stat().st_ino))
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
                cousins = pages[2] + pages[3] + pages[4]
                self.assertGreater(sum(p.cache_hits for p in cousins), 0)
                self.assertEqual(sum(p.page_facts for p in pages[2]), 1)
                self.assertEqual(sum(p.live_size_reads for p in pages[2]), 0)
                for job in (3, 4):
                    self.assertEqual(sum(p.live_size_reads for p in pages[job]), 1)
                    rows = [row for page in pages[job] for row in page.rows]
                    self.assertEqual([(r[1], r[3]) for r in rows], [(str(link.stat().st_ino), 12)])
            finally:
                scanner.close()
