"""Opt-in IPC A/B experiment after installed QA. No change to release packages."""
from contextlib import contextmanager, ExitStack
import hashlib
import json
import multiprocessing as mp
import os
from pathlib import Path
import platform
import sys
import tempfile
import threading
import time

import psutil
from PySide6 import __version__ as pyside
from PySide6.QtCore import QCoreApplication
from PySide6.QtNetwork import QLocalServer, QLocalSocket

from marvin.core import ipc
from marvin.updates import transaction as tx
from probe import calibrate
from worker import worker

CTX = mp.get_context("spawn")


def read(pipe, seconds=90):
    if not pipe.poll(seconds):
        raise TimeoutError("Disposable process missed deadline")
    return pipe.recv()


@contextmanager
def child(target, *args):
    parent, remote = CTX.Pipe()
    proc = CTX.Process(target=target, args=(remote, *args))
    proc.start()
    remote.close()
    try:
        if read(parent, 30) != "ready":
            raise RuntimeError("Missing startup acknowledgement")
        yield proc, parent
        proc.join(15)
        if proc.is_alive():
            raise TimeoutError("Disposable process did not exit")
    finally:
        parent.close()
        if proc.is_alive():
            proc.kill()
            proc.join(10)
        proc.close()


def request(profile, pid):
    start = time.perf_counter()
    if ipc.request(profile, "status") != {"pid": pid}:
        raise RuntimeError("Response belongs to the wrong server")
    return round(1000 * (time.perf_counter() - start), 3)


def client(pipe, profile, pid):
    app = QCoreApplication([])
    with pipe:
        request(profile, pid)
        pipe.send("ready")
        count = read(pipe)
        pipe.send([request(profile, pid) for _ in range(count)])


@contextmanager
def resources(pid):
    process = psutil.Process(pid)
    stop = threading.Event()
    usage = {}

    def cpu():
        times = process.cpu_times()
        return times.user + times.system

    def observe():
        while not stop.wait(.05):
            usage["peak"] = max(usage["peak"], process.memory_info().rss)

    usage["peak"] = process.memory_info().rss
    observer = threading.Thread(target=observe)
    observer.start()
    start, before = time.perf_counter(), cpu()
    try:
        yield usage
    finally:
        elapsed, cost = time.perf_counter() - start, cpu() - before
        stop.set()
        observer.join()
        peak = max(usage.pop("peak"), process.memory_info().rss)
        usage.update(wall_s=round(elapsed, 4), cpu_s=round(cost, 4),
                     cpu_pct=round(100 * cost / elapsed, 2), rss_mib=round(peak / 2**20, 2))


def digest(root):
    files = {}
    for path in tx.files(root):
        relative = path.relative_to(root)
        if "__pycache__" not in relative.parts:
            with path.open("rb") as stream:
                files[relative] = hashlib.file_digest(stream, "sha256").digest()
    return files


def stop_server(proc, pipe):
    begin = time.perf_counter()
    pipe.send(("close", None))
    if read(pipe, 15) != "closed":
        raise RuntimeError("Close not acknowledged")
    closed = time.perf_counter()
    proc.join(15)
    if proc.exitcode != 0:
        raise RuntimeError("Server exit failed")
    return dict(close_ms=round(1000 * (closed - begin), 2),
                exit_ms=round(1000 * (time.perf_counter() - begin), 2))


def trial(mode, profile, source, reference, record):
    with child(worker, mode, profile, source) as (proc, pipe):
        with resources(proc.pid) as usage:
            time.sleep(5)
        record(kind="idle", **usage)
        for group in (1, 4):
            with ExitStack() as stack:
                clients = [stack.enter_context(child(client, profile, proc.pid)) for _ in range(group)]
                with resources(proc.pid) as usage:
                    for _, remote in clients:
                        remote.send(512)
                    timings = [ms for _, remote in clients for ms in read(remote)]
                for peer, _ in clients:
                    peer.join(15)
                    if peer.exitcode != 0:
                        raise RuntimeError("IPC client failed")
                record(kind=f"requests-{group}", latency_ms=timings, **usage)
        for command in ("threads", "jobs", "size", "copy", "cleanup"):
            with resources(proc.pid) as usage:
                pipe.send((command, None))
                duration, result = read(pipe, 300)
            if command == "copy":
                destination = profile / "copy"
                if digest(destination) != reference or any(
                        (destination / name).samefile(source / name) for name in reference):
                    raise RuntimeError("Independent copy validation failed")
            if command == "size" and result != tx.size(source):
                raise RuntimeError("Tree changed during trial")
            record(kind=command, operation_s=duration, result=result, **usage)
        endpoint = ipc.Endpoint.model_validate_json((profile / "instance.json").read_bytes())
        sock = QLocalSocket()
        try:
            sock.connectToServer(endpoint.name)
            if not sock.waitForConnected(1500):
                raise RuntimeError("Missing connection for delayed client")
            ipc.receive(sock, ipc.Hello, 3)
            time.sleep(.035)
            pipe.send(("mark", time.perf_counter()))
            time.sleep(.35)
        finally:
            sock.abort()
        _, marker = read(pipe)
        reconnect = request(profile, proc.pid)
        record(kind="shutdown", stalled_ms=marker, reconnect_ms=reconnect, **stop_server(proc, pipe))


