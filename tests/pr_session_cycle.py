"""Isolated process regression for the installed-profile handoff, without Setup."""
import os
from pathlib import Path
import queue
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication

HERE = str(Path(__file__).resolve())


def legacy_tunnel(target):
    # Exact audited source from 86436c6. Reconstructing it from the current
    # launcher couples this legacy isolation test to unrelated runtime changes.
    fixture = Path(__file__).with_name("fixtures") / "tunnel-86436c6.py.txt"
    target.write_text(fixture.read_text(encoding="utf8"), encoding="utf8")


def product():
    from marvin import runtime
    from marvin.updates import transaction as tx
    tx.installed = lambda: True
    tx.autostart = lambda: False
    # Substitute the release feed and installation registration only.
    runtime.Updates.start = lambda self: None
    original = runtime.PanelHost.open
    def panel_open(host):
        original(host)
        # Visible only in the disposable test directory, never in the package.
        (tx.DATA / "test-panel").write_text(host.panel_token)
    runtime.PanelHost.open = panel_open
    del sys.argv[1]
    runtime.main()


def exercise(root, crash):
    from marvin.core import ipc
    from marvin.core.catalog import CATALOG
    from marvin.core.component import MSI_SHA256
    from marvin.core.storage import SCHEMAS, Store
    from marvin.mcp.policy import PolicyFiles
    from marvin.pr_testing import session
    from marvin.updates import transaction as tx
    import psutil
    from marvin.core.config import remember_key, read_key

    app = QCoreApplication([])
    for directory in (tx.PROFILE, tx.WORK, session.ROOT):
        directory.mkdir(parents=True)
    tx.write(tx.PROFILE.parent / 'initialized.json', {'profile': 'user'})
    tx.write(tx.WORK / 'preferences.json', {'channel':'Preview'})
    (tx.PROFILE / 'helper-install-declined').write_text(MSI_SHA256)
    tx.write(tx.PROFILE / 'settings.json', {'tunnel_id':'tunnel_fixture','connect_at_start':False})
    PolicyFiles(tx.PROFILE / 'access-policy.json', CATALOG.bindings).save({'read','dot_events'})
    if os.name == 'nt':
        remember_key(tx.PROFILE, 'tunnel_fixture', 'qa-synthetic')
    for name in SCHEMAS:
        with closing(Store(tx.PROFILE, name)):
            pass
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    processes = []
    def start_product(port):
        processes.append(subprocess.Popen([sys.executable, HERE, 'product', '--port', str(port)]))
    def candidate(bundle, profile, port):
        args = [sys.executable, '-m', 'marvin', '--port', str(port), '--profile', str(profile)]
        if os.name == 'nt':
            return session.WindowsChild(args, os.environ.copy(), bundle)
        proc = subprocess.Popen(args, start_new_session=True)
        class Child:
            poll = proc.poll
            def stop(self):
                import signal
                try:
                    os.killpg(proc.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                proc.wait(10)
        return Child()

    def await_status(profile):
        for _ in range(240):
            if processes[-1].poll() is not None and profile == tx.PROFILE:
                raise RuntimeError("Installed fixture exited early")
            try:
                status = ipc.request(profile, 'status')
                # A freshly opened Windows panel can precede the machine-component
                # probe. The installed runtime correctly rejects handoff while it runs.
                if (status.get('ui_pid') and status['mcp'] == 'listening'
                        and status['helper']['state'] not in {'checking', 'installing'}):
                    return status
            except (ValueError, OSError):
                pass
            time.sleep(.25)
        raise AssertionError('No panel for ' + profile.name)

    def check_gateway(status):
        import httpx

        assert status["onboarding"]["local_ready"]
        process = psutil.Process(status["pid"])
        assert any(c.status == psutil.CONN_LISTEN and c.laddr == ("127.0.0.1", port)
                   for c in process.net_connections(kind="tcp"))
        with httpx.Client(trust_env=False, headers={"Accept": "application/json, text/event-stream"}) as client:
            def request(method, **params):
                reply = client.post(f"http://127.0.0.1:{port}/mcp", json=dict(
                    jsonrpc="2.0", method=method, id=1, params=params))
                reply.raise_for_status()
                return reply.json()["result"]

            request("initialize", protocolVersion="2025-11-25", capabilities={},
                    clientInfo=dict(name="handoff-test", version="1"))
            assert "marvin_get_status" in {tool["name"] for tool in request("tools/list")["tools"]}
            result = request("tools/call", name="marvin_get_status", arguments={})
            assert not result.get("isError"), result.get("structuredContent", {}).get("code")

    # Simulate the capability shipped in a current Portable archive.
    from marvin.pr_testing import isolation
    import shutil
    package = root / "python/Lib/site-packages/marvin/pr_testing"
    package.mkdir(parents=True)
    shutil.copyfile(isolation.__file__, package / "isolation.py")
    for store in SCHEMAS:
        declaration = Path(store) / ("schema.py" if store in {"core", "dot"} else "descriptor.py")
        (package.parent / store).mkdir()
        shutil.copyfile(Path(isolation.__file__).parents[1] / declaration, package.parent / declaration)
    legacy = root / "legacy"
    core = legacy / "python/Lib/site-packages/marvin/core"
    core.mkdir(parents=True)
    legacy_tunnel(core / "tunnel.py")
    selections = [(SimpleNamespace(pr=n, head=s*40, revision=s*40, artifact=i, version=f"acceptance.{i}"), legacy if i == 2 else root)
                  for i,(n,s) in enumerate([(11,'a'),(11,'b'),(12,'c')],1)]
    incoming = queue.Queue()
    seen = []
    def progress(message):
        if not message.startswith('Тестовый режим'):
            return
        profile, = session.ROOT.glob('session-*/profile')
        status = await_status(profile)
        assert processes[0].wait(timeout=10) == 0
        check_gateway(status)
        offline = len(seen) == 1
        assert ('без туннеля' in message) == offline
        assert status['settings']['tunnel_id'] == ('' if offline else 'tunnel_fixture')
        assert {entry['name'] for entry in status['storage']} == set(SCHEMAS)
        assert not status['updates']['enabled']
        if offline:
            assert not list(profile.glob('key-*.dpapi'))
        elif os.name == 'nt':
            assert read_key(profile, 'tunnel_fixture', '') == 'qa-synthetic'
        assert not (profile / 'test-write').exists()
        (profile / 'test-write').touch()
        seen.append(status['pid'])
        assert len(set(seen)) == len(seen)
        if crash:
            psutil.Process(status['pid']).kill()
        elif len(seen) < len(selections):
            incoming.put(selections[len(seen)])
        else:
            # Double-clicking the original shortcut follows installed_entry().
            parallel = subprocess.Popen([sys.executable, HERE, 'product','--port',str(port)])
            assert parallel.wait(30) == 0
    try:
        start_product(port)
        original = await_status(tx.PROFILE)
        check_gateway(original)
        assert original['updates']['channel'] == 'Preview'
        token = (tx.DATA/'test-panel').read_text()
        with (tx.exclusive(session.ROOT/'session.lock'),
              patch.object(session, 'launch_product', start_product),
              patch.object(session, 'launch_test', candidate)):
            try:
                session.run_session(selections[0], incoming, token, progress)
            except ValueError as exc:
                if not crash or 'заверш' not in str(exc):
                    raise
        restored = await_status(tx.PROFILE)
        check_gateway(restored)
        assert restored['pid'] != original['pid']
        assert restored['updates']['channel'] == 'Preview'
        assert restored['settings'] == original['settings']
        if os.name == 'nt':
            assert read_key(tx.PROFILE, 'tunnel_fixture', '') == 'qa-synthetic'
        assert restored['storage'] and not (tx.PROFILE/'test-write').exists()
        assert not session.ACTIVE.exists()
        assert len(seen) == (1 if crash else 3)
        for pid in seen:
            assert not psutil.pid_exists(pid) or psutil.Process(pid).status() == psutil.STATUS_ZOMBIE
        print(tx.read(session.REPORT), flush=True)
    finally:
        try:
            ipc.request(tx.PROFILE, 'shutdown')
        except (OSError, ValueError):
            pass
        for proc in processes:
            try:
                proc.wait(20)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


def window_probe():
    from marvin.pr_testing import window
    from marvin.updates import transaction as tx
    tx.installed = lambda: True
    window.artifacts.catalog = lambda root: []
    display = window.Acceptance.display

    def observe(panel, text):
        display(panel, text)
        if not panel.loading and not panel.ended and not panel.launchFailed:
            tx.write(tx.DATA / "probe.json", dict(note=text))
            if os.environ.get("TEST_PR_RETURN") == "failure":
                panel.running = True
                panel.finish(("Ошибка запуска", True, True))
                def check():
                    assert panel.launchFailed and not panel.complete and panel.diagnostic
                    assert (window.session.ROOT / "session.lock").exists()
                    tx.write(tx.DATA / "probe.json", dict(note="retry"))
                    window.QApplication.topLevelWindows()[0].close()
                window.QTimer.singleShot(4600, check)
            elif os.environ.get("TEST_PR_RETURN"):
                window.QApplication.topLevelWindows()[0].showMinimized()
                panel.running = True
                panel.finish(("Рабочий Marvin запущен.", True, False))
            else:
                QCoreApplication.quit()

    window.Acceptance.display = observe
    if os.environ.get("TEST_PR_RETURN") == "failure":
        with patch.object(window.psutil.Process, "is_running", return_value=False):
            window.main()
    else:
        window.main()


if __name__ == '__main__':
    if sys.argv[1:] and sys.argv[1] == 'product':
        product()
    elif sys.argv[1:] == ['marvin']:
        window_probe()
    else:
        crash = '--crash' in sys.argv
        with tempfile.TemporaryDirectory(prefix='marvin-pr-cycle-') as directory:
            # GetTempPath may return the runner account's short (8.3) path.
            directory = str(Path(directory).resolve())
            os.environ['LOCALAPPDATA'] = directory
            os.environ['ELITE_JOURNAL_DIR'] = str(Path(directory) / 'game-journals')
            os.environ.pop('CONTROL_PLANE_API_KEY', None)
            os.environ['CODEX_HOME'] = str(Path(directory) / 'codex-home')
            os.environ['QT_QPA_PLATFORM'] = 'offscreen'
            os.environ['QT_QUICK_BACKEND'] = 'software'
            exercise(Path(directory), crash)
