"""Summarise paired data.jsonl from non-ETW jobs, without storing any names."""
from statistics import median
import json
import sys

for src in sys.argv[1:]:
    with open(src, encoding="utf-8") as data:
        rows = [json.loads(line) for line in data]
    assert len(rows) == 16
    for cache in ('cold','warm'):
        group = {m:sorted((r for r in rows if r['mode']==m and r['trial'].endswith(cache)),
                          key=lambda r:r['trial']) for m in 'WP'}
        for mode,series in group.items():
            assert len(series) == 4
            print(series[0]['scale'],cache,mode)
            for key in ('walk','ready','launch_ready','cpu','child_cpu','peak_ws','peak_commit','broker_ws',
                        'opens','pages','summary_ms','children_ms','directories_ms','files_ms',
                        'children_local_ms','directories_local_ms','files_local_ms','directories_first_ms','release_ms'):
                if key in series[0]:
                    divisor = 1048576 if key in ('peak_ws','peak_commit','broker_ws') else 1
                    print(key, round(median(r[key] for r in series)/divisor,4),end='  ')
            print()
        pairs = list(zip(group['W'],group['P'],strict=True))
        for w,p in pairs:
            for key in ('trial','scale','files','dirs','logical','allocated','digest','directories_bytes','files_bytes'):
                assert w[key]==p[key],key
        for name,expr in (
            ('scan',lambda w,p:p['ready']/w['ready']),
            ('protected_vs_engine',lambda w,p:p['launch_ready']/w['ready']),
            ('both_launched',lambda w,p:p['launch_ready']/w['launch_ready']),
            ('with_first_top',lambda w,p:(p['launch_ready']+p['directories_first_ms']/1000)/w['ready']),
        ):
            values=[expr(w,p) for w,p in pairs]
            print(name,[round(x,4) for x in values],round(median(values),4),sum(x<=1.25 for x in values))
