"""Exercise the native Setup, normal UI consent, native Update.exe applies and offline rollback."""
import asyncio
import base64
import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from contextlib import closing, contextmanager
import pysqlite3 as sql
import psutil

from PySide6.QtCore import QCoreApplication
from marvin.core import ipc
from marvin.core.config import read_key, remember_key
from marvin.core.storage import Store
from marvin.core.component import MSI_SHA256
from marvin.core.catalog import CATALOG
from marvin.mcp.policy import PolicyFiles
from marvin.updates import transaction as tx
from marvin.updates.feed import digest


@contextmanager
def measure(phase):
    # PowerShell reads cycle.log after exit. Its outer timestamps are misleading.
    start = time.monotonic()
    ok = False
    try:
        yield
        ok = True
    finally:
        print("QA_TIMING", json.dumps(dict(phase=phase, end=time.time(),
                                           seconds=round(time.monotonic() - start, 3), ok=ok)), flush=True)


def wait(description, ready, timeout=420):
    with measure(description):
        return poll(description, ready, timeout)


def poll(description, ready, timeout):
    print("Checking", description, flush=True)
    last = ""
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        try:
            result = ready()
            if result:
                return result
        except (ConnectionError, FileNotFoundError, ValueError, RuntimeError, KeyError) as error:
            last = repr(error)
        time.sleep(.25)
    raise RuntimeError(f"Timeout: {description} ({last})")


# The markers use the real owners' existing tables in a disposable profile.
CHECKS = {
    "core": "SELECT grant_name,enabled FROM observed_grants WHERE grant_name='qa-history'",
    "edgpt": "SELECT filename,position,end_offset,raw FROM observations WHERE filename='qa.log'",
    "system": "SELECT snapshot,ordinal,payload FROM diagnostic_evidence WHERE snapshot='qa'",
    "dot": "SELECT name,value FROM settings WHERE name='qa-retained'",
    "codex": "SELECT name,value FROM preferences WHERE name='qa-retained'",
}


# The donor is seeded by the *released* Stable interpreter. Exercise its
# published subscribe/approval/challenge path; only the remote peer is synthetic.
async def seed_legacy_dot(legacy):
    from marvin.dot.events import Requests
    from marvin.dot.service import Service
    from marvin.mcp.access import LocalAccess

    access = LocalAccess(legacy)
    access.module("dot", True)
    access.restore_policy()
    for grant in ("dot_events", "dot_proactive"):
        access.set_policy(grant, "always")

    def receiver(sub, body, event_id, check):
        check()
        return 200, json.dumps({"challenge": body["challenge"]}).encode()

    with closing(Store(legacy, "core")) as core, closing(Store(legacy, "dot")) as dot:
        service = Service(dot, core)
        service.configure({"briefing": False, "frequency": "new"})
        channels = Requests(service, access.require, receiver, authority=access.grant_identity, generation=access.generation)
        try:
            for channel in (channels, channels.briefings, channels.proactive):
                uri = "https://fixture.invalid/" + channel.name
                registration = asyncio.create_task(channels.rpc("events/subscribe", {
                    "name": channel.name, "delivery": {"mode": "webhook", "url": uri,
                    "secret": "whsec_" + base64.b64encode(os.urandom(32)).decode()}}))
                async with asyncio.timeout(5):
                    while channel.pending_url != uri and not registration.done():
                        await asyncio.sleep(.01)
                if channel.pending_url:
                    channel.approve(uri, channel.proposal_token)
                await registration
        finally:
            await channels.close()


def saved_dot(root):
    from marvin.dot.subscription import SubscriptionFile

    with closing(sql.connect((root / "dot.sqlite").as_uri() + "?mode=ro", uri=True)) as db:
        device, = db.execute("SELECT value FROM settings WHERE name='device'").fetchone()
    # Compare the restored DPAPI material in memory; do not log authority or keys.
    leases = []
    for options in ({}, {"briefing": True}, {"proactive": True}):
        record = SubscriptionFile(root, **options).load(keep_expired=True)
        assert record and record["expires"] > time.time(), "Lost or expired QA receiver"
        leases.append(tuple(record[k] for k in ("id", "url", "expires", "grant_id", "key"))
                      + (record.get("correlation_key", record["key"]),))
    return device, leases


