"""Native regressions for Dot's shared item, input, acknowledgement and lifecycle."""

import os
import subprocess
import sys
import unittest
from pathlib import Path


class SharedDotTest(unittest.TestCase):
    def test_round_trip_and_interruptions(self):
        for profile in ("marvin", "covas"):
            with self.subTest(profile=profile):
                run = subprocess.run(
                    [
                        sys.executable,
                        str(Path(__file__).with_name("dot_companion_evidence.py")),
                        profile,
                    ],
                    env=os.environ
                    | {"QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
                    check=False,
                    capture_output=True,
                    text=True,
                    timeout=45,
                )
                self.assertEqual(run.returncode, 0, run.stderr)
                for marker in (
                    "TypeError:",
                    "ReferenceError:",
                    "Cannot assign",
                    "Binding loop",
                    "is not a type",
                ):
                    self.assertNotIn(marker, run.stderr)
