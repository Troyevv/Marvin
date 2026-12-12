"""Manual QA only. Compare independent copies of the same installed Windows tree."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import time

import psutil


def inventory(root, *, skip_cache=True):
    """Reject links and unreadable subtrees. Match the coordinator's cache exclusion."""
    def fail(error):
        raise error

    dirs, files = [], []
    for directory, children, names in os.walk(root, onerror=fail):
        base = Path(directory)
        for name in children:
            if (base / name).is_symlink():
                raise ValueError("Unexpected directory link")
        if skip_cache:
            children[:] = [name for name in children if name != "__pycache__"]
        for path in [base, *(base / name for name in names)]:
            info = path.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise ValueError("Unexpected link")
            (dirs if path == base else files).append(path.relative_to(root))
    return dirs, files


def copy(method, source, target):
    if target.exists():
        raise FileExistsError(target)
    if method == "copytree":
        shutil.copytree(source, target, ignore=shutil.ignore_patterns("__pycache__"))
    elif method == "copy2-4":
        dirs, files = inventory(source)
        for name in dirs:
            (target / name).mkdir()
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda name: shutil.copy2(source / name, target / name), files))
        for name in reversed(dirs):
            shutil.copystat(source / name, target / name)
    elif method == "robocopy-4":
        binary = Path(os.environ["SystemRoot"]) / "System32" / "robocopy.exe"
        # New, empty destination. Require files copied and no mismatch/extra/error bits.
        result = subprocess.run([binary, source, target, "/E", "/MT:4", "/COPY:DAT", "/DCOPY:DAT",
                                 "/XJ", "/R:0", "/W:0", "/NFL", "/NDL", "/NP", "/NJH", "/NJS",
                                 "/XD", "__pycache__"], stdout=subprocess.DEVNULL)
        if result.returncode != 1:
            raise OSError(f"Robocopy exit {result.returncode}")
    else:
        raise ValueError(method)


def fingerprint(path):
    info = path.stat()
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").digest()
    return (digest, (info.st_dev, info.st_ino), info.st_nlink, info.st_mtime_ns,
            getattr(info, "st_file_attributes", info.st_mode), info.st_ctime_ns)


def verify(source, target, reference, folders):
    dirs, files = inventory(target, skip_cache=False)
    if set(files) != reference.keys() or set(dirs) != set(folders):
        raise AssertionError("Different path set")
    differences = dict(mtime=0, attributes=0, creation=0)
    for name, expected in reference.items():
        new = target / name
        actual = fingerprint(new)
        if actual[0] != expected[0] or actual[1] == expected[1] or actual[2] != 1:
            raise AssertionError("Contents or independent file identity check failed")
        for key, old, value in zip(differences, expected[3:], actual[3:], strict=True):
            differences[key] += int(old != value)
    differences["directory_mtime"] = sum((target / d).stat().st_mtime_ns != (source / d).stat().st_mtime_ns
                                         for d in folders)
    return differences


def controls(method, root):
    import win32file

    source = root / "Данные с пробелом"
    source.mkdir()
    file = source / "test.dll"
    file.write_bytes(b"original")
    with open(str(file) + ":proof", "wb") as stream:
        stream.write(b"proof")
    protected = source / "readonly.txt"
    protected.touch()
    protected.chmod(stat.S_IREAD)
    (source / "empty").mkdir()
    (source / "__pycache__").mkdir()
    (source / "__pycache__" / "ignored.pyc").touch()
    target = root / "independent"
    # A loaded library may be readable but unavailable for writes/deletion.
    pin = win32file.CreateFile(str(file), win32file.GENERIC_READ, win32file.FILE_SHARE_READ,
                               None, win32file.OPEN_EXISTING, 0, None)
    try:
        copy(method, source, target)
    finally:
        pin.Close()
    new = target / file.name
    if new.samefile(file) or not (target / "empty").is_dir() or (target / "__pycache__").exists():
        raise AssertionError("Invalid copy layout")
    try:
        with open(str(new) + ":proof", "rb") as stream:
            ads = stream.read() == b"proof"
    except FileNotFoundError:
        ads = False
    readonly = bool((target / protected.name).stat().st_file_attributes & stat.FILE_ATTRIBUTE_READONLY)
    new.write_bytes(b"modified")
    if file.read_bytes() != b"original":
        raise AssertionError("Source changed")
    lock = win32file.CreateFile(str(file), win32file.GENERIC_READ, 0, None, win32file.OPEN_EXISTING, 0, None)
    try:
        try:
            copy(method, source, root / "locked")
        except OSError:
            return dict(ads=ads, readonly=readonly, independent=True, lock_rejected=True)
        raise AssertionError("Locked source accepted")
    finally:
        lock.Close()


