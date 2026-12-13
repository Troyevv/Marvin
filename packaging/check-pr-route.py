"""One disposable VM. Relay only the GitHub TLS exchanges, never log URLs or headers."""
import os, select, socket, socketserver, sys, tempfile, threading, time, subprocess, json, queue
from pathlib import Path
from unittest.mock import patch
from contextlib import closing
import pysqlite3 as sql
from marvin.core import config, ordinary
from marvin.pr_testing import artifacts, session
from marvin.updates import feed, transaction as tx

build=artifacts.Build.model_validate_json((Path(__file__).parent/'fixture-197.json').read_bytes())
hosts=[]
class Tunnel(socketserver.StreamRequestHandler):
    def handle(self):
        self.connection.settimeout(45)
        stream=self.rfile
        socks=stream.peek(1)[0]==5
        if socks:
            stream.read(stream.read(2)[1])
            self.wfile.write(b'\x05\x00')
            assert stream.read(4)==b'\x05\x01\x00\x03'
            host=stream.read(stream.read(1)[0]).decode('ascii')
            port=int.from_bytes(stream.read(2),'big')
        else:
            method,target,_=stream.readline(500).split()
            assert method==b'CONNECT'
            host,port=target.decode().split(':')
            port=int(port)
            while stream.readline(2048).strip(): pass
        if not (port==443 and (host in ('github.com','api.github.com') or host.endswith(('.githubusercontent.com','.blob.core.windows.net','.actions.githubusercontent.com')))):
            print('QA_OTHER refused outside allowlist',flush=True)
            return
        hosts.append(('socks5' if socks else 'http',host))
        if self.server.deny:
            return
        with socket.create_connection((host,port),timeout=45) as target:
            self.wfile.write(b'\x05\x00\x00\x01\x00\x00\x00\x00\x00\x00' if socks else b'HTTP/1.1 200 Connection established\r\n\r\n')
            pair={self.connection:target,target:self.connection}
            began=time.perf_counter()
            count=0
            while True:
                ready,_,_=select.select(list(pair),[],[],45)
                if not ready:return
                for source in ready:
                    try:
                        block=source.recv(256*1024)
                        if not block:return
                        if source is target and host.endswith(".blob.core.windows.net"):
                            count+=len(block)
                            time.sleep(max(0,began+count/490000-time.perf_counter()))
                        pair[source].sendall(block)
                    except OSError:return

def route(mode):
    hosts.clear()
    config.save(tx.PROFILE,config.Settings(route=config.Route(mode=mode,port=server.server_address[1])))

def full(mode):
    route(mode)
    path=root/(mode+'.zip')
    marks=iter([.5,.95,1])
    threshold=next(marks)
    def report(count,total):
        nonlocal threshold
        if count>=threshold*total:
            print("QA_BYTES",count,"elapsed",round(time.perf_counter()-t,3),flush=True)
            threshold=next(marks,2)
    transfer=artifacts.Transfer(build.size,report)
    with path.open('wb') as transfer.file:
        t=time.perf_counter()
        artifacts.github(f'actions/artifacts/{build.artifact}/zip',transfer)
        seconds=time.perf_counter()-t
    sha=feed.digest(path)
    print('QA_TRANSFER',mode,transfer.received,sha,round(seconds,3),'seconds',round(transfer.received/seconds/10**6,3),'MB/s',hosts,flush=True)
    assert 'sha256:'+sha==build.checksum and transfer.received==build.size
    if mode=='direct':assert not hosts
    else:assert len(set(hosts))>=2 and all(kind==mode for kind,host in hosts)

    assert seconds>600
    artifacts.unpack(build,path,root/'Portable')
    print("QA_VERIFIED",build.version,flush=True)

def run():
    print('QA_SLOW',artifacts.ZIP_IDLE_SECONDS,ordinary.elevated(),flush=True)
    server.deny=False
    os.environ['NO_PROXY']='*'
    full('socks5')

with tempfile.TemporaryDirectory() as temp, socketserver.ThreadingTCPServer(('127.0.0.1',0),Tunnel) as server:
    server.daemon_threads=True
    thread=threading.Thread(target=server.serve_forever,daemon=True)
    thread.start()
    root=Path(temp).resolve()
    tx.PROFILE=root/'user'
    tx.PROFILE.mkdir()
    try:run()
    finally:server.shutdown()
