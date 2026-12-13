import os,time,sys,subprocess,json
from pathlib import Path
import win32api,win32security as sec,win32process,win32event,psutil
from contextlib import closing
from win32com.shell import shell,shellcon
from PySide6.QtCore import QCoreApplication
from marvin.core import ipc
from marvin.updates import transaction as tx
from marvin.core.component import MSI_SHA256
from marvin.mcp.fixture import Fixture
app=QCoreApplication([])
sys.stdout.reconfigure(encoding='utf-8')
lab=Path('C:/MarvinQA/control')
exe=tx.CURRENT/'Marvin.exe'
def token(pid):
    with closing(win32api.OpenProcess(4096,False,pid)) as p, closing(sec.OpenProcessToken(p,8)) as t:
        get=lambda k:sec.GetTokenInformation(t,k)
        sid=get(sec.TokenIntegrityLevel)[0]
        return get(sec.TokenElevation),get(sec.TokenElevationType),sid.GetSubAuthority(sid.GetSubAuthorityCount()-1),get(sec.TokenSessionId),get(sec.TokenUser)[0]
def status():
    return ipc.request(tx.PROFILE,'status')
def wait(check,limit=110):
    for i in range(limit*3):
        try:
            if res:=check():return res
        except (OSError,ValueError,KeyError):pass
        time.sleep(.333)
    raise RuntimeError("QA Timeout")
def click(action):
    (lab/'panel-action').write_text(action)
    wait(lambda:not (lab/'panel-action').exists(),50)
def high():
    return shell.ShellExecuteEx(fMask=shellcon.SEE_MASK_NOCLOSEPROCESS|0x100,lpFile=str(exe),lpVerb='runas',lpDirectory=str(exe.parent),nShow=1)['hProcess']
def main():
    owner=token(os.getpid())
    print('QA controller',owner[:4],flush=True)
    assert not tx.DATA.exists() and not tx.ROOT.exists() and owner[:3]==(0,3,8192)
    (lab/'offer').write_text('v0.1.0-preview.104')
    (lab/'desktop-available').touch()
    subprocess.run([str(next((lab.parent/'v0.1.0-preview.104').glob('*Setup.exe'))),'--silent'],check=True,timeout=140)
    local=Path(shell.SHGetFolderPath(0,shellcon.CSIDL_LOCAL_APPDATA,None,0))
    print("QA local",tx.ROOT==local/"MarvinApp",local.name,[x.name for x in local.glob("*Marvin*")],flush=True)
    wait(exe.exists,20)
    tx.WORK.mkdir(exist_ok=True,parents=True)
    tx.write(tx.WORK/'preferences.json',dict(admin=True,channel='Preview',qa='retain'))
    tx.PROFILE.mkdir(parents=True,exist_ok=True)
    (tx.PROFILE/'helper-install-declined').write_text(MSI_SHA256)
    with closing(high()) as old:
        first=wait(lambda:status() if status().get('ui_pid') else None)
        before=token(first['pid'])
        print('QA .104',first['updates']['current'],first['pid'],before[:4],flush=True)
        assert before[:3]==(1,2,12288) and before[3:]==owner[3:]
        try:(tx.PROFILE/'fixture/probe.sqlite').read_bytes()
        except PermissionError:print('QA legacy access denied as expected',flush=True)
        else:raise AssertionError('Expected high-only DACL')
        click('finish-local')
        click('autostart')
        assert tx.autostart()
        (lab/'offer').write_text('v0.1.0')
        click('check')
        wait(lambda:status()['updates']['phase']=='available')
        click('confirm')
        wait(lambda:status()['updates']['phase']=='ready',130)
        click('restart-package')
        print('QA restart',flush=True)
        wait(lambda:tx.JOURNAL.exists())
        last=None
        started=False
        for n in range(1100):
            if not tx.JOURNAL.exists():break
            st=tx.read(tx.JOURNAL)
            if last!=st['phase']:
                last=st['phase']
                begin=time.monotonic()
                print('QA phase',last,flush=True)
            if last=='probe' and not started and time.monotonic()-begin>15 and (tx.WORK/st['id']/'ordinary-probe').exists():
                import win32gui
                hint=win32gui.FindWindow("#32770","Marvin · Обновление")
                print("QA shortcut instruction",bool(hint),flush=True)
                print('QA noninteractive logon, opening ordinary Windows shortcut explicitly',flush=True)
                subprocess.Popen([str(exe)])
                started=True
            time.sleep(.2)
        print('QA result',tx.read(tx.WORK/'result.json')['message'],flush=True)
    after=wait(lambda:status() if status().get('ui_pid') else None)
    rights=token(after['pid'])
    print('QA successor',after['updates']['current'],after['pid'],rights[:4],flush=True)
    assert rights==owner and after['updates']['current']=='v0.1.0' and tx.autostart()
    prefs=tx.read(tx.WORK/'preferences.json')
    assert prefs['qa']=='retain' and 'admin' not in prefs
    assert Fixture(tx.PROFILE/'fixture').read().fixture_id
    with closing(high()) as h:
        assert win32event.WaitForSingleObject(h,30000)==0 and win32process.GetExitCodeProcess(h)==0
        assert status()['pid']==after['pid']
    print('QA ordinary sqlite, HKCU, settings, duplicate elevated launch passed',flush=True)
    ipc.request(tx.PROFILE,'shutdown')
try: main()
finally:
    for log in [tx.DATA/'launcher.log',tx.WORK/'error.json',tx.PROFILE/'runtime.log']:
        if log.exists(): print('QA log',log.name,log.read_text(encoding="utf-8",errors="replace")[-950:])
