"""One-off proof ref; stock workflow, no changes to the PR or shared CI."""
from pathlib import Path
import os
import subprocess
import sys
import unittest

class Native84(unittest.TestCase):
    @unittest.skipUnless(os.environ.get('GITHUB_EVENT_NAME')=='workflow_dispatch' and os.name=='nt','manual Windows runner')
    def test_installed_to_portable_and_recovery(self):
        subprocess.run(['git','fetch','--depth=2','origin','qa/84-native-acceptance'],check=True)
        subprocess.run([sys.executable,str(Path(__file__).parent/'native84/cycle.py')],check=True,timeout=1500)
