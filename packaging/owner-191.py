"""One real signed update per disposable hosted VM. No changes to the distributed kit."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from PySide6.QtCore import QCoreApplication
from marvin.core import ipc
from marvin.updates import transaction as tx
from marvin.updates.feed import digest

assert (os.name == "nt" and os.environ.get("GITHUB_ACTIONS") == "true"
        and os.environ.get("GITHUB_REF") == "refs/heads/qa/167-result")
assert not tx.ROOT.exists() and not tx.DATA.exists()
app = QCoreApplication([])
kit = Path(os.environ["RUNNER_TEMP"]) / "lab/manual"
evidence = kit / "evidence"
cmd = kit / "feed/control/panel-action"
case, revision = sys.argv[1:]
print(sys.getwindowsversion(),case,revision,flush=True)


def wait(name, test, timeout=160):
    end = time.monotonic() + timeout
    print(name, flush=True)
    while time.monotonic() < end:
        try:
            if value := test():
                return value
        except (OSError, ValueError, KeyError, RuntimeError, TimeoutError):
            pass
        time.sleep(.5)
    raise TimeoutError(name)


def status():
    return ipc.request(tx.PROFILE, "status")


def press(action):
    print(action,flush=True)
    cmd.with_suffix(".pending").write_text(action)
    cmd.with_suffix(".pending").replace(cmd)
    wait(action + " acknowledged",lambda:not cmd.exists())


subprocess.run(["cmd.exe","/d","/c","Start.cmd"],cwd=kit,check=True,timeout=180,stdin=subprocess.DEVNULL)
wait("setup",lambda:status()["onboarding"]["mode"]=="new")
press("finish-local")
wait("local profile",lambda:status()["onboarding"]["mode"]=="local")
marker=tx.PROFILE/"acceptance.txt"
marker.write_text("QA-only")
wait("signed offer",lambda:status()["updates"]["phase"]=="available")
press("confirm")
wait("prepared",lambda:status()["updates"]["phase"]=="ready")
checksum=tx.read(kit/"feed/v0.1.2/marvin-update.json")["sha256"]
assert status()["updates"]["consent"]==checksum
startup=tx.autostart()
previous=tx.read(tx.WORK/"installed.json")
txn,=[p.parent for p in tx.WORK.glob("*/preparing")]
if case!="success":
    # Change only the disposable worker copy, after preparation. Keep both signed packages intact.
    script,=list((txn/"runner/python").rglob("marvin/updates/transaction.py"))
    code=script.read_text(encoding="utf-8")
    if case=="waiting":
        needle='        check_space(WORK, size(PROFILE, profile=True) * 2 + release.unpacked)'
    elif case=="migrate":
        needle='    show_phase("migrate")'
    elif case=="commit":
        needle='        record("commit")'
    else:
        needle='    show_phase(phase)\n    return state'
    assert code.count(needle)==1
    if case=="commit":
        replacement=needle+'\n        (txn / "qa-cut").touch()\n        os._exit(15)'
    elif case in ("migrate","waiting"):
        replacement=needle+'\n'+(' '* (8 if case=="waiting" else 4))+'raise OSError(28, "C:/Users/Test/secret")'
    else:
        replacement=needle.replace('    return state',f'    if phase == "{case}": raise OSError(28, "C:/Users/Test/secret")\n    return state')
    script.write_text(code.replace(needle,replacement),encoding="utf-8")
press("restart-package")
if case=="commit":
    wait("interrupted commit",lambda:(txn/"qa-cut").exists())
    assert tx.read(tx.JOURNAL)["phase"]=="commit"
    time.sleep(2)
    tx.spawn_worker(txn)
result=wait("confirmed outcome",lambda:not tx.JOURNAL.exists() and tx.read(tx.WORK/"result.json"))
op=result["operation"]
print(op,flush=True)
assert op["phase"]==("commit" if case=="success" else case)
success=case in ("commit","success")
deferred=case in ("waiting","copy")
assert op["outcome"]==("installed" if success else "deferred" if deferred else "restored")
assert result["failed"]==("" if success or deferred else checksum)
state=wait("readiness",lambda:status()["updates"]["result"])
print(json.dumps(state),flush=True)
assert (state["status"]=="error")== (not success)
assert state["current"]==tx.current_version()==("v0.1.2" if success else "v0.1.0")
assert state["target"]=="v0.1.2"
assert "secret" not in state["diagnostic"] and "Users" not in state["diagnostic"]
assert (tx.CURRENT/"REVISION.txt").read_text().strip()==revision
assert marker.read_text()=="QA-only" and status()["onboarding"]["mode"]=="local"
installed=tx.read(tx.WORK/"installed.json")
assert installed["sha256"]==(checksum if success else previous["sha256"])
assert digest(tx.ROOT/"packages"/installed["filename"])==installed["sha256"]
assert tx.autostart()==startup
press("news-covas" if success else "rollback-marvin")
assert not tx.JOURNAL.exists() and tx.read(tx.WORK/"result.json")==result
(evidence/"proof.json").write_text(json.dumps(dict(case=case,revision=revision,result=result,screen=state,profile=True,
                                                    autostart_unchanged=True,sha256=installed["sha256"]),ensure_ascii=False),encoding="utf-8")
ipc.request(tx.PROFILE,"shutdown")