def sample(method, source, target):
    # Fresh worker for each copy. Sample its process tree, including robocopy.
    start = time.perf_counter()
    python = source / "python" / "python.exe" if os.name == "nt" else sys.executable
    result = target.parent / "duration"
    child = subprocess.Popen([python, "-I", __file__, method, source, target, result])
    worker = psutil.Process(child.pid)
    peak, usage = 0, {}
    while child.poll() is None:
        try:
            processes = [worker, *worker.children(recursive=True)]
        except psutil.NoSuchProcess:
            break
        rss = 0
        for proc in processes:
            try:
                with proc.oneshot():
                    cpu = proc.cpu_times()
                    io = proc.io_counters()
                    rss += proc.memory_info().rss
                    usage[proc.pid] = (cpu.user + cpu.system, io.read_bytes, io.write_bytes)
            except psutil.NoSuchProcess:
                continue
        peak = max(peak, rss)
        time.sleep(.2)
    if child.wait():
        raise RuntimeError(f"Copy failed: {method}")
    cpu, read, write = map(sum, zip(*usage.values()))
    return dict(seconds=float(result.read_text()), wall_s=round(time.perf_counter() - start, 3),
                cpu_s=round(cpu, 3),
                peak_rss_mib=round(peak / 2**20, 1), read_mib=round(read / 2**20, 1),
                write_mib=round(write / 2**20, 1))


def benchmark():
    import ctypes
    import win32api
    from marvin.updates import transaction as tx

    if ctypes.windll.shell32.IsUserAnAdmin() or tx.JOURNAL.exists() or tx.current_version() != "v0.1.2":
        raise RuntimeError("Expected ordinary QA owner after a successful update")
    evidence = Path(os.environ["MARVIN_QA_EVIDENCE"])
    if not (evidence / "cycle.json").is_file() or not (tx.CURRENT / "python").is_dir():
        raise RuntimeError("Missing installed QA evidence")
    methods = ["copytree", "copy2-4", "robocopy-4"]
    tx.size(tx.CURRENT)  # Same ordinary-file and reparse preflight as transaction.prepare.
    folders, files = inventory(tx.CURRENT)
    reference = {name: fingerprint(tx.CURRENT / name) for name in files}
    if not reference or Path("Marvin.exe") not in reference:
        raise RuntimeError("Missing installed application")

    def record(**row):
        with (evidence / "copy-benchmark.jsonl").open("a", encoding="utf-8") as stream:
            print(json.dumps(row), file=stream)
        print("QA_COPY", json.dumps(row), flush=True)

    record(files=len(files), folders=len(folders), processors=os.cpu_count(),
           filesystem=win32api.GetVolumeInformation(tx.CURRENT.anchor)[-1],
           bytes=sum((tx.CURRENT / name).stat().st_size for name in files))
    failures = []
    for method in methods:
        try:
            with tempfile.TemporaryDirectory(dir=tx.WORK) as temp:
                record(method=method, **controls(method, Path(temp)))
        except Exception as exc:
            record(method=method, control_error=type(exc).__name__, winerror=getattr(exc, "winerror", None))
            failures.append(exc)
    # Rotate order so every method runs first, second and third once.
    for i in range(len(methods)):
        for method in methods[i:] + methods[:i]:
            try:
                with tempfile.TemporaryDirectory(dir=tx.WORK) as temp:
                    target = Path(temp) / "runner"
                    metrics = sample(method, tx.CURRENT, target)
                    differences = verify(tx.CURRENT, target, reference, folders)
                    record(method=method, trial=i + 1, differences=differences, **metrics)
            except Exception as exc:
                record(method=method, trial=i + 1, error=type(exc).__name__, winerror=getattr(exc, "winerror", None))
                failures.append(exc)
    if failures:
        raise ExceptionGroup("Copy benchmark checks failed", failures)


if __name__ == "__main__":
    if len(sys.argv) == 1:
        benchmark()
    else:
        start = time.perf_counter()
        copy(sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3]))
        Path(sys.argv[4]).write_text(str(round(time.perf_counter() - start, 3)))
