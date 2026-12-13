"""Check the paired synthetic controls and print the measured intervals in seconds and MiB."""
import json
import sys
from pathlib import Path

MIB=1024**2
sources = [Path(arg) for arg in sys.argv[1:]] or [Path(__file__).with_name('stress.jsonl')]
records=[json.loads(line) for src in sources for line in src.read_text().splitlines()]
assert len(records)==6
for groups in (256,512):
    expected=groups*4353+2
    rows=[r for r in records if r['expected']==expected]
    assert len(rows)==3 and {r['mode'] for r in rows}=={'cold','warm','limit'}
    for r in rows:
        assert r['samples']>0 and r['release_ms']>0
        if r['mode']=='limit':
            assert r['exit']==71 and r['oom'] and r['ready'] is False
            assert 0<r['job_peak']<=r['limit_mib']*MIB==32*MIB
            print(expected,'limit',round(r['fail_s'],4),r['job_peak']/MIB)
            continue
        assert r['private_exclusions']==2 and r['dirs']==groups*257+2
        assert r['files']==groups*4096 and r['dirs']+r['files']==expected
        assert r['logical']==sum(range(17,33))*groups*256
        assert r['opens']==r['dirs']+1 and r['pages']>=r['opens']
        assert 0<r['walk_s']<=r['native_s']<=r['ready_s']<=r['useful_s']
        assert abs(1000*(r['useful_s']-r['ready_s'])-r['first_ms'])<1e-5
        assert r['child_peak_commit']<r['limit_mib']*MIB
        print(expected,r['mode'],*(round(r[key],4) for key in (
              'walk_s','native_s','ready_s','useful_s','first_ms','release_ms','child_cpu_s','host_cpu_s')),
              *(round(r[key]/MIB,2) for key in (
              'child_peak_ws','child_peak_commit','host_peak_ws','host_peak_commit')),
              r['child_handles_sampled'],r['host_handles_sampled'])
