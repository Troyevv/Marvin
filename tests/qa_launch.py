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
    with (base/f'{pid}.log').open('a',encoding='utf-8') as f: print('QA',ent,file=f,flush=True)
def facts(pid):
    with closing(win32api.OpenProcess(4096,False,pid)) as h, closing(s.OpenProcessToken(h,8)) as t:
        info=s.GetTokenInformation
        sid=info(t,s.TokenIntegrityLevel)[0]
        return dict(type=info(t,s.TokenElevationType), elevated=info(t,s.TokenElevation), integrity=sid.GetSubAuthority(sid.GetSubAuthorityCount()-1),same_owner=s.ConvertSidToStringSid(info(t,s.TokenUser)[0])==admin.owner(),session=info(t,s.TokenSessionId))
def instrument():
    from marvin import runtime
    runtime.Updates.start=lambda self:None
    if admin.elevated():
        (tx.PROFILE/'private').mkdir(mode=0o700,exist_ok=True)
        (tx.PROFILE/'inherited').mkdir(exist_ok=True)
        import contextlib
        with (base/'access.log').open('w') as f, contextlib.redirect_stdout(f): check_paths()
def run():
    from marvin.core.storage import SCHEMAS,Store
    from marvin.core.component import MSI_SHA256
    from marvin.mcp.policy import PolicyFiles
    from marvin.core.catalog import CATALOG
    app=QCoreApplication([])
    assert tx.installed() and base.name=='zips' and not tx.PROFILE.exists()
    for path in (tx.PROFILE,tx.WORK,session.ROOT): path.mkdir(parents=True)
    tx.write(tx.PROFILE.parent/'initialized.json',dict(profile='user'))
    tx.write(tx.WORK/'preferences.json',dict(channel='Preview',admin=False))
    (tx.PROFILE/'helper-install-declined').write_text(MSI_SHA256)
    tx.write(tx.PROFILE/'settings.json',dict(tunnel_id='tunnel_fixture',connect_at_start=False))
    PolicyFiles(tx.PROFILE/'access-policy.json',CATALOG.bindings).save({'read','system_command','system_command_admin','operations','jobs'})
    for name in SCHEMAS:
        with closing(Store(tx.PROFILE,name)): pass
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0))
        port=sock.getsockname()[1]
    from win32com.shell import shell,shellcon
    import winreg
    assert facts(os.getpid())['type']==3
    def run_value():
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,r'Software\Microsoft\Windows\CurrentVersion\Run') as key:
            try: return winreg.QueryValueEx(key,'MarvinApp')
            except FileNotFoundError: return None
    def stage(label,high,direct=False):
        if direct:
            h=shell.ShellExecuteEx(fMask=shellcon.SEE_MASK_NOCLOSEPROCESS|0x100,lpVerb='runas',lpFile=str(tx.CURRENT/'Marvin.exe'),lpParameters='--port '+str(port),lpDirectory=str(tx.CURRENT),nShow=1)['hProcess']
            h.Close()
        else:
            subprocess.Popen([str(tx.CURRENT/'Marvin.exe'),'--port',str(port)])
        for _ in range(160):
            try:
                status=ipc.request(tx.PROFILE,'status')
                if status.get('ui_pid') and status['mcp']=='listening': break
            except (OSError,ValueError): pass
            time.sleep(.25)
        else:
            print("QA FAILED",label,flush=True)
            print("QA LOG",(base/'access.log').read_text(encoding="utf-8",errors="replace")[-2400:],flush=True)
            print("QA ACTIVE",[(p.pid,p.name()) for p in psutil.process_iter() if p.name() in ('python.exe','Marvin.exe')],flush=True)
            raise RuntimeError('No status')
        pid=status['pid']
        network=[c.pid for c in psutil.net_connections('tcp') if c.laddr.port==port and c.status=='LISTEN']
        state=facts(pid)
        print('QA STAGE',label,pid,network,state,'autostart',status['updates']['autostart'],'admin',status['updates']['admin'],flush=True)
        assert [pid]==network and state['same_owner'] and bool(state['elevated'])==high
        ipc.request(tx.PROFILE,'shutdown')
        for _ in range(160):
            if pid not in psutil.pids(): break
            time.sleep(.25)
        else: raise RuntimeError("runtime not stopped")
    path=tx.WORK/'preferences.json'
    assert not tx.autostart() and run_value() is None
    stage('direct-runas',True,True)
    print("QA ADMIN",(base/'access.log').read_text(encoding='utf-8',errors='replace')[-1800:],flush=True)
    check_paths()
    for name in ['private','inherited']:
        path=tx.PROFILE/name
        print("QA CONTROL",name,can_write(path),flush=True)

def can_write(path):
    try:
        (path/'testfile').write_bytes(b'qa')
        return True
    except OSError as e: return e.winerror
def check_paths():
    import win32file
    for target in [tx.PROFILE,tx.PROFILE/'fixture',tx.PROFILE/'fixture/probe.sqlite',tx.PROFILE/'private',tx.PROFILE/'inherited']:
        try:
            sd=s.GetNamedSecurityInfo(str(target),s.SE_FILE_OBJECT,s.DACL_SECURITY_INFORMATION|s.OWNER_SECURITY_INFORMATION)
            def describe(sid):
                return {'S-1-5-32-544':'Administrators','S-1-5-18':'SYSTEM',admin.owner():'owner'}.get(s.ConvertSidToStringSid(sid),'other')
            acl=sd.GetSecurityDescriptorDacl()
            attrs=[(describe(acl.GetAce(i)[2]),acl.GetAce(i)[0],hex(acl.GetAce(i)[1])) for i in range(acl.GetAceCount())]
            print('QA ACL',target.name,describe(sd.GetSecurityDescriptorOwner()),attrs,flush=True)
            if target.is_dir(): print('QA WRITE',target.name,can_write(target),flush=True)
            else:
                with closing(win32file.CreateFile(str(target),0xc0000000,7,None,3,0,None)): print('QA OPEN',target.name,'rw',flush=True)
        except Exception as e: print('QA DENIED',target.name,type(e).__name__,getattr(e,'winerror',None),flush=True)
if __name__=='__main__': run()
