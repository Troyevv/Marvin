"""GitHub transport fixture. The archive itself is the stock Windows packager's output."""
import json
import os
from pathlib import Path
import shutil
import sys
lab = Path(os.environ['MARVIN_84_LAB'])
if (lab/'offline').exists():
    raise SystemExit(1)
b = json.loads((lab/'artifact.json').read_text())
head = b['head']
repo = {"full_name":"Troyevv/Marvin"}
path = sys.argv[-1].partition('?')[0].removeprefix("repos/Troyevv/Marvin/")
if path == 'actions/artifacts/7/zip':
    with (lab/'artifact.zip').open('rb') as source:
        shutil.copyfileobj(source, sys.stdout.buffer, 1024**2)
elif path == 'pulls':
    print(json.dumps([dict(number=85,title="Native QA",head=dict(sha=head,repo=repo), merge_commit_sha=None)]))
elif path == 'actions/runs':
    print(json.dumps(dict(workflow_runs=[dict(name=p, path='.github/workflows/'+p+'.yml',id=i,
          head_sha=head, head_repository=repo,pull_requests=[dict(number=85,head=dict(sha=head))],
          conclusion="success",run_number=84,run_attempt=1) for i,p in enumerate(['runtime','windows-package'],1)])))
elif path.endswith('/artifacts'):
    print(json.dumps(dict(artifacts=[dict(id=7,name='Marvin-v0.1.0-acceptance.84-Windows-x64-attempt-1',
          expired=False,digest=b['checksum'],size_in_bytes=b['size'],created_at="2026-12-04T08:00:00Z")])))
else:
    raise SystemExit(1)
