"""Run only on the requested disposable GitHub-hosted Windows machine."""
import base64
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time
from contextlib import closing
from zipfile import ZipFile, ZIP_STORED

import psutil
from PySide6.QtCore import QCoreApplication
from marvin.core import ipc
from marvin.core.config import remember_key, read_key
from marvin.core.component import MSI_SHA256
from marvin.core.catalog import CATALOG
from marvin.core.storage import Store, SCHEMAS
from marvin.mcp.policy import PolicyFiles
from marvin.pr_testing import session
from marvin.updates import transaction as tx

def wait(label, predicate, timeout=120):
    print('QA:',label,flush=True)
    end=time.monotonic()+timeout
    while time.monotonic()<end:
        try:
            value=predicate()
            if value: return value
        except (OSError, ValueError, KeyError, IndexError, StopIteration):
            pass
        time.sleep(.4)
    raise RuntimeError('No confirmation: '+label)

def main():
    if os.name!='nt' or os.environ.get('RUNNER_ENVIRONMENT')!='github-hosted' or tx.ROOT.exists() or tx.DATA.exists():
        raise RuntimeError('Disposable clean Windows runner required')
    app=QCoreApplication([])
    here=Path(__file__).resolve().parent
    lab=Path(os.environ['RUNNER_TEMP'])/'native-84'
    lab.mkdir()
    os.environ.update(RUNNER_TEMP=str(lab), MARVIN_84_LAB=str(lab), QT_QPA_PLATFORM='windows',
                      QT_QUICK_BACKEND='software', ELITE_JOURNAL_DIR=str(lab/'journals'), CODEX_HOME=str(lab/'codex-home'))
    head=subprocess.check_output(['git','rev-parse','HEAD^'],text=True).strip()
    # The checkout is shallow. The proof-only commit records the actual PR source to exercise.
    repo=lab/'source'
    subprocess.run(['git','worktree','add','--detach',str(repo),head],check=True)
    def ps(script,*args):
        subprocess.run(['pwsh','-NonInteractive','-NoProfile','-File',str(repo/'packaging'/script),*map(str,args)],
                       check=True,cwd=repo,timeout=700)
    ps('windows-package.ps1','-Version','v0.1.0-acceptance.84','-Revision',head,'-OutputDirectory',lab/'dist')
    with ZipFile(lab/'artifact.zip','w',compression=ZIP_STORED) as archive:
        for p in (lab/'dist').iterdir():
            archive.write(p,p.name)
    tx.write(lab/'artifact.json',dict(head=head,size=(lab/'artifact.zip').stat().st_size,
                                     checksum='sha256:'+tx.digest(lab/'artifact.zip')))
    product=lab/'preview'
    ver='v0.1.0-preview.84'
    ps('windows-bundle.ps1','-Version',ver,'-Revision',head,'-Destination',product)
    site=product/'python/Lib/site-packages'
    shutil.copyfile(here/'control.py',site/'qa84control.py')
    (site/'qa84.pth').write_text('import qa84control; qa84control.attach()\n')
    ps('windows-installer.ps1','-Version',ver,'-Bundle',product,'-PublicKey',base64.b64encode(os.urandom(32)).decode(),
       '-Destination',lab/'installer')
    subprocess.run([str(next((lab/'installer').glob('*-Setup.exe'))),'--silent'],check=True,timeout=180)
    assert (tx.CURRENT/'Marvin.exe').is_file()
    # Only the network CLI is replaced. Run normal product/candidate executables, DPAPI, IPC, Qt buttons and recovery.
    fake=lab/'tools'
    fake.mkdir()
    (fake/'gh.cmd').write_text('@echo off\r\n@"'+sys.executable+'" "'+str(here/'fixture_gh.py')+'" %*\r\n')
    os.environ['PATH']=str(fake)+os.pathsep+os.environ['PATH']
    legacy=tx.DATA/'user'
    legacy.mkdir(parents=True)
    for n in SCHEMAS:
        with closing(Store(legacy,n)): pass
    tx.write(legacy/'settings.json',dict(tunnel_id='tunnel_fixture',connect_at_start=False))
    (legacy/'helper-install-declined').write_text(MSI_SHA256)
    secret=os.urandom(20).hex()
    remember_key(legacy,'tunnel_fixture',secret)
    PolicyFiles(legacy/'access-policy.json',CATALOG.bindings).save({'read','dot_events'})
    tx.WORK.mkdir(exist_ok=True)
    tx.write(tx.WORK/'preferences.json',{'channel':'Preview'})
    with socket.socket() as s:
        s.bind(('127.0.0.1',0))
        port=s.getsockname()[1]
    exe=str(tx.CURRENT/'Marvin.exe')
    def status(p):
        data=ipc.request(p,'status')
        return data if data.get('ui_pid') and data['mcp']=='listening' else None
    def capture_controls():
        print('Files:',[p.name for p in lab.iterdir()],flush=True)
        print('Session:',tx.read(session.REPORT) if session.REPORT.exists() else None,flush=True)
        for p in (lab/'driver-error',tx.DATA/'launcher.log',tx.PROFILE/'runtime.log'):
            if p.exists():
                # This is a synthetic offline runner. Do not write credentials in evidence.
                print(p.name,p.read_text(encoding='utf8',errors='replace')[-2400:].replace(secret,'<fixture>'),flush=True)
    subprocess.Popen([exe,'--port',str(port)])
    try:
        for variant in ['button','crash','shortcut','supervisor']:
            product_status=wait('working Preview',lambda:status(tx.PROFILE))
            assert product_status['updates']['channel']=='Preview'
            assert read_key(tx.PROFILE,'tunnel_fixture','')==secret
            assert not (tx.PROFILE/'test-only').exists()
            # Let a completed prior acceptance window exit before opening the next one.
            time.sleep(5)
            (lab/'product-action').write_text('open')
            wait('open from settings',lambda:not (lab/'product-action').exists())
            (lab/'test-action').write_text('accept')
            wait('selected and confirmed immutable SHA',lambda:not (lab/'test-action').exists())
            def ready():
                if not session.ACTIVE.exists(): return None
                p=next(session.ROOT.glob('session-*/profile/instance.json')).parent
                s=status(p)
                return (p,s) if s else None
            p,selected=wait('native Portable window and runtime',ready,160)
            assert Path(psutil.Process(selected['pid']).exe()).is_relative_to(session.ROOT)
            assert selected['settings']==product_status['settings'] and not selected['updates']['enabled']
            assert set(SCHEMAS)=={i['name'] for i in selected['storage']}
            assert PolicyFiles(p/'access-policy.json',CATALOG.bindings).allowed=={'read','dot_events'}
            assert read_key(p,'tunnel_fixture','')==secret
            (p/'test-only').touch()
            if variant=='button':
                (lab/'test-action').write_text('return')
            elif variant=='crash':
                psutil.Process(selected['pid']).kill()
            elif variant=='shortcut':
                subprocess.run([exe],check=True,timeout=30)
            else:
                worker,=[proc for proc in psutil.process_iter(['cmdline'],ad_value=None)
                         if 'marvin.pr_testing.window' in (proc.info['cmdline'] or [])]
                worker.kill()
                worker.wait(30)
                subprocess.Popen([exe,'--port',str(port)])
            restored=wait('original installed runtime after '+variant,lambda:status(tx.PROFILE),120)
            assert restored['updates']['enabled'] and restored['updates']['current']==ver
            assert restored['pid']!=product_status['pid'] and not (tx.PROFILE/'test-only').exists()
            assert restored['settings']==product_status['settings'] and read_key(tx.PROFILE,'tunnel_fixture','')==secret
            print('ACCEPTED',variant,session.REPORT.exists(),flush=True)
    except Exception:
        capture_controls()
        raise
    finally:
        try: ipc.request(tx.PROFILE,'shutdown')
        except Exception: pass

if __name__=='__main__':
    main()
