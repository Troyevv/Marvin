"""Verified per-profile distribution of the Windows Codex text-analysis runtime."""

from marvin.core.language import tr
import os
import platform
import tarfile
import tempfile
from pathlib import Path
from uuid import uuid4

from marvin.core.config import atomic_write
from marvin.core.tunnel_client import check_cancelled, digest, download

VERSION = "0.173.0"
ARCHIVE = "898c1f28feb61d663993a101c2f63c6880fa8922e87e0933cfa3e88f7479f9c0"
URL = f"https://github.com/openai/codex/releases/download/rust-v{VERSION}/codex-package-x86_64-pc-windows-msvc.tar.gz"
FILES = {
    "bin/codex-code-mode-host.exe": "3b0da0e72c5a788c972ccbd5551ebd6fbf5888082afeeb3cd03645309ac4dfb3",
    "bin/codex-exec-server.exe": "423182d5ba0317f252f3d9d5d25c5183caff97e3c6a298bfbef7065ba448d2fa",
    "bin/codex.exe": "ca2ad541683b3743e62bc3fb8b4d226bb4b88b555314e902a9851b45dd5fcaf7",
    "codex-package.json": "303b04e403c941efd865ea6e04d4cd5129b96538144000d4c23e1fc854913729",
    "codex-path/rg.exe": "14231169855ec5205cf5a1b6f1db358ff4aed4247c86b69ce8aae647c77f6680",
    "codex-resources/codex-command-runner.exe": "22d435e7c32114b5b3a7a36e36437494bed04cc459c4360896537ddf8526726f",
    "codex-resources/codex-windows-sandbox-setup.exe": "2502a9fa574c169dcc27fc3a9d702774f99cece88e922cc9d28ee40ee431958d"
}


def client_folder(profile):
    return profile / "clients" / ("codex-" + VERSION)


def installed_binary(profile):
    root = client_folder(profile)
    try:
        name = (root / "current").read_text("ascii")
    except FileNotFoundError:
        return None
    if len(name) != 32 or any(c not in "0123456789abcdef" for c in name):
        raise ValueError("codex_installation")
    folder = root / name
    for member, expected in FILES.items():
        target = folder / member
        if not target.is_file() or digest(target) != expected:
            raise ValueError("codex_installation")
    return folder / "bin/codex.exe"


def unpack(bundle, destination, cancel):
    if digest(bundle) != ARCHIVE:
        raise ValueError(tr("codex.installation", "Codex package checksum mismatch."))
    found = set()
    with tarfile.open(bundle, mode="r|gz") as archive:
        for member in archive:
            check_cancelled(cancel)
            if member.name not in FILES:
                continue
            if member.name in found or not member.isfile() or not 0 < member.size < 512 * 1024**2:
                raise ValueError(tr("codex.installation", "Damaged Codex package contents."))
            target = destination / member.name
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.extractfile(member) as source, target.open("xb") as out:
                while chunk := source.read(1024 * 1024):
                    check_cancelled(cancel)
                    out.write(chunk)
            if digest(target) != FILES[member.name]:
                raise ValueError(tr("codex.installation", "Could not verify Codex file."))
            found.add(member.name)
    if found != FILES.keys():
        raise ValueError(tr("codex.installation", "Required Codex components missing."))


def install(profile, route, cancel, report):
    if os.name != "nt" or platform.machine().lower() not in {"amd64", "x86_64"}:
        raise ValueError(tr("codex.installation", "Automatic installation requires Windows x64."))
    root = client_folder(profile)
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root) as temp:
        archive = Path(temp) / "release.tar.gz"
        download(URL, route, archive, cancel, limit=256 * 1024**2, timeout=600, report=report)
        staged = Path(temp) / "client"
        report(None, None)
        unpack(archive, staged, cancel)
        check_cancelled(cancel)
        name = uuid4().hex
        staged.rename(root / name)
        atomic_write(root / "current", name.encode("ascii"))