def seed_archive(folder, profile):
    from marvin.edgpt.collector import Collector
    from marvin.edgpt.journal import ingest_file

    folder.mkdir()
    log = folder / "Journal.281.log"
    log.write_bytes(b'{"timestamp":"2026-01-01T00:00:00Z","event":"Fileheader","part":1}\r\n'
                    b'{"timestamp":"2026-01-01T00:00:01Z","event":"Location","StarSystem":"QA"}\r\n')
    with closing(Store(profile, "edgpt")) as store:
        list(ingest_file(store, Collector(store, folder).source, log))


def verify_archive(folder, profile):
    import tempfile
    from marvin.core.storage import snapshot
    from marvin.edgpt.acceptance import verify
    from marvin.edgpt.journal import ingest_file

    # Never point the collector at the running product database.
    with tempfile.TemporaryDirectory() as temp:
        copy = Path(temp)
        db_path = copy / "edgpt.sqlite"
        with closing(sql.connect((profile / "edgpt.sqlite").as_uri() + "?mode=ro", uri=True)) as db:
            snapshot(db, db_path)
        assert verify(folder, db_path) == (1, 2, 0)
        source_path = os.path.normcase(str(folder.resolve()))
        log = copy / "Journal.281.log"
        shutil.copyfile(folder / log.name, log)
        with closing(Store(copy, "edgpt")) as store:
            def cursor(db):
                return db.execute("""SELECT f.source,g.id,g.offset,g.events FROM journal_files f
                    JOIN generations g ON f.generation=g.id JOIN journal_sources s ON s.id=f.source
                    WHERE s.directory=? AND f.name=?""", (source_path, log.name)).fetchone()
            source, generation, offset, events = store.run(cursor)
            assert offset == log.stat().st_size and events == 2
            with log.open("ab") as stream:
                stream.write(b'{"timestamp":"2026-01-01T00:00:02Z","event":"Docked"}\r\n')
            for _ in range(2):
                list(ingest_file(store, source, log))
                assert tuple(store.run(cursor)) == (source, generation, log.stat().st_size, 3)
        assert verify(copy, db_path, source_path) == (1, 3, 0)
        evidence_event("archive", original=events, resumed=3, replayed=3)


def seed(legacy):
    statements = {
        "core": ["INSERT INTO observed_grants VALUES ('qa-history',0)"],
        "edgpt": ["INSERT INTO journal_sources(id,directory,import_id) VALUES (971,'qa-directory','qa')",
                  """INSERT INTO observations(kind,source,filename,position,end_offset,observed_at,raw)
                     VALUES ('event',971,'qa.log',0,20,'2026-12-01',X'7b226576656e74223a224c6f636174696f6e227d')"""],
        "system": ["INSERT INTO diagnostic_evidence VALUES ('qa',0,'{}')"],
        "dot": ["INSERT INTO settings VALUES ('qa-retained','enabled')"],
        "codex": ["INSERT INTO preferences VALUES ('qa-retained','1')"]
    }
    for name, commands in statements.items():
        with closing(Store(legacy, name)) as store:
            for command in commands:
                store.run(lambda db: db.execute(command))
    (legacy / "access-policy.json").write_text('{"version":1,"allowed":["read"]}')
    policy = legacy / "access-policy.json"
    PolicyFiles(policy, CATALOG.bindings).save({"read", "dot_read"}, reviewed="dot_read")
    (legacy / "settings.json").write_text('{"version":1,"tunnel_id":"tunnel_qa","connect_at_start":false,"qa_preserve":true}')
    remember_key(legacy, "tunnel_qa", os.urandom(24).hex())
    seed_archive(legacy.parent / "qa-journal", legacy)
    asyncio.run(seed_legacy_dot(legacy))


def values(root):
    result = {}
    for name, query in CHECKS.items():
        with closing(sql.connect((root / (name + ".sqlite")).as_uri() + "?mode=ro", uri=True)) as db:
            rows = db.execute(query).fetchall()
            assert len(rows) == 1, name
            result[name] = rows
    return result


def launch_during_profile_switch(lab, port):
    assert not tx.PROFILE.exists()
    launchers = [subprocess.Popen([str(tx.CURRENT / "Marvin.exe"), "--port", str(port)]) for _ in range(2)]
    for process in launchers:
        assert process.wait(timeout=60) == 0
    assert not tx.PROFILE.exists(), "parallel launch created a new profile in the rename gap"
    (lab / "profile-gap-continue").touch()
    print("Two concurrent native launchers left the profile rename gap intact", flush=True)


