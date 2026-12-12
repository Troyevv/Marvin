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
from marvin.system.native_file_snapshot import NativeFileSnapshot, _snapshot_library
from marvin.system.file_scope import FileScope
from marvin.system.snapshot_visibility import SnapshotVisibility

require_ordinary_token()
base = Path(sys.argv[1])
assert base.name == 'permitted' and base.parent == Path(base.anchor)
assert win32api.GetVolumeInformation(base.anchor)[0] == "Marvin analysis QA"
root = base / "lab"
mode, trial = sys.argv[2:4]
clock = time.perf_counter
cpu = time.process_time
intervals = {}
def tick():
    n=ct.c_longlong()
    assert ct.windll.kernel32.QueryPerformanceCounter(ct.byref(n))
    return n.value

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
        for i in range(1024):
            write(top, f'f{i}.bin', 2048 + i)
        for g in range(128):
            parent = top / f'g{g}'
            for level in range(8):
                parent.mkdir()
                dirs += 1
                for j in range(2):
                    write(parent, f'p{j}.bin', 4096 + branch*128 + j + level)
                parent = parent / 'sub'
            parent.mkdir()
            dirs += 1
    (here/'truth.json').write_text(json.dumps([files,dirs,logical]))
    print('fixture', files, dirs, logical, flush=True)

def mem(h):
    m = win32process.GetProcessMemoryInfo(h)
    return dict(peak_ws=m["PeakWorkingSetSize"], peak_commit=m["PeakPagefileUsage"])

def reference():
    target = here / 'wds.txt'
    target.unlink(missing_ok=True)
    t = clock()
    with subprocess.Popen([str(here/'ref.exe'),str(root)],cwd=here) as p:
        try:
            p.wait(timeout=45)
        except subprocess.TimeoutExpired:
            p.kill()
            raise
        elapsed = clock()-t
        assert p.returncode == 0, p.returncode
        m = mem(int(p._handle))
    hz,start,end,pub,nf,nd,size,alloc,ticks,opens,pages,sizes,attrs,closed = map(int,target.read_text().split())
    intervals['scan']=[start,end]
    intervals['pub']=[start,pub]
    return dict(pid=p.pid,walk=(end-start)/hz, publication=(pub-start)/hz, cpu=ticks/1e7, wall=elapsed,
                files=nf,dirs=nd,logical=size,allocated=alloc,opens=opens,pages=pages,
                sizes=sizes,attrs=attrs,closed=closed,**m)

def io_counts():
    values=(ct.c_uint64*6)()
    if not ct.windll.kernel32.GetProcessIoCounters(ct.c_void_p(-1),ct.byref(values)):
        raise ct.WinError()
    return list(values)[:3]

def disclose(scan, guard, state, kind, maximum=None, parent=0):
    # A time bound for a full current access pass. Never publish anything.
    before = io_counts()
    start,pc = clock(),cpu()
    count = size = 0
    ticket = guard.begin()
    assert ticket is not None and guard.reason is None, guard.reason
    for k in kind:
        offset = 0
        while True:
            page = scan.view(k,parent,revision=state["revision"],offset=offset,limit=maximum or 100)
            checked = guard.revalidate_rows(page)
            assert len(checked["items"]) == len(page["items"]) and guard.end(ticket)
            for item in checked['items']:
                count += 1
                if not item['directory']:
                    size += item['logical_bytes']
            if maximum or page['next_offset'] is None:
                break
            offset = page['next_offset']
    assert guard.end(ticket) and guard.reason is None and scan.status()['revision'] == state['revision']
    return dict(seconds=clock()-start, cpu=cpu()-pc, checked=count, logical=size,
                io=[x-y for x,y in zip(io_counts(),before)])

def grouped(scan,guard,state,parent):
    lib=scan._lib
    lib.lab_cost.argtypes=(ct.c_void_p,ct.c_uint32,ct.c_uint64,ct.POINTER(ct.c_uint64))
    lib.lab_cost.restype=ct.c_uint32
    count=ct.c_uint64()
    calls=lib.lab_count(0)
    pages=lib.lab_count(7)
    start,pc=clock(),cpu()
    ticket=guard.begin()
    assert ticket and guard.reason is None
    with scan._using() as handle:
        code=lib.lab_cost(handle,parent,state['revision'],ct.byref(count))
    assert code==0,code
    assert guard.end(ticket) and guard.reason is None and lib.lab_count(7)==pages
    return dict(seconds=clock()-start,cpu=cpu()-pc,checked=count.value,opens=lib.lab_count(0)-calls)

