#!/bin/bash
# Build from the named Git tree only. No credentials, host paths or Desktop runtime.
set -euo pipefail
umask 022
out=$(realpath -m "${1:?output directory required}")
revision=$(git rev-parse --verify HEAD)
SOURCE_DATE_EPOCH=$(git show -s --format=%ct HEAD)
export SOURCE_DATE_EPOCH
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
mkdir "$work/source" "$work/release" "$work/wheel" "$out"
git archive "$revision" src/marvin packaging/server pyproject.toml README.md uv.lock | tar -x -C "$work/source"
cd "$work/source"
dist="$work/release"
curl -fsSL --retry 3 https://github.com/astral-sh/python-build-standalone/releases/download/20260929/cpython-3.12.14%2B20260929-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz -o python.tar.gz
echo 'ef605200f8174e87ecfc308e52a88127543f85dd5c940dc5e92cab244b98a003  python.tar.gz' | sha256sum -c -
tar -xzf python.tar.gz -C "$dist"
python="$dist/python/bin/python3.12"
uv build packaging/server --python "$python" --wheel --out-dir "$work/wheel"
uv export --quiet --locked --no-dev --no-emit-project --python "$python" -o "$work/constraints.txt"
uv pip install --only-binary=:all: --link-mode copy --python "$python" \
    --target "$dist/python/lib/python3.12/site-packages" -c "$work/constraints.txt" "$work"/wheel/marvin_server-*.whl
# Exclude builder-specific shebangs, absolute wheel URLs and cache timestamps.
site="$dist/python/lib/python3.12/site-packages"
rm -rf -- "$site/bin" "$site"/marvin_server-*.dist-info/{direct_url,uv_cache}.json
sed -i -E '/^bin\//d; /^marvin_server-.*\.dist-info\/(direct_url|uv_cache)\.json,/d' "$site"/*.dist-info/RECORD
uv pip check --python "$python"
"$python" -IB -m marvin.server --help >/dev/null
curl -fsSL --retry 3 https://github.com/openai/tunnel-client/releases/download/v0.0.23/tunnel-client-v0.0.23-linux-amd64.zip -o client.zip
echo 'efec9415c4a565f569d93cb535782428bf53d0ec9566afbb80a352e8525c192f  client.zip' | sha256sum -c -
unzip -q client.zip tunnel-client LICENSE NOTICE '*licenses.txt' -d "$dist"
(cd "$dist" && echo '6e70d8b256390aa4b7382a5a621eb48450e96606700c43e1afa438539c8dd906  tunnel-client' | sha256sum -c -)
chmod 0755 "$dist/tunnel-client"
"$dist/tunnel-client" --version
bash packaging/server/deploy/awg.sh "$dist"
cp -R packaging/server/deploy/{admin,kit} "$dist/"
cp -R packaging/server/n8n "$dist/"
cp packaging/server/deploy/install.py "$dist/kit/"
cp packaging/server/deploy/{*.service,ready.py,backup.py,marvin-serverctl} uv.lock "$dist/"
printf '%s\n' "$revision" > "$dist/REVISION"
cp packaging/server/deploy/{install.py,marvin,Marvin-Forms.cmd} "$out/"
"$python" -IB - "$revision" "$out" <<'PYTHON'
import json, sys
from pathlib import Path
from marvin.core.schema import CORE_SCHEMA

history = json.loads(Path("packaging/server/deploy/kit/history.json").read_text())
metadata = dict(format=1, platform="debian13-amd64", revision=sys.argv[1],
                version=history[0]["version"], history=history, core_schema=len(CORE_SCHEMA))
Path(sys.argv[2], "release.json").write_text(json.dumps(metadata, ensure_ascii=False) + "\n")
PYTHON
archive="marvin-server-$revision.tar.gz"
tar -C "$dist" --owner=0 --group=0 --mode='go-w,a+rX' --sort=name --mtime="@$SOURCE_DATE_EPOCH" \
    --exclude='__pycache__' -cf - . | gzip -n > "$out/$archive"
cd "$out"
sha256sum install.py "$archive" marvin release.json Marvin-Forms.cmd | tee SHA256SUMS