def firewall(transaction, *, remove=False):
    # The ordinary owner can request only its current transaction. The privileged
    # harness derives program paths from the disposable account's OS profile.
    import uuid
    transaction = Path(transaction)
    ident = transaction.name
    assert uuid.UUID(hex=ident).hex == ident
    packages = Path(os.environ["MARVIN_QA_RELEASES"])
    signal = packages / "control" / "firewall-transaction"
    if remove:
        signal.unlink(missing_ok=True)
    else:
        temp = signal.with_suffix(".tmp")
        temp.write_text(ident, encoding="ascii")
        temp.replace(signal)
    expected = "off" if remove else ident
    def applied():
        try:
            return (packages / "firewall-state").read_text(encoding="ascii").strip() == expected
        except PermissionError:
            return False
    wait("scoped recovery firewall " + ("off" if remove else "on"), applied, 90)


def ordinary_owner(pid):
    import win32api
    import win32con
    import win32security
    process = win32api.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    try:
        token = win32security.OpenProcessToken(process, win32con.TOKEN_QUERY)
        try:
            user = win32security.GetTokenInformation(token, win32security.TokenUser)[0]
            label = win32security.GetTokenInformation(token, win32security.TokenIntegrityLevel)[0]
            integrity = label.GetSubAuthority(label.GetSubAuthorityCount() - 1)
            elevated = win32security.GetTokenInformation(token, win32security.TokenElevation)
            assert not elevated and integrity < 0x3000, "installed acceptance requires an ordinary Windows token"
            return win32security.ConvertSidToStringSid(user)
        finally:
            token.Close()
    finally:
        process.Close()


def block_recovery_network(lab, txn):
    # Leave the Actions agent connected while enforcing offline recovery for
    # both native engines and the old/new interpreters, including the shortcut.
    firewall(txn)
    address = socket.gethostbyname("api.github.com")
    check = ("import socket,sys\ntry: socket.create_connection((sys.argv[1],443),3).close()"
             "\nexcept OSError: sys.exit(0)\nsys.exit(2)")
    subprocess.run([str(txn / "runner/python/python.exe"), "-I", "-c", check, address], check=True, timeout=15)
    print("Firewall blocks external TCP from recovery binaries", flush=True)


def publish_offer(packages, version):
    # The producer creates the marker only after signing the history and manifest.
    if os.environ.get("MARVIN_QA_PREPARING_FIXTURES") == "1":
        def signed_fixture_ready():
            failure = packages / "fixtures-failed.txt"
            if failure.exists():
                raise ChildProcessError(f"Fixture build failed: {failure.read_text(encoding='utf-8-sig')}")
            return (packages / (version + ".ready")).is_file()
        wait("signed QA package " + version, signed_fixture_ready)
    (packages / "control" / "offer").write_text(version)


def evidence_event(event, **fields):
    out = Path(os.environ["MARVIN_QA_EVIDENCE"]) / "pr-update.jsonl"
    with out.open("a") as stream:
        print(json.dumps(dict(utc=time.time(), event=event, **fields)), file=stream)


def witness(role, pid):
    proc = psutil.Process(pid)
    evidence_event("observed", role=role, pid=pid, ppid=proc.ppid(), started=proc.create_time(),
                   image=Path(proc.exe()).name)
    return proc


def busy_window(lab):
    from marvin.pr_testing import session

    (lab / "pr-mode").write_text("busy")
    marker = lab / "supervisor.json"
    (lab / "panel-action").write_text("open-pr")
    supervisor = witness("supervisor", wait("installed PR window", lambda: tx.read(marker)["pid"], 90))
    assert Path(supervisor.exe()).resolve() == tx.CURRENT / "python/pythonw.exe"
    assert (session.ROOT / "session.lock").is_file()
    return supervisor


def restart(lab):
    command = lab / "panel-action"
    command.write_text("restart-package")
    wait("restart click", lambda: not command.exists(), 45)


def deferred(status, checksum, previous, blocker):
    def ready():
        if tx.JOURNAL.exists():
            return False
        op = tx.read(tx.WORK / "result.json")["operation"]
        if op["id"] == previous:
            return False
        assert (op["phase"], op["outcome"]) == ("copy", "deferred"), op
        panel = status()["updates"]
        return op if panel["phase"] == "ready" and panel["consent"] == checksum else None
    op = wait("same package after copy deferral", ready, 180)
    assert blocker.is_running()
    evidence_event("deferred", operation=op, pid=blocker.pid, started=blocker.create_time())
    return op


