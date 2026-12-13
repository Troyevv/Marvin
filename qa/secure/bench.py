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
sys.path.insert(0,str(here))
from broker import Probe, RIGHTS

require_ordinary_token()
base = Path(sys.argv[1])
assert base.name == 'permitted' and base.parent == Path(base.anchor)
assert win32api.GetVolumeInformation(base.anchor)[0] == "Marvin analysis QA"
root = base / "lab"
mode, trial = sys.argv[2:4]
if int(sys.argv[4]) == 6144:
    import stress
    stress.run(root, mode, trial)
    sys.exit(0)
scale={512:1,1536:8}[int(sys.argv[4])]
clock = time.perf_counter
cpu = time.process_time
intervals = {}
def tick():
    n=ct.c_longlong()
    assert ct.windll.kernel32.QueryPerformanceCounter(ct.byref(n))
    return n.value

MASK = (1<<64)-1
def fingerprint(path, folder, size, identity=b""):
    h = 2 if folder else 1
    for c in path:
        h = ((h^ord(c))*1099511628211)&MASK
    for b in identity:
        h = ((h^b)*1099511628211)&MASK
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
    digest=identity_digest=0
    for path in root.rglob('*'):
        directory=path.is_dir()
        digest=(digest+fingerprint(str(path.relative_to(root)),directory,0 if directory else path.stat().st_size))&MASK
        st=path.stat()
        identity_digest=(identity_digest+fingerprint(str(path.relative_to(root)),directory,0 if directory else st.st_size,st.st_ino.to_bytes(16,"little")))&MASK
    (here/'truth.json').write_text(json.dumps([files,dirs,logical,digest,identity_digest]))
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

def protected():
    hz=ct.c_longlong()
    assert ct.windll.kernel32.QueryPerformanceFrequency(ct.byref(hz))
    hz=hz.value
    with Probe(root) as b:
        c0=cpu()
        launch=tick()
        b.start()
        pub=tick()
        parent_cpu=cpu()-c0
        handle=int(b.p._handle)
        times=[ct.c_ulonglong() for _ in range(4)]
        assert ct.windll.kernel32.GetProcessTimes(ct.c_void_p(handle),*[ct.byref(t) for t in times])
        child_cpu=sum(t.value for t in times[2:])/1e7
        stats=b.stats.copy()
        start,end,ready=[stats.pop(k) for k in ('start','end','ready')]
        intervals.update(scan=[start,end],pub=[launch,pub])
        out=dict(**stats,launch_ready=(pub-launch)/hz,pid=b.p.pid,broker_pid=os.getpid(),walk=(end-start)/hz,ready=(ready-start)/hz,
                 cpu=child_cpu+parent_cpu,child_cpu=child_cpu,broker_ws=mem(win32api.GetCurrentProcess())['peak_ws'],
                 **mem(handle))
        assert not b.partial and not stats['aliases'] and stats['unique']==stats['allocated'],stats
        b.local_consent('lab',b.local_prompt('lab'),True)
        for k,kind in zip(('summary',*kinds),('summary','C','D','F')):
            times=[]
            begin=tick()
            for _ in range(9):
                sent=[]
                mark=tick()
                b.publish('lab',b.sid,kind,sent.append)
                times.append(tick()-mark)
                page=json.loads(sent[0])
                assert len(page['rows'])=={'summary':0,'C':4,'D':20,'F':20}[kind],kind
            total=sum(r[1] for r in page['rows'])
            save(out,k,times[0],sorted(times)[4],max(times),total,len(sent[0]),begin,tick(),hz)
            if kind!='summary':
                mark=tick()
                b.candidates(kind)
                out[k+'_local_ms']=(tick()-mark)*1000/hz
        b.send(b.sid+' V')
        out['digest'],out['ids']=map(int,b.read())
        mark=tick()
    assert b.p.returncode==0
    out['release_ms']=(tick()-mark)*1000/hz
    return out

if mode=='risks':
    import risks
    risks.run(root)
    root.rename(base/'completed')
elif mode=='bounds':
    import cases
    cases.run(root)
elif mode=='create':
    create()
else:
    truth=json.loads((here/'truth.json').read_text())
    result=reference() if mode=='W' else protected()
    result.update(mode=mode,trial=trial,intervals=intervals,scale=scale)
    print(json.dumps(result),flush=True)
    assert [result[k] for k in ('files','dirs','logical','digest')]==truth[:4],truth
    assert mode=='W' or result['ids']==truth[4],truth
    assert result['allocated']==83361792*scale and result['children_bytes']==truth[2]
    file=here/'data.jsonl'
    if file.exists():
        first=json.loads(file.read_text().splitlines()[0])
        assert all(first[k+'_bytes']==result[k+'_bytes'] for k in kinds)
    with file.open('a') as f:
        print(json.dumps(result),file=f)