def experiment(mode):
    lib = _snapshot_library()
    lib.lab_count.restype = ct.c_uint64
    lib.lab_config.restype = None
    lib.lab_config(2 if mode=='N' else 0,dict(A=0,Q=1,P=2,N=1)[mode])
    scope = FileScope(here/'outside-profile')
    token = scope.select(root)
    def invalidate(name):
        scan.hide(scan.resolve(name)[0])
        return True
    before = io_counts()
    t,pc = clock(),cpu()
    begin=tick()
    guard = SnapshotVisibility(scope,token,invalidate=invalidate)
    try:
        assert guard.check()['visibility'] == 'verified', guard.reason
        opening=tick()
        with NativeFileSnapshot(scope,token,workers=4,requested=True) as scan:
            while True:
                state = scan.status()
                if state['state']=='completed':
                    break
                assert state['state']=='running' and clock()-t<120,state['state']
                time.sleep(.002)
            intervals['scan']=[opening,tick()]
            ticket = guard.begin()
            page = scan.view('children',0,state['revision'],limit=50)
            checked = guard.revalidate_rows(page)
            assert len(checked['items'])==4 and guard.end(ticket) and guard.reason is None,guard.reason
            intervals['pub']=[begin,tick()]
            pub,process = clock()-t,cpu()-pc
            assert page['summary']['complete'] and state['error']==0
            keys = 'opens info info_ex normalize file_type markers closed pages batches child_dirs child_files pins final'.split()
            data = dict(pid=os.getpid(),io=[x-y for x,y in zip(io_counts(),before)],walk=state['traversal_ns']/1e9,publication=pub,cpu=process,
                        files=state['files'],dirs=state['directories']-1,logical=state['logical_bytes'],
                        allocated=state['allocated_unique_bytes'],ram=state['memory_peak_bytes'],
                        **mem(win32api.GetCurrentProcess()),**{k:lib.lab_count(i) for i,k in enumerate(keys)},
                        phases={k:v for k,v in state.items() if k.endswith('_ns') or k.startswith('cache_')})
            if mode!='N': assert data['child_files']==12288 and data['child_dirs']==4612
            if mode!='N': assert data['final']==41638 and data['pages']==9230
            if mode=='N':
                node=scan.resolve('b0')[0]
                mark=tick()
                data['full']=grouped(scan,guard,state,0)
                intervals['full']=[mark,tick()]
                mark=tick()
                data['branch']=grouped(scan,guard,state,node)
                intervals['branch']=[mark,tick()]
                mark=tick()
                data['full2']=grouped(scan,guard,state,0)
                intervals['full2']=[mark,tick()]
                assert data['full']['checked']==state['entries']
                assert data['branch']['checked']==state['entries']//4-1
            if mode=='D':
                mark=tick()
                data['rows']=disclose(scan,guard,state,['files'],50)
                intervals['rows']=[mark,tick()]
                node=scan.resolve('b0')[0]
                mark=tick()
                data['branch']=disclose(scan,guard,state,['directories','files'],parent=node)
                intervals['branch']=[mark,tick()]
                mark=tick()
                data['full']=disclose(scan,guard,state,['directories','files'])
                intervals['full']=[mark,tick()]
                assert data['full']['checked']==state['entries'] and data['full']['logical']==state['logical_bytes']
                data['rows2']=disclose(scan,guard,state,['files'],50)
                data['after']=mem(win32api.GetCurrentProcess())
            return data
    finally:
        guard.close()

if mode=='bounds':
    sys.path.insert(0,str(here))
    import boundary
    boundary.check(base)
elif mode=='create':
    create()
else:
    truth=json.loads((here/'truth.json').read_text())
    result=reference() if mode=='W' else experiment(mode)
    result.update(mode=mode, trial=trial, intervals=intervals)
    print(json.dumps(result),flush=True)
    assert [result[k] for k in ('files','dirs','logical')]==truth
    assert result['allocated']==83361792, result['allocated']
    with (here/'data.jsonl').open('a') as f:
        print(json.dumps(result),file=f)