def blocked_restarts(lab, status, checksum):
    runtime = witness("runtime", status()["pid"])
    busy = busy_window(lab)
    restart(lab)
    wait("busy window blocks handoff", lambda: "приёмка PR" in status()["updates"]["message"], 30)
    panel = status()["updates"]
    assert runtime.is_running() and busy.is_running() and not tx.JOURNAL.exists()
    assert panel["phase"] == "ready" and panel["consent"] == checksum
    assert not list(tx.WORK.glob("*/stage"))
    (lab / "release-window").touch()
    busy.wait(30)
    previous = tx.read(tx.WORK / "result.json")["operation"]["id"]
    with subprocess.Popen([str(tx.CURRENT / "python/python.exe"), "-I", "-S", "-c",
                           "import sys; sys.stdin.read()"], stdin=subprocess.PIPE) as child:
        try:
            outsider = witness("unrelated", child.pid)
            preparation, = tx.WORK.glob("*/preparing")
            dll = preparation.parent / "runner/python/DLLs/_bz2.pyd"
            with dll.open("rb"):
                restart(lab)
                op = deferred(status, checksum, previous, outsider)
                assert dll.exists() and (preparation.parent / "rolled-back").exists()
                evidence_event("ready-with-locked-runner", transaction=preparation.parent.name)
            assert any(row["pid"] == child.pid and row["role"] == "unknown" for row in op["blockers"])
            assert child.poll() is None
            evidence_event("dll-released", transaction=preparation.parent.name, file=dll.name)
        finally:
            child.stdin.close()
            child.wait(30)
            evidence_event("exit", pid=child.pid, started=outsider.create_time(), role="unrelated")
    wait("retired coordinator exit", lambda: not any(
        item.info["exe"] and Path(item.info["exe"]).is_relative_to(preparation.parent / "runner")
        for item in psutil.process_iter(["exe"])), 30)
    tx.remove_preparation(preparation.parent)
    assert not preparation.parent.exists()


def read_panel(receipt):
    from marvin.updates import panel_receipt

    try:
        return panel_receipt.read(receipt)
    except (BlockingIOError, PermissionError) as error:
        # Keep the existing poll deadline and require visible.
        raise RuntimeError(f"Panel receipt busy: {error}") from error


