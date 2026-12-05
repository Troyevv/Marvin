"""CI-only timing of MFT enumeration on the disposable paired benchmark VHDX."""

from collections import Counter, defaultdict
from contextlib import closing
import json
import os
from pathlib import Path
import re
import stat
import struct
import sys
import time


def count_page(raw, subdirs, files):
    if len(raw) < 8:
        raise ValueError("truncated MFT page")
    pos = 8
    total = 0
    while pos < len(raw):
        if len(raw) - pos < 8:
            raise ValueError("truncated MFT record")
        length, version = struct.unpack_from("<IH", raw, pos)
        width = {2: 8, 3: 16}.get(version)
        if not width or length < 60 + 2 * (width - 8) or length > len(raw) - pos:
            raise ValueError("unsupported MFT record")
        start = pos + 8
        fid = int.from_bytes(raw[start:start + width], "little")
        parent = int.from_bytes(raw[start + width:start + 2 * width], "little")
        attributes = struct.unpack_from("<I", raw, start + 2 * width + 28)[0]
        # Omit every name and omit all reparse points from fixture coverage.
        if not attributes & 0x400:
            if attributes & 0x10:
                subdirs[parent].append(fid)
            else:
                files[parent] += 1
        total += 1
        pos += length
    return struct.unpack_from("<Q", raw)[0], total


def count_subtree(root_id, subdirs, files):
    pending, visited = [root_id], set()
    count = 0
    while pending:
        fid = pending.pop()
        if fid in visited:
            continue
        visited.add(fid)
        count += files[fid]
        pending.extend(subdirs.get(fid, ()))
    return count


def benchmark(drive):
    import psutil
    import pywintypes
    import win32api
    import win32file

    if os.environ.get("GITHUB_ACTIONS") != "true" or not re.fullmatch("[A-Z]:", drive):
        raise RuntimeError("disposable GitHub runner volume required")
    root = Path(drive + "\\")
    label, _, _, _, fs = win32api.GetVolumeInformation(str(root))
    if drive == os.environ["SystemDrive"].upper() or fs != "NTFS" or label != "Marvin journal QA":
        raise RuntimeError("disposable NTFS VHDX required")

    lab = root / "permitted" / "index-cost95"
    bulk = lab / "scope" / "bulk"
    for part in [*reversed(bulk.parents), bulk, lab / ".index95-fixture"]:
        if part.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise RuntimeError("unexpected redirected fixture")
    fixture_id = bulk.stat().st_ino
    expected = 100_000
    subdirs, files = defaultdict(list), Counter()
    total = pages = returned_bytes = cursor = 0
    proc = psutil.Process()
    cpu = time.process_time()
    started = time.perf_counter()
    # A read-only handle to the one VHDX verified by its creating PowerShell job.
    # The script is outside the installed package. Its sole IOCTL is ENUM_USN_DATA.
    with closing(win32file.CreateFile("\\\\.\\" + drive, 0x80000000, 7, None, 3, 0, None)) as handle:
        while True:
            request = struct.pack("<Qqq", cursor, 0, (1 << 63) - 1)
            try:
                page = win32file.DeviceIoControl(handle, 0x900B3, request, 256 * 1024)
            except pywintypes.error as exc:
                if exc.winerror == 38:  # ERROR_HANDLE_EOF
                    break
                raise RuntimeError(f"MFT enumeration failed, Win32={exc.winerror}") from None
            after, records = count_page(page, subdirs, files)
            if after <= cursor:
                raise ValueError("non-advancing MFT cursor")
            cursor = after
            pages += 1
            returned_bytes += len(page)
            total += records
    count = count_subtree(fixture_id, subdirs, files)
    elapsed = time.perf_counter() - started
    print("MFT_COST95", json.dumps({
        "volume_records": total, "fixture_files": count, "pages": pages,
        "returned_bytes": returned_bytes, "warm_seconds": round(elapsed, 4),
        "process_cpu_s": round(time.process_time() - cpu, 4),
        "peak_process_rss_bytes": proc.memory_info().peak_wset,
    }), flush=True)
    if count != expected:
        raise RuntimeError("MFT records did not match the paired fixture")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("expected disposable VHDX drive letter")
    benchmark(sys.argv[1])
