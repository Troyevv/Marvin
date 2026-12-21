#!/usr/bin/env bash
# Build MarvinX4.dll on macOS or Linux (cross-compile) or in an MSYS2 shell.
#
# X4 does not need to be installed: the DLL imports lua51_64.dll by name, and
# the import library comes from lua51_64.def. The output carries no timestamp,
# so the same compiler gives the same bytes on every run.
#
# Debian trixie UCRT64, see docs/integration/Marvin-Gaming/X4.md
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
OUT="${OUT:-$ROOT/src/marvin/gaming/x4_live/MarvinX4.dll}"
CC="${CC:-x86_64-w64-mingw32ucrt-gcc}"
DLLTOOL="${DLLTOOL:-${CC%gcc}dlltool}"

for tool in "$CC" "$DLLTOOL"; do
  command -v "$tool" >/dev/null || {
    echo "not found: $tool (see the header of this script)" >&2
    exit 1
  }
done

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

mkdir -p "$(dirname "$OUT")"
# dlltool names symbols after the -l path, so it runs inside $TMP with a bare
# file name: a temp directory in the path would change the output every run.
(cd "$TMP" && "$DLLTOOL" -d "$HERE/lua51_64.def" -D lua51_64.dll -l liblua51_64.a)

# Compiled from inside native/ by its relative name, so no absolute path of
# this checkout ends up in the binary.
(
  cd "$HERE"
  "$CC" -shared -O2 -Wall -Wextra \
    -o "$OUT" \
    x4mcp.c \
    "$TMP/liblua51_64.a" \
    -lws2_32 \
    -static-libgcc \
    -Wl,--enable-stdcall-fixup \
    -Wl,--image-base,0x184D00000,--no-insert-timestamp
)

echo "built: $OUT"
command -v file >/dev/null && file "$OUT" || true
