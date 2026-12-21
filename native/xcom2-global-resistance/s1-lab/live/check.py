"""Offline checks for #323. No Windows, SDK or game process is used."""
from pathlib import Path
import hashlib
import subprocess
import sys
import tempfile

live = Path(__file__).resolve().parent
lab = live.parent
expected = {}
for row in (lab / 'sdk-crlf.sha256').read_text().splitlines():
    digest, filename = row.split()
    expected[filename] = digest
seen = set()
with tempfile.TemporaryDirectory() as work:
    for case in ('N02-A', 'N02-B', 'N03', 'N04'):
        staged = Path(work) / case
        subprocess.run([sys.executable, lab / 'stage.py', case, staged], check=True)
        for src in staged.rglob('*.uc'):
            assert hashlib.sha256(src.read_bytes()).hexdigest() == expected[src.name], src
            seen.add(src.name)
        if case == 'N02-B':
            for lang in ('rus', 'int'):
                file = staged / 'GRS1Cash' / 'Localization' / ('GRS1Cash.' + lang)
                assert file.read_bytes().startswith(b'\xff\xfe')
                assert hashlib.sha256(file.read_bytes()).hexdigest().upper() in (
                    live / 'N02/format/trace.txt').read_text(encoding='utf-8')
assert set(expected) == seen
for check in sorted(lab.rglob('check.py')):
    if check.resolve() != Path(__file__).resolve():
        subprocess.run([sys.executable, check], cwd=check.parent, check=True)
print('PASS: all lab and recorded trace checks,', len(seen), 'source hashes and two locales')
