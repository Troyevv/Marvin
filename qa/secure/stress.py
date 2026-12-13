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
from fixture_policy import Guarded
from egress import Outbox
from packet_tests import receive
import os
import win32job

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


def watermark(h):
    # Optional ProcessHandleCount extended form, only trust a complete response.
    buf=(ct.c_ulong*2)()
    size=ct.c_ulong()
    rc=ct.windll.ntdll.NtQueryInformationProcess(ct.c_void_p(h),20,buf,ct.sizeof(buf),ct.byref(size))
    if rc==0 and size.value==8 and 0<buf[0]<=buf[1]:
        return buf[1]
    return None


class MemorySignal:
    def __init__(self,job):
        kernel=ct.windll.kernel32
        create=kernel.CreateIoCompletionPort
        create.restype=ct.c_void_p
        self.port=create(ct.c_void_p(-1),None,0,1)
        assert self.port
        assoc=(ct.c_void_p*2)(1,self.port)
        assert kernel.SetInformationJobObject(ct.c_void_p(job),7,assoc,ct.sizeof(assoc))

    def observed(self,pid):
        msg,key,value=ct.c_ulong(),ct.c_size_t(),ct.c_void_p()
        while ct.windll.kernel32.GetQueuedCompletionStatus(ct.c_void_p(self.port),
                ct.byref(msg),ct.byref(key),ct.byref(value),500):
            if msg.value==9 and key.value==1 and value.value==pid:
                return True
        return False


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
        for site in ('policy','open','phase'):
            (root/site).mkdir()
        private=root/'policy'/'fixture-private'
        private.write_bytes(b'x'*10007)
        os.link(private,root/'g0'/'dir0'/'alias')
        print('generated',dirs+3,files+2,clock()-t)
        return
    assert mode in ('cold','warm','limit')
    dirs+=2
    low = mode=='limit'
    out = dict(mode=mode,expected=dirs+files,limit_mib=32 if low else 768)
    sm = Sample()
    hz = ct.c_longlong()
    assert ct.windll.kernel32.QueryPerformanceFrequency(ct.byref(hz))
    tx,rx = socket.socketpair()
    with tx,rx:
        tx.setblocking(False)
        rx.settimeout(2)
        b = Guarded(root)
        signal=None
        def observe(p):
            nonlocal signal
            if low:
                signal=MemorySignal(b.job)
            sm.start(p)
        begin = clock()
        host_cpu = time.process_time()
        try:
            try:
                b.start(limit=out['limit_mib'],observe=observe)
            except ValueError:
                if not low or b.p is None or b.live:
                    raise
                code=b.p.wait(5)
                elapsed=clock()-begin
                info=win32job.QueryInformationJobObject(b.job,win32job.JobObjectExtendedLimitInformation)
                out.update(oom=signal.observed(b.p.pid),ready=False,exit=code,fail_s=elapsed,
                           job_peak=info['PeakProcessMemoryUsed'])
                print('limit observation',json.dumps(out))
                assert code==71 and out['oom'] and 0<out['job_peak']<=32<<20
                assert b.permit is None and not hasattr(b,'stats')
            else:
                ready = clock()
                assert not low
                s = b.stats
                assert b.partial and s['policy']==2 and not any(s[k] for k in ('errors','denied','changed','reparse'))
                assert s['files']==files and s['dirs']==dirs and s['aliases']==0
                assert s['logical']==sum(range(17,33))*groups*256
                child_cpu = cpu(sm.h)
                host_ready_cpu = time.process_time()-host_cpu
                b.local_consent('loop',b.local_prompt('loop'),True)
                q=Outbox(b,tx,'loop')
                q.enqueue('D',1)
                assert q.flush_one()=='sent'
                page=receive(rx)
                useful = clock()
                assert len(page['rows'])==20 and page['partial'] and page['logical']==s['logical']
                assert all(size==sum(range(17,33))*256 for _,size in page['rows'])
                out.update(files=files,dirs=dirs,logical=s['logical'],allocated=s['allocated'],
                           pages=s['pages'],opens=s['opens'],walk_s=(s['end']-s['start'])/hz.value,
                           native_s=(s['ready']-s['start'])/hz.value,ready_s=ready-begin,
                           useful_s=useful-begin,first_ms=(useful-ready)*1000,
                           host_ready_cpu_s=host_ready_cpu,child_ready_cpu_s=child_cpu,
                           child_ready_handles=handles(sm.h))
                out.update(child_watermark=watermark(sm.h),host_watermark=watermark(sm.host),
                           private_exclusions=s['policy'])
                out['child_peak_ws'],out['child_peak_commit']=peak(sm.h)
        finally:
            sm.stop.set()
            if sm.thread.ident:
                sm.thread.join()
            closing = clock()
            b.close()
            if signal:
                win32api.CloseHandle(signal.port)
            out['release_ms']=(clock()-closing)*1000
        assert b.p.returncode==(71 if low else 0) and not b.live and b.job is None
        assert sm.samples>0
        out.update(child_cpu_s=cpu(sm.h),host_cpu_s=time.process_time()-host_cpu,
                   samples=sm.samples,child_handles_sampled=sm.max_child,host_handles_sampled=sm.max_host)
        out['host_peak_ws'],out['host_peak_commit']=peak(sm.host)
    print(json.dumps(out),flush=True)
    with (here/'data.jsonl').open('a') as dest:
        print(json.dumps(out),file=dest)
