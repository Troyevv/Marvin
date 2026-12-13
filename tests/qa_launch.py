import os, sys, time, subprocess, queue, socket, traceback, json
from types import SimpleNamespace
from pathlib import Path
from uuid import uuid4
from contextlib import closing
base=Path(sys.executable).resolve().parents[3] if 'MarvinApp' in Path(sys.executable).parts else Path(sys.executable).resolve().parents[2]
os.environ['LOCALAPPDATA']=str(base)
os.environ['QT_QPA_PLATFORM']='offscreen'
os.environ['QT_QUICK_BACKEND']='software'
import psutil,win32api,win32security as s
from marvin.updates import transaction as tx, admin
from marvin.core import ipc
from marvin.pr_testing import session
from PySide6.QtCore import QCoreApplication
def mark(pid,ent):
    with (base/f'{pid}.log').open('a') as f: print('QA',ent,file=f,flush=True)
def facts(pid):
    with closing(win32api.OpenProcess(4096,False,pid)) as h, closing(s.OpenProcessToken(h,8)) as t:
        info=s.GetTokenInformation
        sid=info(t,s.TokenIntegrityLevel)[0]
        return dict(type=info(t,s.TokenElevationType), elevated=info(t,s.TokenElevation), integrity=sid.GetSubAuthority(sid.GetSubAuthorityCount()-1),same_owner=s.ConvertSidToStringSid(info(t,s.TokenUser)[0])==admin.owner(),session=info(t,s.TokenSessionId))
def probe(profile):
    pid=os.getpid()
    try:
        from marvin.core.command_plan import CommandPlan, CommandStep
        from marvin.system import command_uac as uac
        from marvin.system.native_directory_scan import require_ordinary_token
        try: require_ordinary_token()
        except PermissionError as e: mark(pid,str(e))
        else: mark(pid,'ordinary token ok')
        for high in (False,True):
            plan=CommandPlan(operation_id=uuid4().hex,profile='a'*64,expires=int(time.time())+15,elevation=high,risk='admin_command' if high else 'user_command',steps=(CommandStep(shell='cmd',command='echo QA',cwd=str(profile),timeout=7),))
            result=uac.dispatch(plan,lambda:None)
            mark(pid,dict(admin=high,outcome=result.status,rc=result.exit_code,ok=result.stdout.strip()=='QA'))
    except Exception: mark(pid,traceback.format_exc())
    finally: (base/f'{pid}.done').touch()
def instrument():
    from marvin import runtime, _windows_launcher
    import threading
    runtime.Updates.start=lambda self:None
    _windows_launcher.show_error=lambda message:mark(os.getpid(),'error '+message)
    admin.choose_test=lambda:(base/'choose-admin').exists()
    orig=runtime.PanelHost.open
    def opened(host):
        orig(host)
        (base/'panel').write_text(host.panel_token)
        threading.Thread(target=probe,args=(host.profile,),daemon=True).start()
    runtime.PanelHost.open=opened
def run():
    from marvin.core.storage import SCHEMAS,Store
    from marvin.core.component import MSI_SHA256
    from marvin.mcp.policy import PolicyFiles
    from marvin.core.catalog import CATALOG
    app=QCoreApplication([])
    assert tx.installed() and base.name=='zips' and not tx.PROFILE.exists()
    for path in (tx.PROFILE,tx.WORK,session.ROOT): path.mkdir(parents=True)
    tx.write(tx.PROFILE.parent/'initialized.json',dict(profile='user'))
    tx.write(tx.WORK/'preferences.json',dict(channel='Preview'))
    (tx.PROFILE/'helper-install-declined').write_text(MSI_SHA256)
    tx.write(tx.PROFILE/'settings.json',dict(tunnel_id='tunnel_fixture',connect_at_start=False))
    PolicyFiles(tx.PROFILE/'access-policy.json',CATALOG.bindings).save({'read'})
    for name in SCHEMAS:
        with closing(Store(tx.PROFILE,name)): pass
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0))
        port=sock.getsockname()[1]
    incoming=queue.Queue()
    seen=[]
    def stage(profile,label):
        for i in range(250):
            try:
                status=ipc.request(profile,'status')
                if status.get('ui_pid') and status['mcp']=='listening' and status['helper']['state'] not in {'checking','installing'}: break
            except (OSError,ValueError): pass
            time.sleep(.25)
        else: raise RuntimeError('No status')
        pid=status['pid']
        network=[c.pid for c in psutil.net_connections('tcp') if c.laddr.port==port and c.status=='LISTEN']
        path=Path(psutil.Process(pid).exe())
        revision=(path.parents[1]/'REVISION.txt').read_text().strip()
        print('QA STAGE',label,pid,network,path.relative_to(base),profile.relative_to(base),revision,facts(pid),flush=True)
        assert [pid]==network and pid not in seen
        seen.append(pid)
        for i in range(200):
            if (base/f'{pid}.done').exists(): break
            time.sleep(.2)
        print((base/f'{pid}.log').read_text(),flush=True)
    def progress(msg):
        print('QA phase',msg,flush=True)
        if msg.startswith('Тестовый режим'):
            stage(next(session.ROOT.glob('session-*/profile')),'test')
            incoming.put(None)
    bundle=base/'test'
    build=SimpleNamespace(pr=208,head='2e5afa23ee566e45765ecd9edc62b07d0f881ac9',revision=(bundle/'REVISION.txt').read_text().strip(),artifact=16689242946,version='acceptance.705')
    try:
        subprocess.Popen([str(tx.CURRENT/'Marvin.exe'),'--port',str(port)])
        stage(tx.PROFILE,'clean')
        with tx.exclusive(session.ROOT/'session.lock'):
            try: session.run_session((build,bundle),incoming,(base/'panel').read_text(),progress)
            finally: stage(tx.PROFILE,'return')
    finally:
        try: ipc.request(tx.PROFILE,'shutdown')
        except Exception: pass
        for f in [tx.DATA/'launcher.log',*base.glob('*.log')]:
            if f.exists(): print('QA log',f.name,f.read_text(encoding='utf8',errors='replace')[-1300:],flush=True)
if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    run()
