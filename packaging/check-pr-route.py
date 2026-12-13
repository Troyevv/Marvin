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
        assert port==443 and (host in ('github.com','api.github.com') or host.endswith(('.githubusercontent.com','.blob.core.windows.net','.actions.githubusercontent.com')))
        hosts.append(('socks5' if socks else 'http',host))
        if self.server.deny:
            return
        with socket.create_connection((host,port),timeout=45) as target:
            self.wfile.write(b'\x05\x00\x00\x01\x00\x00\x00\x00\x00\x00' if socks else b'HTTP/1.1 200 Connection established\r\n\r\n')
            pair={self.connection:target,target:self.connection}
            while True:
                ready,_,_=select.select(list(pair),[],[],45)
                if not ready:return
                for source in ready:
                    try:
                        block=source.recv(256*1024)
                        if not block:return
                        pair[source].sendall(block)
                    except OSError:return

def route(mode):
    hosts.clear()
    config.save(tx.PROFILE,config.Settings(route=config.Route(mode=mode,port=server.server_address[1])))

def updates():
    with feed.client() as client:
        response=client.get('https://api.github.com/repos/Troyevv/Marvin/releases?per_page=1')
        print('release metadata HTTP',response.status_code,flush=True)
        if response.status_code==200 and response.json():
            for asset in response.json()[0]['assets']:
                if asset['name']=='marvin-update.json':
                    response=client.get(asset['browser_download_url'])
                    print('release manifest',response.status_code,len(response.history),flush=True)

def full(mode):
    route(mode)
    path=root/(mode+'.zip')
    transfer=artifacts.Transfer(build.size,lambda *_:None)
    with path.open('wb') as transfer.file:
        t=time.perf_counter()
        artifacts.github(f'actions/artifacts/{build.artifact}/zip',transfer)
        seconds=time.perf_counter()-t
    sha=feed.digest(path)
    print('QA_TRANSFER',mode,transfer.received,sha,round(seconds,3),'seconds',round(transfer.received/seconds/10**6,3),'MB/s',hosts,flush=True)
    assert 'sha256:'+sha==build.checksum and transfer.received==build.size
    if mode=='direct':assert not hosts
    else:assert len(set(hosts))>=2 and all(kind==mode for kind,host in hosts)

def preflight():
    dest=root/'Portable'
    artifacts.unpack(build,root/'socks5.zip',dest)
    session.ROOT=root
    session.REPORT=root/'report.json'
    session.ACTIVE=root/'active'
    with closing(sql.connect(tx.PROFILE/'edgpt.sqlite')) as db:
        db.execute('pragma application_id=0x4D5602')
        db.execute('pragma user_version=6')
        db.execute('pragma journal_mode=WAL')
        db.execute('pragma user_version=7')
        before=tx.inventory(tx.PROFILE)
        with patch.object(session.ipc,'request') as ipc, patch.object(session,'restore_product') as restart:
            try:session.run_session((build,dest),queue.Queue(),'x'*64,lambda _:None)
            except session.StorageError as e:
                print('QA_PREFLIGHT',str(e),flush=True)
                assert 'EDGPT' in str(e) and '6' in str(e) and '7' in str(e)
            else:raise AssertionError
            ipc.assert_not_called()
            restart.assert_not_called()
            assert not session.ACTIVE.exists() and tx.inventory(tx.PROFILE)==before
            print('QA_SAFE unchanged profile, no IPC, no restart',flush=True)

def run():
    print('QA_CLIENT',subprocess.check_output(['gh','--version']).decode().splitlines()[0], 'elevated parent',ordinary.elevated(),flush=True)
    for k in list(os.environ):
        if k.upper() in {'HTTP_PROXY','HTTPS_PROXY','NO_PROXY','ALL_PROXY'}:os.environ.pop(k)
    os.environ['NO_PROXY']='*'
    if sys.argv[1]=='before':
        route('socks5')
        server.deny=True
        artifacts.github('actions/artifacts/'+str(build.artifact))
        updates()
        print('QA_BEFORE despite denied configured SOCKS5, reached GitHub, relay connections',hosts,flush=True)
        assert not hosts
        os.environ.pop('NO_PROXY')
        os.environ['HTTPS_PROXY']='http://127.0.0.1:'+str(server.server_address[1])
        for operation in (lambda:artifacts.github('actions/artifacts/'+str(build.artifact)), updates):
            hosts.clear()
            try:operation()
            except Exception as e:print('QA_INHERITED',type(e).__name__,hosts,flush=True)
            assert hosts and hosts[0][0]=='http'
        return
    server.deny=False
    os.environ['HTTPS_PROXY']='http://127.0.0.1:1'
    full('direct')
    full('socks5')
    for mode in ('http','socks5'):
        route(mode)
        artifacts.github('actions/artifacts/'+str(build.artifact))
        print('QA_METADATA',mode,hosts,flush=True)
        assert hosts and hosts[0][0]==mode
        hosts.clear()
        updates()
        print('QA_RELEASE',mode,hosts,flush=True)
        assert hosts and hosts[0][0]==mode
        server.deny=True
        for service,operation in [('PR',lambda:artifacts.github('actions/artifacts/'+str(build.artifact))),('updates',updates)]:
            hosts.clear()
            try:operation()
            except Exception as e:print('QA_DENY',service,mode,type(e).__name__,hosts,flush=True)
            else:raise AssertionError('unexpected direct fallback')
            assert hosts and hosts[0][0]==mode
        server.deny=False
    preflight()

with tempfile.TemporaryDirectory() as temp, socketserver.ThreadingTCPServer(('127.0.0.1',0),Tunnel) as server:
    server.daemon_threads=True
    thread=threading.Thread(target=server.serve_forever,daemon=True)
    thread.start()
    root=Path(temp).resolve()
    tx.PROFILE=root/'user'
    tx.PROFILE.mkdir()
    try:run()
    finally:server.shutdown()
