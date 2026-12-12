"""No endpoint, no credentials, no caller-supplied tree. Synthetic lab only."""
import ctypes as ct
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import win32api
import win32file
import win32process

here = Path(__file__).parent
sys.path.insert(0, str(here / "src"))
from marvin.system.native_directory_scan import require_ordinary_token
from marvin.system.native_file_snapshot import NativeFileSnapshot
from marvin.system.file_scope import FileScope
from marvin.system.snapshot_visibility import SnapshotVisibility

require_ordinary_token()
base = Path(sys.argv[1])
assert base.name == 'permitted' and base.parent == Path(base.anchor)
assert win32api.GetVolumeInformation(base.anchor)[0] == "Marvin analysis QA"
root = base / "lab"
mode, trial = sys.argv[2:4]
scale={512:1,1536:8}[int(sys.argv[4])]
clock = time.perf_counter
cpu = time.process_time
intervals = {}
def tick():
    n=ct.c_longlong()
    assert ct.windll.kernel32.QueryPerformanceCounter(ct.byref(n))
    return n.value

MASK = (1<<64)-1
def fingerprint(path, folder, size):
    h = 2 if folder else 1
    for c in path:
        h = ((h^ord(c))*1099511628211)&MASK
    return ((h^size)*1099511628211)&MASK

def create():
    root.mkdir()
    files = dirs = logical = 0
    def write(parent, name, size):
        nonlocal files, logical
        (parent / name).write_bytes(b'x' * size)
        logical += size
        files += 1
    for branch in range(4):
        top = root / f'b{branch}'
        top.mkdir()
        dirs += 1
        # Broad directories plus deep chains, small directories and empty leaves.
        for i in range(1024*scale):
            write(top, f'f{i}.bin', 2048 + i%1024)
        for g in range(128*scale):
            parent = top / f'g{g}'
            for level in range(8):
                parent.mkdir()
                dirs += 1
                for j in range(2):
                    write(parent, f'p{j}.bin', 4096 + branch*128 + j + level)
                parent = parent / 'sub'
            parent.mkdir()
            dirs += 1
    digest=0
    for path in root.rglob('*'):
        directory=path.is_dir()
        digest=(digest+fingerprint(str(path.relative_to(root)),directory,0 if directory else path.stat().st_size))&MASK
    (here/'truth.json').write_text(json.dumps([files,dirs,logical,digest]))
    print('fixture', files, dirs, logical, flush=True)

def mem(h):
    m = win32process.GetProcessMemoryInfo(h)
    return dict(peak_ws=m["PeakWorkingSetSize"], peak_commit=m["PeakPagefileUsage"])

kinds=('children','directories','files')
def save(out, kind, first, mid, p95, total, length, start, end, hz):
    intervals[kind]=[start,end]
    out.update({kind+'_ms':mid*1000/hz,kind+'_first_ms':first*1000/hz,kind+'_p95_ms':p95*1000/hz,
                kind+'_bytes':total,kind+'_chars':length})

def reference():
    exe='ref.exe' if mode=='W' else 'extract.exe'
    target = here / 'wds.txt'
    target.unlink(missing_ok=True)
    launch=tick()
    with subprocess.Popen([str(here/exe),str(root)],cwd=here) as p:
        try:
            p.wait(timeout=45)
        except subprocess.TimeoutExpired:
            p.kill()
            raise
        assert p.returncode==0, p.returncode
        m=mem(int(p._handle))
    numbers=list(map(int,target.read_text().split()))
    hz,start,end,pub,nf,nd,size,alloc,ticks,opens,pages,sizes,attrs,closed=numbers[:14]
    intervals['scan']=[start,end]
    intervals['pub']=[start,pub]
    out=dict(launch_ready=(pub-launch)/hz,pid=p.pid,walk=(end-start)/hz,ready=(pub-start)/hz,cpu=ticks/1e7,
             files=nf,dirs=nd,logical=size,allocated=alloc,opens=opens,pages=pages,
             sizes=sizes,attrs=attrs,digest=numbers[-1],**m)
    for i,k in enumerate(kinds):
        save(out,k,*numbers[14+7*i:21+7*i],hz)
    return out

def marvin():
    scope=FileScope(here/'outside-profile')
    token=scope.select(root)
    def invalidate(name):
        scan.hide(scan.resolve(name)[0])
        return True
    t,pc=clock(),cpu()
    begin=tick()
    guard=SnapshotVisibility(scope,token,invalidate=invalidate)
    try:
        assert guard.check()['visibility']=='verified'
        opening=tick()
        with NativeFileSnapshot(scope,token,workers=4,requested=True) as scan:
            while True:
                s=scan.status()
                if s['state']=='completed':
                    break
                assert s['state']=='running' and clock()-t<120,s['state']
                time.sleep(.002)
            intervals['scan']=[opening,tick()]
            ready=clock()-t
            intervals['pub']=[begin,tick()]
            out=dict(pid=os.getpid(),walk=s['traversal_ns']/1e9,ready=ready,cpu=cpu()-pc,
                     files=s['files'],dirs=s['directories']-1,logical=s['logical_bytes'],
                     allocated=s['allocated_unique_bytes'],ram=s['memory_peak_bytes'])
            start=clock()
            ticket=guard.begin()
            top=scan.view('children',0,s['revision'],limit=20)
            checked=guard.revalidate_rows(top)
            assert ticket and len(checked['items'])==4 and guard.end(ticket) and guard.reason is None
            out['guarded_page_ms']=(clock()-start)*1000
            assert top['summary']['complete'] and s['error']==0
            for k in kinds:
                times=[]
                start=tick()
                for i in range(21):
                    t=clock()
                    page=scan.view(k,0,s['revision'],limit=20,name_contains='.bin' if k=='files' else '')
                    items=page['items']
                    payload=json.dumps([page['summary']['logical_bytes']]+[[r['path'],r['logical_bytes']] for r in items],separators=(',',':'))
                    total=sum(r['logical_bytes'] for r in items)
                    times.append(clock()-t)
                    assert len(items)==(4 if k=='children' else 20)
                end=tick()
                save(out,k,times[0],sorted(times)[10],sorted(times)[19],total,len(payload),start,end,1)
            digest=0
            for kind in kinds[1:]:
                offset=0
                while offset is not None:
                    page=scan.query(kind,0,s['revision'],offset=offset,limit=100)
                    for item in page['items']:
                        d=item['directory']
                        digest=(digest+fingerprint(item['path'],d,0 if d else item['logical_bytes']))&MASK
                    offset=page['next_offset']
            out['digest']=digest
            out.update(mem(win32api.GetCurrentProcess()))
            return out
    finally:
        guard.close()

if mode=='create':
    create()
else:
    truth=json.loads((here/'truth.json').read_text())
    result=reference() if mode in 'WP' else marvin()
    result.update(mode=mode,trial=trial,intervals=intervals,scale=scale)
    print(json.dumps(result),flush=True)
    assert [result[k] for k in ('files','dirs','logical','digest')]==truth,truth
    assert result['allocated']==83361792*scale and result['children_bytes']==truth[2]
    file=here/'data.jsonl'
    if file.exists():
        first=json.loads(file.read_text().splitlines()[0])
        assert all(first[k+'_bytes']==result[k+'_bytes'] for k in kinds)
    with file.open('a') as f:
        print(json.dumps(result),file=f)
