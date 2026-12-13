"""Measurements on the generator-only, read-only NTFS fixture. No external tunnel."""
import ctypes as ct
import json
import socket
import subprocess
import threading
import time
from pathlib import Path

import win32api
import win32process
from broker import Probe

here = Path(__file__).parent
clock = time.perf_counter


def handles(h):
    n = ct.c_ulong()
    if not ct.windll.kernel32.GetProcessHandleCount(ct.c_void_p(h), ct.byref(n)):
        raise ct.WinError()
    return n.value


def cpu(h):
    t = [ct.c_ulonglong() for _ in range(4)]
    if not ct.windll.kernel32.GetProcessTimes(ct.c_void_p(h), *map(ct.byref,t)):
        raise ct.WinError()
    return sum(i.value for i in t[2:])/1e7


def peak(h):
    m = win32process.GetProcessMemoryInfo(h)
    return m['PeakWorkingSetSize'], m['PeakPagefileUsage']


class Sample:
    def __init__(self):
        self.stop = threading.Event()
        self.max_child = self.max_host = self.samples = 0
        self.host = int(win32api.GetCurrentProcess())
        self.thread = threading.Thread(target=self.collect, daemon=True)

    def start(self,p):
        self.h = int(p._handle)
        self.thread.start()

    def collect(self):
        while not self.stop.is_set():
            try:
                self.max_child = max(self.max_child,handles(self.h))
                self.max_host = max(self.max_host,handles(self.host))
                self.samples += 1
            except OSError:
                return
            self.stop.wait(.004)


def run(root,mode,trial):
    groups = {'one':256,'two':512}[trial]
    dirs,files = groups*257,groups*4096
    if mode == 'populate':
        t = clock()
        subprocess.run([str(here/'seed.exe'),str(root),str(groups)],check=True)
        print('generated',dirs,files,clock()-t)
        return
    assert mode in ('cold','warm','limit')
    low = mode=='limit'
    out = dict(mode=mode,expected=dirs+files,limit_mib=32 if low else 768)
    sm = Sample()
    hz = ct.c_longlong()
    assert ct.windll.kernel32.QueryPerformanceFrequency(ct.byref(hz))
    tx,rx = socket.socketpair()
    with tx,rx:
        tx.setblocking(False)
        rx.settimeout(2)
        b = Probe(root)
        begin = clock()
        host_cpu = time.process_time()
        try:
            try:
                b.start(limit=out['limit_mib'],observe=sm.start)
            except ValueError:
                if not low or b.p is None or b.p.wait(5)!=71 or b.live:
                    raise
                out.update(oom=True,ready=False,exit=71,fail_s=clock()-begin)
                assert b.permit is None and not hasattr(b,'stats')
            else:
                ready = clock()
                assert not low
                s = b.stats
                assert not b.partial and s['files']==files and s['dirs']==dirs and s['aliases']==0
                assert s['logical']==sum(range(17,33))*groups*256
                child_cpu = cpu(sm.h)
                host_ready_cpu = time.process_time()-host_cpu
                b.local_consent('loop',b.local_prompt('loop'),True)
                def write(payload):
                    data=payload.encode()
                    assert tx.send(data)==len(data)
                    tx.shutdown(socket.SHUT_WR)
                b.publish('loop',b.sid,'D',write)
                page=json.loads(rx.makefile('rb').read(8192))
                useful = clock()
                assert len(page['rows'])==20 and not page['partial']
                assert all(size==sum(range(17,33))*256 for _,size in page['rows'])
                out.update(files=files,dirs=dirs,logical=s['logical'],allocated=s['allocated'],
                           pages=s['pages'],opens=s['opens'],walk_s=(s['end']-s['start'])/hz.value,
                           native_s=(s['ready']-s['start'])/hz.value,ready_s=ready-begin,
                           useful_s=useful-begin,first_ms=(useful-ready)*1000,
                           host_ready_cpu_s=host_ready_cpu,child_ready_cpu_s=child_cpu,
                           child_ready_handles=handles(sm.h))
                out['child_peak_ws'],out['child_peak_commit']=peak(sm.h)
        finally:
            sm.stop.set()
            if sm.thread.ident:
                sm.thread.join()
            closing = clock()
            b.close()
            out['release_ms']=(clock()-closing)*1000
        assert b.p.returncode==(71 if low else 0) and not b.live and b.job is None
        assert sm.samples>0
        out.update(child_cpu_s=cpu(sm.h),host_cpu_s=time.process_time()-host_cpu,
                   samples=sm.samples,child_handles_sampled=sm.max_child,host_handles_sampled=sm.max_host)
        out['host_peak_ws'],out['host_peak_commit']=peak(sm.host)
    print(json.dumps(out),flush=True)
    with (here/'data.jsonl').open('a') as dest:
        print(json.dumps(out),file=dest)
