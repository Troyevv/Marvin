#!/bin/bash
# Unprivileged check of builder output. Never install a unit or contact a control plane.
set -euo pipefail
umask 022
dist=$(realpath "${1:?builder output required}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
(cd "$dist" && sha256sum -c SHA256SUMS)
python3 -I - "$dist" "$work" <<'PY'
import runpy
import sys
from pathlib import Path

dist, work = map(Path, sys.argv[1:])
installer = runpy.run_path(str(dist / "install.py"))
archive = next(dist.glob("marvin-server-*.tar.gz"))
checksum = (dist / "SHA256SUMS").read_text().splitlines()[1].split()[0]
installer["unpack"](archive, checksum, work)
PY
tree="$work/release"
for unit in "$tree"/*.service "$tree"/admin/*.service "$tree"/admin/*.socket; do
    sed "s|/opt/marvin-server/current|$tree|g" "$unit" > "$work/${unit##*/}"
done
mode=--system
if [[ ! -d /run/systemd ]]; then
    mode=--user
    export XDG_RUNTIME_DIR="$work"
fi
SYSTEMD_UNIT_PATH="$work:/usr/lib/systemd/system" systemd-analyze "$mode" verify \
    --recursive-errors=no --man=no "$work"/*.service "$work"/*.socket
"$tree/python/bin/python3.12" -IB packaging/server/deploy/check.py
"$tree/marvin-serverctl" --help >/dev/null
