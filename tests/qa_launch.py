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
            print("QA LOG",(tx.DATA/'launcher.log').read_text(encoding="utf-8",errors="replace")[-2400:],flush=True)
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
    stage('initial-limited',False)
    stage('direct-runas',True,True)
    saved={'admin':True,'channel':'Preview','notifiedVersions':['v0.1.0-preview.100'],'newsSeen':'qa'}
    tx.write(path,saved)
    assert tx.autostart(True)
    try:
        prior=run_value()
        assert prior and admin.requested()
        stage('legacy-setting',True)
        for enabled in (True,False):
            if not enabled: tx.autostart(False)
            before=run_value()
            tx.write(path,saved)
            current=tx.read(path)
            current.pop('admin',None)
            tx.write(path,current)
            assert not admin.requested() and run_value()==before
            print("QA MIGRATION verified settings",enabled,admin.requested(),tx.autostart(),flush=True)
            stage('fixture-remove-admin',False)
            assert tx.autostart()==enabled and run_value()==before
            after=tx.read(path)
            assert after=={k:v for k,v in saved.items() if k!='admin'}
            print('QA MIGRATION old flag removed, HKCU and remaining preferences unchanged',enabled,flush=True)
    finally:
        if tx.autostart(): tx.autostart(False)
if __name__=='__main__': run()