def main():
    app = QCoreApplication([])
    from win32com.shell import shell, shellcon
    owner = ordinary_owner(os.getpid())
    known_local = Path(shell.SHGetFolderPath(0, shellcon.CSIDL_LOCAL_APPDATA, None, 0))
    assert tx.ROOT == known_local / "MarvinApp" and tx.DATA == known_local / "Marvin", "wrong per-user update profile"
    packages = Path(os.environ["MARVIN_QA_RELEASES"])
    lab = packages / "control"
    evidence = Path(os.environ["MARVIN_QA_EVIDENCE"])
    initial_version, stable, broken = tx.read(packages / "versions.json")
    if tx.ROOT.exists() or tx.DATA.exists():
        raise RuntimeError("QA requires a clean Windows user account")
    setup, = (packages / initial_version).glob("*-Setup.exe")
    publish_offer(packages, initial_version)
    with measure("Setup"):
        subprocess.run([str(setup), "--silent"], check=True, timeout=180)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]

    # First exercise this Setup with no donor, through the real welcome page.
    clean = subprocess.Popen([str(tx.CURRENT / "Marvin.exe"), "--port", str(port)])
    try:
        fresh = wait("first installed welcome", lambda: ipc.request(tx.PROFILE, "status"))
        assert ordinary_owner(fresh["pid"]) == owner, "installed welcome belongs to another Windows account"
        assert fresh["onboarding"]["installed"] and fresh["onboarding"]["mode"] == "new"
        assert fresh["updates"]["enabled"]
        (lab / "panel-action").write_text("finish-local")
        def local_ready():
            state = ipc.request(tx.PROFILE, "status")["onboarding"]
            return state if state["mode"] == "local" and state["local_ready"] else None
        ready = wait("welcome button and local MCP check", local_ready, 90)
        assert not ipc.request(tx.PROFILE, "status")["settings"]["tunnel_id"]
        (evidence / "clean-onboarding.json").write_text(json.dumps(ready), encoding="utf-8")
    finally:
        ipc.request(tx.PROFILE, "shutdown")
        clean.wait(timeout=45)

    # Set aside only this disposable run's data. The same Setup-delivered EXE
    # now performs first launch on an account containing a historical ZIP profile.
    tx.DATA.rename(tx.DATA.with_name("Marvin-first-run-QA"))
    # Historical ZIP profile, existing backups, and unrelated dev data.
    legacy = tx.DATA / "user"
    legacy.mkdir(parents=True)
    (legacy / "helper-install-declined").write_text(MSI_SHA256)
    (legacy / "backups/manual").mkdir(parents=True)
    (legacy / "backups/manual/keep").write_text("manual")
    history = Path("История полётов") / "Сеанс № 1.bin"
    (legacy / history.parent).mkdir()
    (legacy / history).write_bytes(os.urandom(4096))
    dev = tx.DATA / "dev-Параллельная копия"
    dev.mkdir()
    (dev / "keep").write_text("dev")
    subprocess.run([str(tx.CURRENT / "python/python.exe"), "-I", str(Path(__file__).resolve()), "--seed", str(legacy)], check=True)
    before = values(legacy)
    dot_before = saved_dot(legacy)
    expected_key = read_key(legacy, "tunnel_qa", "")
    publish_offer(packages, stable)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        dev_port = sock.getsockname()[1]
    os.environ["MARVIN_NO_PAUSE"] = "1"
    dev_runtime = subprocess.Popen([str(Path("start_dev.bat").resolve()), "--headless", "--profile", str(dev), "--port", str(dev_port)])
    dev_pid = wait("independent dev runtime", lambda: ipc.request(dev, "status")["pid"])
    assert (tx.CURRENT / "velopack_libc.dll").is_file()
    stable_engine = None
    initial = subprocess.Popen([str(tx.CURRENT / "Marvin.exe"), "--port", str(port)])
    last_state = None
    def status(allow_error=False):
        nonlocal last_state
        data = ipc.request(tx.PROFILE, "status")
        view = data["updates"]
        detail = (view["phase"], view["message"], view["received"] // (32 * 1024**2))
        if detail != last_state:
            print("Panel:", *detail, flush=True)
            last_state = detail
        if view["phase"] == "error" and not allow_error:
            raise AssertionError(view["message"])
        return data
    permitted = lab / "permitted-analysis"
    observed = None
    analysis_owner = None
    analysis_history = []

    def analysis_action(action):
        receipt = evidence / (action + ".json")
        receipt.unlink(missing_ok=True)
        control = lab / "panel-action"
        control.write_text(action)
        wait(action, lambda: not control.exists() and receipt.is_file(), 90)
        value = tx.read(receipt)
        assert not value.get("error"), value
        assert Path(value["scope_path"]) == permitted.resolve(), value
        assert not (tx.PROFILE / "file-index.sqlite").exists(), "on-demand analysis created a persistent file index"
        return value

    def analyze_release(stage):
        nonlocal observed, analysis_owner
        value = analysis_action("analyze-release-files")
        report = value["report"]
        expected_size = (permitted / "release.json").stat().st_size
        assert report["state"] == "completed" and report["visibility"] == "verified", report
        assert report["snapshot_id"] and report["summary"]["file_count"] == 1, report
        assert report["summary"]["logical_bytes"] == expected_size, report
        assert [(row["path"], row["directory"], row["logical_bytes"]) for row in report["items"]] == [
            ("release.json", False, expected_size)], report
        if observed is not None:
            assert report["scope_id"] == observed["scope_id"], "the permitted scope did not survive restart"
            assert report["snapshot_id"] != observed["snapshot_id"], "a new explicit scan reused a previous process snapshot"
        assert ordinary_owner(value["runtime_pid"]) == owner
        analysis_owner = psutil.Process(value["runtime_pid"])
        observed = report
        analysis_history.append(dict(stage=stage, runtime_pid=value["runtime_pid"], scope_id=report["scope_id"],
                                     request_id=report["request_id"], snapshot_id=report["snapshot_id"],
                                     logical_bytes=report["summary"]["logical_bytes"]))
        (evidence / "file-analysis-lifecycle.json").write_text(json.dumps(analysis_history), encoding="utf-8")

    def analysis_restarted(stage):
        assert analysis_owner is not None and not analysis_owner.is_running(), "previous snapshot owner still holds OS handles"
        # No snapshot is restored or started by metadata permission/read. The
        # installed panel grants this new session before querying the old ID.
        value = analysis_action("inspect-release-files")
        assert value["latest"]["state"] == "empty", value
        assert value["latest"]["summary"] is None and value["latest"]["items"] == [], value
        assert value["previous"] == {"error": "snapshot_expired"}, value
        # Exercise real Windows namespace access after native/watch teardown.
        moved = permitted.with_name("permitted-analysis-closed")
        permitted.rename(moved)
        moved.rename(permitted)
        analyze_release(stage)

    try:
        def started():
            if initial.poll() is not None:
                raise AssertionError(f"Installed EXE exited with {initial.returncode:#x}")
            return status()["updates"]["current"] == initial_version
        wait("installed runtime", started)
        assert status()["onboarding"]["mode"] == "existing"
        assert read_key(tx.PROFILE, "tunnel_qa", "") == expected_key
        assert not (tx.PROFILE / "onboarding.json").exists()
        (lab / "panel-action").write_text("pause-imported")
        wait("paused setup in imported profile", lambda: status()["onboarding"]["mode"] == "paused", 90)
        wizard = (tx.PROFILE / "onboarding.json").read_bytes()
        for candidate in (stable, broken):
            should_fail = candidate == broken
            expected = stable
            control = lab / "panel-action"
            if should_fail:
                publish_offer(packages, candidate)
            else:
                control.write_text("autostart")
                wait("per-user Windows startup", lambda: not control.exists() and tx.autostart())
            if "-preview." in candidate:
                control.write_text("preview")
                wait("preview channel", lambda: not control.exists() and status()["updates"]["channel"] == "Preview")
                control.write_text("check")
                wait("manual channel check", lambda: not control.exists())
            checksum = tx.read(packages / candidate / "marvin-update.json")["sha256"]
            wait("signed offer " + candidate, lambda: status()["updates"]["target"] == candidate)
            # The Stable offer was found by the periodic check; exercise manual recheck too.
            control.write_text("check")
            wait("manual check", lambda: not control.exists())
            wait("offer after manual check", lambda: status()["updates"]["target"] == candidate)
            offer = status()["updates"]
            assert offer["offerStory"]["rows"] and not offer.get("offerNotice"), offer
            assert offer["installedStory"]["rows"] and not offer.get("installedNotice"), offer
            if candidate == broken:
                # Leave a real retained native RAM snapshot/watch open during
                # ordinary restart and the subsequent installed update cycle.
                permitted.mkdir()
                shutil.copyfile(packages / candidate / "marvin-update.json", permitted / "release.json")
                assert ordinary_owner(status()["pid"]) == owner, "installed System did not inherit its ordinary owner"
                print("Installed System and update owner have the same ordinary token identity", flush=True)
                analyze_release("before-ordinary-restart")
            control.write_text("confirm")
            wait("local consent", lambda: not control.exists(), 40)
            def downloading_candidate():
                panel = status()["updates"]
                return (panel["phase"] == "download" and panel["target"] == candidate
                        and panel["consent"] == checksum)
            wait("confirmed package download " + candidate, downloading_candidate, 30)
            wait("package prepared without restarting", lambda: status()["updates"]["phase"] == "ready")
            assert not tx.JOURNAL.exists() and tx.current_version() == (stable if should_fail else initial_version)
            if should_fail:
                control.write_text("postpone-restart")
                wait("Later retained the verified package", lambda: not control.exists() and
                     not status()["updates"].get("readyPrompt",True))
                assert not tx.JOURNAL.exists() and list(tx.CACHE.glob("*.nupkg"))
                runtime_before = psutil.Process(status()["pid"])
                ipc.request(tx.PROFILE, "shutdown")
                runtime_before.wait(60)
                (lab / "offline").touch()
                try:
                    subprocess.Popen([str(tx.CURRENT / "Marvin.exe"), "--port", str(port)])
                    wait("prepared offer survives an ordinary offline restart",
                         lambda: status()["updates"]["phase"] == "ready" and status()["updates"]["consent"] == checksum)
                    assert not tx.JOURNAL.exists() and not status()["updates"]["readyPrompt"]
                    analysis_restarted("after-ordinary-restart")
                finally:
                    (lab / "offline").unlink(missing_ok=True)
                with closing(sql.connect(tx.PROFILE / "core.sqlite")) as db, db:
                    db.execute("""INSERT INTO jobs(id,owner,kind,params,state,created,updated)
                               VALUES('qa-restart','user','qa-restart','{}','running',CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)""")
                control.write_text("restart-package")
                wait("busy task protected at final consent", lambda: not control.exists() and "qa-restart" in status()["updates"]["message"])
                assert not tx.JOURNAL.exists()
                with closing(sql.connect(tx.PROFILE / "core.sqlite")) as db, db:
                    db.execute("UPDATE jobs SET state='succeeded' WHERE id='qa-restart'")
                blocked_restarts(lab, status, checksum)
            old = status()
            runtime = witness("runtime", old["pid"])
            retiring = [runtime, witness("panel", old["ui_pid"]), witness("launcher", runtime.ppid())]
            (lab / "desktop-available").unlink(missing_ok=True)
            restart(lab)
            last_phase = None
            def completed():
                nonlocal last_phase
                if (lab / "profile-gap").exists() and not (lab / "profile-gap-continue").exists():
                    launch_during_profile_switch(lab, port)
                if (lab / "automatic-rollback").exists() and not (lab / "automatic-rollback-continue").exists():
                    block_recovery_network(lab, tx.WORK / tx.read(tx.JOURNAL)["id"])
                    (lab / "automatic-rollback-continue").touch()
                if tx.JOURNAL.exists():
                    try:
                        phase = tx.read(tx.JOURNAL)["phase"]
                    except PermissionError as error:
                        # MoveFileEx can briefly exclude readers during a durable phase change.
                        raise RuntimeError(f"Cannot yet read update journal: {error}") from error
                    if phase != last_phase:
                        print("Transaction:", phase, flush=True)
                        last_phase = phase
                    return False
                if not (tx.WORK / "result.json").exists():
                    return False
                result = tx.read(tx.WORK / "result.json")
                failed = result["failed"]
                if not should_fail and failed == checksum:
                    raise AssertionError(result)
                if failed != (checksum if should_fail else ""):
                    return False
                panel = status(allow_error=should_fail)["updates"]
                if panel["current"] != expected:
                    return False
                if panel["phase"] == "idle":
                    assert panel["message"] == result["message"], (panel, result)
                return True
            wait("native update / recovery " + candidate, completed)
            assert not any(p.is_running() for p in retiring)
            op = tx.read(tx.WORK / "result.json")["operation"]
            assert op["target"] == candidate and op["outcome"] == ("restored" if should_fail else "installed"), op
            if not should_fail:
                phases = [row["phase"] for row in map(json.loads, (evidence / "phases.jsonl").read_text().splitlines())
                          if row["id"] == op["id"]]
                assert phases == ["copy", "apply", "switch", "probe", "commit"], phases
                stable_checksum = checksum
            evidence_event("result", operation=op, runtime=status(allow_error=should_fail)["pid"])
            last_panel = None
            def automatically_visible():
                nonlocal last_panel
                current = status(allow_error=should_fail)
                receipt = tx.WORK / "panel-return.json"
                if not current["ui_pid"]:
                    return False
                if last_panel is None:
                    witness("return-panel", current["ui_pid"])
                    last_panel = ("awaiting", current["ui_pid"])
                panel = read_panel(receipt)
                observed = (current["ui_pid"], expected, panel["pid"], panel["version"], panel["state"])
                if last_panel != observed:
                    print("Panel return expected/observed", observed, flush=True)
                    (evidence / "panel-observation.json").write_text(json.dumps(observed))
                    last_panel = observed
                if (panel["pid"] != current["ui_pid"] or panel["version"] != expected
                        or panel["observed"] < psutil.Process(current["ui_pid"]).create_time()):
                    return False
                if panel["state"] == "deferred" and not (lab / "desktop-available").exists():
                    print("Installed panel deferred on secondary logon; resuming the desktop", flush=True)
                    (lab / "desktop-available").touch()
                return panel["state"] == "visible"
            wait("original profile returned with visible panel " + expected, automatically_visible, 90)
            if candidate != stable:
                analysis_restarted("after-update-" + candidate)
            action = "rollback-covas" if should_fail else "news-marvin"
            control.write_text(action)
            wait("displayed installation result " + candidate, lambda: not control.exists(), 90)
            receipt = tx.read(evidence / (action + ".json"))
            summary = receipt["result"]
            assert summary["current"] == tx.current_version() == expected and summary["target"] == candidate, summary
            assert not receipt.get("pending")
            if should_fail:
                assert summary["status"] == "error" and not receipt["rows"], receipt
                assert "Предыдущая версия восстановлена" in summary["diagnostic"]
            else:
                assert summary["status"] in ("partial", "waiting", "ready"), summary
                assert receipt["version"] == candidate and receipt["date"] and receipt["rows"], receipt
                assert receipt["previous"] == (initial_version if candidate == stable else stable)
                assert tx.read(tx.WORK / "preferences.json")["newsSeen"] == receipt["id"]
            assert digest(tx.PROFILE / history) == digest(legacy / history)
            dev_status = ipc.request(dev, "status")
            assert dev_status["pid"] == dev_pid and not dev_status["updates"]["enabled"]
            assert (dev / "keep").read_text() == "dev"
            assert tx.autostart()
            engine = digest(tx.ROOT / "Update.exe")
            if candidate == stable:
                stable_engine = engine
            elif should_fail:
                assert (lab / "offline").exists()
                assert engine == stable_engine, "Rollback must restore the previous engine"
            assert (legacy / "backups/manual/keep").read_text() == "manual"
            assert read_key(tx.PROFILE, "tunnel_qa", "") == expected_key
            assert (tx.PROFILE / "onboarding.json").read_bytes() == wizard
            assert status(allow_error=should_fail)["onboarding"]["step"] == "account"
            assert not (legacy / "onboarding.json").exists()
            verify_archive(tx.DATA / "qa-journal", tx.PROFILE)
            assert values(tx.PROFILE) == before
            restored_policy = PolicyFiles(tx.PROFILE / "access-policy.json", CATALOG.bindings)
            previous_policy = PolicyFiles(legacy / "access-policy.json", CATALOG.bindings)
            assert restored_policy.allowed == previous_policy.allowed == {"read", "dot_read", "dot_events", "dot_proactive"}
            assert restored_policy.saved.grant_ids == previous_policy.saved.grant_ids
            assert saved_dot(tx.PROFILE) == dot_before, "Dot lease changed during update/recovery"
            action = "verify-dot-leases"
            proof = evidence / (action + ".json")
            proof.unlink(missing_ok=True)
            control.write_text(action)
            wait("catalog switch and three restored receivers in " + expected,
                 lambda: not control.exists() and proof.is_file(), 90)
            receipt = tx.read(proof)
            assert receipt == {"manual": True, "briefing": True, "initiative": True}, receipt
            assert saved_dot(tx.PROFILE) == dot_before, "Catalog switch changed a durable receiver"
            print("Confirmed three restored Dot receivers through the installed panel:", candidate, flush=True)
            assert json.loads((tx.PROFILE / "settings.json").read_text())["qa_preserve"]
            assert not (tx.PROFILE / "backups/manual/keep").exists()
            print(candidate, tx.read(tx.WORK / "result.json"), flush=True)
        assert (lab / "profile-gap-continue").exists() and (lab / "automatic-rollback-continue").exists()
        installed = tx.read(tx.WORK / "installed.json")
        assert installed["version"] == tx.current_version() == stable
        assert installed["sha256"] == stable_checksum
        (evidence / "cycle.json").write_text(json.dumps(dict(installed=initial_version, updated=stable,
            automatic_rollback=broken, restored=stable, sha256=stable_checksum)))
    finally:
        primary = sys.exception()
        errors = []
        def collect(label, action):
            try:
                action()
            except Exception as error:
                print("Evidence/cleanup failure:", label, repr(error), flush=True)
                errors.append(error)
        marker = lab / "firewall-transaction"
        if marker.exists():
            collect("firewall", lambda: firewall(marker.read_text(encoding="utf-8"), remove=True))
        collect("dev shutdown", lambda: ipc.request(dev, "shutdown"))
        collect("dev exit", lambda: dev_runtime.wait(timeout=30))
        for path in (tx.WORK / "panel-return.json", tx.WORK / "error.json", tx.JOURNAL,
                     tx.WORK / "result.json", tx.PROFILE / "runtime.log", tx.DATA / "launcher.log",
                     *tx.WORK.glob("*/worker.log")):
            if path.exists():
                name = path.parent.name + ".log" if path.name == "worker.log" else path.name
                collect(name, lambda: shutil.copy(path, evidence / name))
        collect("installed shutdown", lambda: ipc.request(tx.PROFILE, "shutdown"))
        if errors and not primary:
            raise ExceptionGroup("Installed cleanup", errors)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--seed":
        seed(Path(sys.argv[2]))
    else:
        main()
