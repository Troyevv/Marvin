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
async def commands(manager):
    import asyncio
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client
    pid=os.getpid()
    port=int(sys.argv[sys.argv.index('--port')+1])
    profile=manager.profile
    assert profile.is_relative_to(base/'Marvin') and base.name=='zips'
    try:
        from marvin.system.native_directory_scan import require_ordinary_token
        try: require_ordinary_token()
        except PermissionError as e: mark(pid,str(e))
        else: mark(pid,'ordinary token ok')
        async with asyncio.timeout(80), streamable_http_client(f'http://127.0.0.1:{port}/mcp') as (r,w,_), ClientSession(r,w) as c:
            await c.initialize()
            for high in (False,True):
                args=dict(shell='cmd',command='echo QA',cwd=str(profile),elevated=high,timeout=7,idempotency_key='qa-'+uuid4().hex)
                prepared=await c.call_tool("system_prepare_command",args)
                assert not prepared.isError,prepared.content
                oid=prepared.structuredContent['data']['operation_id']
                # Exact disposable fixture as in tests/test_system_commands.py. No decision for any other input.
                ops=manager.jobs.operations
                op=ops.get(oid)
                assert op.plan.elevation==high and len(op.plan.steps)==1
                step=op.plan.steps[0]
                assert (step.shell,step.command,step.cwd,step.timeout)==('cmd','echo QA',str(profile),7)
                ops.decide(oid,op.digest,True)
                manager.jobs.wake.set()
                for _ in range(110):
                    result=await c.call_tool("system_get_command_result",{'operation_id':oid})
                    assert not result.isError,result.content
                    data=result.structuredContent['data']
                    if data['state'] not in ('running','approved','awaiting_approval'): break
                    await asyncio.sleep(.2)
                out=data['output'] or {}
                mark(pid,dict(admin=high,outcome=out.get('status',data['state']),rc=out.get('exit_code'),ok=out.get('stdout','').strip()=='QA'))
    except Exception: mark(pid,traceback.format_exc())
    finally: (base/f'{pid}.done').touch()
def token_probe():
    from marvin.core import ordinary
    import ctypes as c
    from ctypes import wintypes as w
    def details(t):
        sid=s.GetTokenInformation(t,s.TokenIntegrityLevel)[0]
        return dict(kind=s.GetTokenInformation(t,s.TokenType),type=s.GetTokenInformation(t,s.TokenElevationType), elevated=s.GetTokenInformation(t,s.TokenElevation),integrity=sid.GetSubAuthority(sid.GetSubAuthorityCount()-1),same_owner=s.ConvertSidToStringSid(s.GetTokenInformation(t,s.TokenUser)[0])==admin.owner(),session=s.GetTokenInformation(t,s.TokenSessionId))
    pid=os.getpid()
    try:
        mark(pid,('self',facts(pid)))
        if not admin.elevated(): return
        with ordinary.primary() as t: mark(pid,('safer',details(t)))
        with closing(s.OpenProcessToken(win32api.GetCurrentProcess(),10)) as process:
            api=c.WinDLL('advapi32',use_last_error=True)
            out=w.HANDLE()
            n=w.DWORD()
            if api.GetTokenInformation(w.HANDLE(int(process)),19,c.byref(out),c.sizeof(out),c.byref(n)):
                try: mark(pid,('linked',details(out.value)))
                finally: win32api.CloseHandle(out.value)
            else: mark(pid,('linked fail',c.get_last_error()))
    except Exception: mark(pid,traceback.format_exc())
def instrument():
    from marvin import runtime, _windows_launcher
    import threading,asyncio
    token_probe()
    runtime.Updates.start=lambda self:None
    _windows_launcher.show_error=lambda message:mark(os.getpid(),'error '+message)
    mark(os.getpid(),('launch',facts(os.getpid()),admin.elevated()))
    admin.choose_test=lambda:(base/'choose-admin').exists()
    from marvin.system import command_uac as uac
    ordinary=uac._ordinary
    def observe(*args):
        import win32process
        proc=ordinary(*args)
        mark(os.getpid(),('worker',facts(win32process.GetProcessId(proc))))
        return proc
    uac._ordinary=observe
    orig=runtime.Management.connect
    def connected(manager):
        orig(manager)
        async def after_open():
            while not manager.windows.is_alive(): await asyncio.sleep(.1)
            await asyncio.sleep(1)
            await commands(manager)
        manager.probe_task=asyncio.create_task(after_open())
    runtime.Management.connect=connected
def watch_panel(panel):
    from PySide6.QtCore import QTimer
    if not tx.installed(): return
    timer=panel.qa_timer=QTimer(panel)
    def watch():
        if (base/'start').exists() and panel.snapshot.get('updates',{}).get('enabled'):
            (base/'start').unlink()
            mark(os.getpid(),('panel',facts(os.getpid())))
            panel.openPrTesting()
    timer.timeout.connect(watch)
    timer.start(300)
