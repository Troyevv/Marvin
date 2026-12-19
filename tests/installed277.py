"""One disposable install. Keep only the public fields of the acceptance report."""
import os, sys, time, subprocess, shutil, queue, json
from pathlib import Path
assert os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted" and os.name=="nt"
from marvin.updates import transaction as tx
from marvin.core import ipc
from marvin.pr_testing import artifacts,session
from marvin.core.component import MSI_SHA256
from PySide6.QtCore import QCoreApplication

root = Path(__file__).resolve().parents[1]
script = str(Path(__file__).resolve())
output = root / 'audit/result'
rev = "d5d5219f71b44636103f25e99944cc852d0e35f5"
sha = "89c0c649078ae5a70158847552fd372585c8ae28af3efab1db1265fd70d03336"
build = artifacts.Build(pr=284,title='EDGPT 277',head='560439bfc85a9c62c852214f156ef8ba93f14e5f',
    merge=rev,revision=rev,run=50509317096,artifact=17318287749,checksum='sha256:'+sha,
    size=361302045,name='Marvin-v0.1.0-acceptance.978-Windows-x64-attempt-1',date='2026-12-19')
def panel(*args):
    # Test-only UI driver. Send the same one-time capability as open_window
    # to the isolated installed coordinator via its private stdin.
    from marvin.ui.panel import run_panel
    proc=subprocess.Popen([sys.executable,'-I','-X','utf8',script,'coordinator'],stdin=subprocess.PIPE)
    with proc.stdin:
        proc.stdin.write(args[5].encode("ascii"))
    run_panel(*args)

def coordinator():
    app=QCoreApplication([])
    token=sys.stdin.buffer.read().decode("ascii")
    assert tx.installed()
    session.prepare_profile(session.ROOT)
    cache=session.ROOT/'cache'/rev
    cache.mkdir(parents=True)
    shutil.copyfile(root/'packages/pr.zip',cache/(sha+'.zip'))
    with session.workspace() as temp:
        bundle=temp/'1'
        payload=artifacts.prepare(build,session.ROOT,bundle,print,cached_only=True)
        assert not session.local_only(bundle)
        assert not session.check_profile(build,bundle)
        folder=bundle/'python/Lib/site-packages/marvin/ui/qml'
        assert (folder/'TerminalCommand.qml').is_file() and (folder/'TerminalHud.qml').is_file()
        assert len(list((folder/'planets').glob('*.webp')))==6
        for _ in range(120):
            try:
                status=ipc.request(tx.PROFILE,"status")
                if status.get('ui_pid') and status["mcp"]=="listening" and status["helper"]["state"] not in {"checking","installing"}:
                    break
            except (OSError,ValueError):
                pass
            time.sleep(.5)
        else:
            raise AssertionError('initial installed runtime')
        incoming=queue.Queue()
        def notify(message):
            print(message,flush=True)
            if message.startswith("Тестовый режим"):
                time.sleep(8)
                incoming.put(None)
        session.run_session((build,bundle),incoming,token,notify)
        report=tx.read(session.REPORT)
        assert report['product_ready'] and report['builds'][0]['startup_seconds']>0
        assert report['builds'][0]['revision']==rev and session.product_ready()
        ipc.request(tx.PROFILE,"shutdown")
        (output/'acceptance.json').write_text(json.dumps(dict(**report,payload=payload,setup=True,assets=True),indent=2),encoding='utf8')
if __name__=="__main__":
    if sys.argv[1]=='setup':
        assert not tx.ROOT.exists() and not tx.DATA.exists()
        setup,=(root/'packages/setup').glob('*-Setup.exe')
        subprocess.run([str(setup),'--silent'],check=True,timeout=180)
        assert (tx.CURRENT/'Marvin.exe').exists()
        p=subprocess.Popen([str(tx.CURRENT/'python/python.exe'),'-I','-X','utf8',script,'product'],cwd=tx.CURRENT)
        for _ in range(405):
            if (output/'acceptance.json').exists():
                assert p.wait(30)==0
                print('Setup, PR Testing cached ZIP, isolated Portable and installed return confirmed.')
                break
            if p.poll() not in (0,None) or (output/'failed').exists():
                raise AssertionError('installed test failed')
            time.sleep(1)
        else: raise TimeoutError('no return report')
    elif sys.argv[1]=='product':
        from marvin import runtime
        assert tx.installed()
        tx.PROFILE.mkdir(parents=True,exist_ok=True)
        (tx.PROFILE/'helper-install-declined').write_text(MSI_SHA256)
        runtime.run_panel=panel
        sys.argv=sys.argv[:1]
        runtime.main()
    else:
        try: coordinator()
        except BaseException:
            (output/'failed').touch()
            raise
