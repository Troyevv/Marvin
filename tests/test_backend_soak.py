"""Failure checks for the audit harness; not a substitute for the native soak."""
from contextlib import closing
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import pysqlite3 as sql

from backend_soak import verify_backups, verify_collector, verify_ui


class SoakEvidenceChecks(unittest.TestCase):
    def setUp(self):
        self.temporary = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(self.temporary)

    def test_collector_requires_exact_count_and_no_partial_tail(self):
        with patch('marvin.edgpt.acceptance.verify', return_value=(1, 99, 0)):
            with self.assertRaises(AssertionError):
                verify_collector(self.root, self.root, 100)
        with patch('marvin.edgpt.acceptance.verify', return_value=(1, 100, 1)):
            with self.assertRaises(AssertionError):
                verify_collector(self.root, self.root, 100)
        with patch('marvin.edgpt.acceptance.verify', return_value=(1, 100, 0)) as verifier:
            self.assertEqual(verify_collector(self.root, self.root, 100),
                             dict(files=1, records=100, partial=0))
            verifier.assert_called_once_with(self.root, self.root / 'edgpt.sqlite')

    def test_dead_panel_is_rejected_even_with_recent_heartbeat(self):
        with patch('backend_soak.psutil.pid_exists', return_value=False):
            with self.assertRaisesRegex(AssertionError, 'disappeared'):
                verify_ui(self.root, 123, 0)

    def test_live_panel_requires_fresh_heartbeat_after_startup_grace(self):
        path = self.root / 'ui-123.jsonl'
        with (patch('backend_soak.psutil.pid_exists', return_value=True),
              patch('backend_soak.time.monotonic', return_value=100)):
            with self.assertRaisesRegex(AssertionError, 'stale'):
                verify_ui(self.root, 123, 0)
            path.write_text(json.dumps(dict(kind='heartbeat', at=70)) + '\n', encoding='utf8')
            with self.assertRaisesRegex(AssertionError, 'stale'):
                verify_ui(self.root, 123, 0)
            path.write_text(json.dumps(dict(kind='heartbeat', at=95)) + '\n', encoding='utf8')
            verify_ui(self.root, 123, 0)

    def test_succeeded_backup_requires_existing_valid_sqlite_copies(self):
        job = dict(id='synthetic', kind='backup', state='succeeded',
                   result=dict(backup_id='synthetic', databases=['core']))
        path = self.root / 'backups' / 'synthetic' / 'core.sqlite'
        with self.assertRaises(sql.OperationalError):
            verify_backups(self.root, {'synthetic': job})
        self.assertFalse(path.exists(), 'verification must not create a missing backup')
        path.parent.mkdir(parents=True)
        with closing(sql.connect(path)) as db:
            db.execute('CREATE TABLE sentinel(value TEXT)')
            db.commit()
        self.assertEqual(verify_backups(self.root, {'synthetic': job}), 1)
        path.write_bytes(b'not a SQLite database')
        with self.assertRaises(sql.DatabaseError):
            verify_backups(self.root, {'synthetic': job})

    def test_backup_receipt_identity_must_match(self):
        job = dict(id='synthetic', kind='backup', state='succeeded',
                   result=dict(backup_id='different', databases=['core']))
        with self.assertRaisesRegex(AssertionError, 'identity'):
            verify_backups(self.root, {'synthetic': job})


if __name__ == '__main__':
    unittest.main()