def cycle(panel):
    from PySide6.QtCore import QTimer
    panel.running=True
    def work():
        pid=os.getpid()
        bundle=base/'test'
        build=SimpleNamespace(pr=208,head='2e5afa23ee566e45765ecd9edc62b07d0f881ac9',revision=(bundle/'REVISION.txt').read_text().strip(),artifact=16689242946,version='acceptance.705')
        def progress(msg):
            mark(pid,('phase',msg,facts(pid)))
            if msg.startswith('Тестовый режим'):
                (base/'testing').touch()
        try:
            mark(pid,('coord',facts(pid)))
            from marvin.core.ordinary import OrdinaryChild
            import shutil
            gh=shutil.which("gh.exe")
            if gh:
                r=OrdinaryChild([gh,'--version'],os.environ.copy(),Path(gh).parent).capture(10)
                mark(pid,('download child gh --version',r.returncode,facts(pid)))
            orig=session.launch_test
            def observe(*args):
                child=orig(*args)
                mark(pid,('child',child.pid,facts(child.pid)))
                return child
            session.launch_test=observe
            session.run_session((build,bundle),panel.incoming,panel.token,progress)
        except Exception: mark(pid,traceback.format_exc())
        finally: (base/'returned').touch()
    panel.background(work)
    def check():
        if (base/'returned').exists():
            panel.running=False
            QCoreApplication.quit()
        elif (base/'finish').exists():
            (base/'finish').unlink()
            panel.restore()
    timer=panel.qa_timer=QTimer(panel)
    timer.timeout.connect(check)
    timer.start(200)
def run():
    from marvin.core.storage import SCHEMAS,Store
    from marvin.core.component import MSI_SHA256
    from marvin.mcp.policy import PolicyFiles
    from marvin.core.catalog import CATALOG
    app=QCoreApplication([])
    if facts(os.getpid())['type']==3:
        from win32com.shell import shell,shellcon
        import win32event, win32process
        h=shell.ShellExecuteEx(fMask=shellcon.SEE_MASK_NOCLOSEPROCESS|0x100,lpVerb='runas',lpFile=sys.executable,lpParameters=subprocess.list2cmdline(['-I',str(Path(__file__).resolve())]),lpDirectory=str(base),nShow=1)['hProcess']
        assert win32event.WaitForSingleObject(h,540000)==0
        print((base/'outer.txt').read_text(encoding='utf-8'),flush=True)
        assert not win32process.GetExitCodeProcess(h)
        return
    print('QA ACCOUNT',facts(os.getpid()),flush=True)
    assert tx.installed() and base.name=='zips' and not tx.PROFILE.exists()
    for path in (tx.PROFILE,tx.WORK,session.ROOT): path.mkdir(parents=True)
    tx.write(tx.PROFILE.parent/'initialized.json',dict(profile='user'))
    tx.write(tx.WORK/'preferences.json',dict(channel='Preview',admin=facts(os.getpid())['type']==3))
    (tx.PROFILE/'helper-install-declined').write_text(MSI_SHA256)
    tx.write(tx.PROFILE/'settings.json',dict(tunnel_id='tunnel_fixture',connect_at_start=False))
    PolicyFiles(tx.PROFILE/'access-policy.json',CATALOG.bindings).save({'read','system_command','system_command_admin','operations','jobs'})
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
        print('QA panel',status['ui_pid'],facts(status['ui_pid']),flush=True)
        if profile==tx.PROFILE:
            assert facts(pid)['same_owner']
        assert [pid]==network and pid not in seen
        seen.append(pid)
        for i in range(360):
            if (base/f'{pid}.done').exists(): break
            time.sleep(.2)
        log=(base/f'{pid}.log').read_text()
        print(log,flush=True)
        if label=='clean':
            assert log.count("'ok': True")==2, "Both commands must work before handoff"
            assert facts(pid)['integrity']==12288, "Elevated product required"
    try:
        subprocess.Popen([str(tx.CURRENT/'Marvin.exe'),'--port',str(port)])
        stage(tx.PROFILE,'clean')
        for i in range(1 if (base/'choose-admin').exists() else 3):
            (base/'start').touch()
            for n in range(640):
                if (base/'testing').exists() or (base/'returned').exists(): break
                time.sleep(.25)
            ran=(base/'testing').exists()
            if ran:
                (base/'testing').unlink()
                stage(next(session.ROOT.glob('session-*/profile')),f'test-{i+1}')
                (base/'finish').touch()
            for n in range(460):
                if (base/'returned').exists() and not (session.ROOT/'session.lock').exists(): break
                time.sleep(.25)
            assert (base/'returned').exists()
            (base/'returned').unlink()
            stage(tx.PROFILE,f'return-{i+1}')
            if not ran:
                assert (base/'choose-admin').exists()
                break
    finally:
        try: ipc.request(tx.PROFILE,'shutdown')
        except Exception: pass
        for f in [tx.DATA/'launcher.log',*base.glob('*.log')]:
            if f.exists(): print('QA log',f.name,f.read_text(encoding='utf8',errors='replace')[-2400:],flush=True)
if __name__=='__main__':
    if admin.elevated(): sys.stdout=sys.stderr=(base/'outer.txt').open('w',encoding='utf-8')
    else: sys.stdout.reconfigure(encoding='utf-8')
    run()
