"""Validate exported measurement rows independently from both native readers."""
import csv
from functools import lru_cache
from heapq import nlargest
from itertools import chain
from pathlib import Path
from statistics import median

@lru_cache(maxsize=2)
def oracle(scale):
    # Recipe arithmetic, not a scan or another path tree.
    wide = [2048+i for i in range(1024)]
    chains = [[sum(4096+128*b+j+d for d in range(level,8) for j in range(2))
               for level in range(9)] for b in range(4)]
    roots = [scale*(sum(wide)+128*seq[0]) for seq in chains]
    parents = chain(roots, *(seq*(scale*128) for seq in chains))
    leaves = (4096+128*b+j+d for b in range(4) for _ in range(scale*128)
              for j in range(2) for d in range(8))
    return dict(files=12288*scale,dirs=4+4608*scale,logical=sum(roots),
                allocated=83361792*scale,children_bytes=sum(roots),
                directories_bytes=sum(nlargest(20,parents)),
                files_bytes=sum(nlargest(20,chain(wide*(4*scale),leaves))))

rows=list(csv.DictReader(Path(__file__).with_name('results.csv').open()))
for run in sorted(set(r['run'] for r in rows)):
    group=[r for r in rows if r['run']==run]
    scale=int(group[0]['files'])//12288
    assert len(group)==32 and len({(r['mode'],r['trial']) for r in group})==32
    assert len({r['digest'] for r in group})==1
    for r in group:
        for k,num in oracle(scale).items():
            assert int(r[k])==num,(run,r['mode'],r['trial'],k,num,r[k])
    for cache in ['cold','warm']:
        def values(mode,key):
            selected=sorted((r for r in group if r['mode']==mode and r['trial'].endswith(cache)),
                            key=lambda r:r['trial'])
            assert len(selected)==4
            return [float(r[key]) for r in selected]
        for m in 'WPMS':
            durations=values(m,'ready')
            first=[s+ms/1000 for s,ms in zip(durations,values(m,'children_first_ms'))]
            print(run,cache,m,'ready',round(median(durations),6),'relative',
                  round(median(durations)/median(values('W','ready')),4),
                  'with first answer',round(median(first),6))