def restart(mode, profile, source, record):
    with child(worker, mode, profile, source) as (proc, pipe):
        request(profile, proc.pid)
        pipe.send(("claim", None))
        _, job = read(pipe)
        endpoint = ipc.Endpoint.model_validate_json((profile / "instance.json").read_bytes())
        proc.kill()
        proc.join(10)
        if proc.exitcode in (None, 0):
            raise RuntimeError("No forced exit")
    try:
        ipc.request(profile, "status")
    except ConnectionError:
        pass
    else:
        raise RuntimeError("Stale endpoint still responds")
    finally:
        if os.name != "nt":
            QLocalServer.removeServer(endpoint.name)
    with child(worker, mode, profile, source) as (proc, pipe):
        current = ipc.Endpoint.model_validate_json((profile / "instance.json").read_bytes())
        if current.name == endpoint.name or current.instance == endpoint.instance:
            raise RuntimeError("Endpoint was reused")
        first = request(profile, proc.pid)
        # Keep a connected client silent beyond the unchanged read deadline.
        sock = QLocalSocket()
        try:
            sock.connectToServer(current.name)
            if not sock.waitForConnected(1500):
                raise RuntimeError("Missing connection for timeout control")
            ipc.receive(sock, ipc.Hello, 3)
            start = time.perf_counter()
            if not sock.waitForDisconnected(4000):
                raise RuntimeError("Silent peer was not disconnected")
            timeout_ms = round(1000 * (time.perf_counter() - start), 2)
        finally:
            sock.abort()
        after_timeout = request(profile, proc.pid)
        pipe.send(("jobs", job))
        elapsed, count = read(pipe)
        record(kind="recovery", first_ms=first, recovered=count, job_s=elapsed,
               timeout_ms=timeout_ms, reconnect_ms=after_timeout, **stop_server(proc, pipe))


def run(root, source, library, output):
    app = QCoreApplication([])

    def record(**data):
        with output.open("a", encoding="utf-8") as stream:
            print(json.dumps(data), file=stream)
        print("QA_IPC", json.dumps({k: v for k, v in data.items() if not isinstance(v, list)}), flush=True)

    if output.exists():
        raise FileExistsError("Use a fresh output file for every experiment")
    reference = digest(source)
    if not reference:
        raise RuntimeError("Empty fixture")
    record(kind="host", system=platform.system(), python=platform.python_version(), pyside=pyside,
           bytes=tx.size(source), files=len(reference), cpus=os.cpu_count())
    calibrate(library, record)
    modes = ["current", "event"]
    for i in range(4):
        order = i % len(modes)
        for mode in modes[order:] + modes[:order]:
            with tempfile.TemporaryDirectory(dir=root) as temp:
                trial(mode, Path(temp), source, reference,
                      lambda **row: record(mode=mode, trial=i + 1, **row))
    for mode in modes:
        with tempfile.TemporaryDirectory(dir=root) as temp:
            restart(mode, Path(temp), source, lambda **row: record(mode=mode, **row))


if __name__ == "__main__":
    if os.name == "nt":
        import ctypes
        evidence = Path(os.environ["MARVIN_QA_EVIDENCE"])
        if (ctypes.windll.shell32.IsUserAnAdmin() or tx.JOURNAL.exists()
                or tx.current_version() != "v0.1.2" or not (evidence / "cycle.json").is_file()):
            raise RuntimeError("Expected ordinary QA owner after a successful update")
        library = Path(os.environ["MARVIN_QA_RELEASES"]) / "ipc-probe/Release/gil_probe.dll"
        run(tx.WORK, tx.CURRENT, library, evidence / "ipc-experiment.jsonl")
    else:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "files"
            source.mkdir()
            for i in range(4800):
                (source / f"файл {i}").write_bytes(b"x" * 4096)
            run(root, source, Path(sys.argv[1]).resolve(), Path(sys.argv[2]))
