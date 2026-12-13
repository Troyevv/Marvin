import sys, pathlib
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/"src"))
import sys, os, subprocess, tempfile
from pathlib import Path
import win32api, win32security as s, win32event, win32process
from win32com.shell import shell,shellcon
from marvin.core import ordinary
from marvin.updates import admin
from marvin.core.tunnel import WindowsChild
from marvin.system.native_directory_scan import require_ordinary_token
def facts(t):
    info=s.GetTokenInformation
    sid=info(t,s.TokenIntegrityLevel)[0]
    return dict(type=info(t,s.TokenElevationType), elevated=info(t,s.TokenElevation), integrity=sid.GetSubAuthority(sid.GetSubAuthorityCount()-1),primary=info(t,s.TokenType))
def main():
    t=s.OpenProcessToken(win32api.GetCurrentProcess(),10)
    detail=facts(t)
    detail['admin']=admin.elevated()
    try: require_ordinary_token()
    except PermissionError as e: detail['guard']=str(e)
    else: detail['guard']='ok'
    if len(sys.argv)>1:
        file=Path(sys.argv[1])
        detail['same_owner']=sys.argv[2]==admin.owner()
        with file.open("a") as out: print("TOKEN",sys.argv[3],detail,file=out)
        if sys.argv[3]=='child':
            try:
                result=shell.ShellExecuteEx(fMask=shellcon.SEE_MASK_NOCLOSEPROCESS|0x100,lpVerb="runas",lpFile=sys.executable, lpParameters=subprocess.list2cmdline([str(Path(__file__).resolve()),str(file),admin.owner(),'runas']),lpDirectory=os.getcwd(),nShow=1)
                h=result['hProcess']
                wait=win32event.WaitForSingleObject(h,15000)
                with file.open("a") as out: print("TOKEN runas exit",wait,win32process.GetExitCodeProcess(h),file=out)
            except Exception as e:
                with file.open("a") as out: print("TOKEN runas",str(e),file=out)
        return
    print('TOKEN host',detail)
    if detail['type']==2:
        try: print('TOKEN linked',facts(s.GetTokenInformation(t,19)))
        except Exception as e: print('TOKEN linked',str(e))
    with tempfile.TemporaryDirectory(dir=os.getcwd()) as d:
        file=Path(d)/'facts.txt'
        child=WindowsChild([sys.executable,str(Path(__file__).resolve()),str(file),admin.owner(),'child'],os.environ.copy(),os.getcwd())
        try:
            print("TOKEN child from handle",facts(s.OpenProcessToken(child.process,8)))
            print('TOKEN wait',win32event.WaitForSingleObject(child.process,30000),child.poll())
            print(file.read_text() if file.exists() else 'TOKEN no output')
        finally: child.stop()
if __name__=='__main__': main()
