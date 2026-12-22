#!/bin/bash
# Build the upstream userspace client without DKMS or third-party apt sources.
set -euo pipefail
out=$1
mkdir awg
if [[ $(go version 2>/dev/null || true) != "go version go1.26.12 linux/amd64" ]]; then
    curl -fsSL --retry 3 https://go.dev/dl/go1.26.12.linux-amd64.tar.gz -o compiler.tar.gz
    echo '625e6b3f7170876645a980a9c5813c1bba8b3182ba2d06f002b8dcbb599b9f1f  compiler.tar.gz' | sha256sum -c -
    tar xzf compiler.tar.gz
    export PATH="$PWD/go/bin:$PATH"
fi
curl -fsSL --retry 3 https://codeload.github.com/amnezia-vpn/amneziawg-go/tar.gz/1015ffbe5c7c17b1911521bdd9c8f63b8bfc5c11 -o awg.tar.gz
echo '62a399236a21b3b7e36d377e01719eb5fb5d66fbebbf945d647dcbe19d0790d7  awg.tar.gz' | sha256sum -c -
tar xzf awg.tar.gz -C awg --strip-components=1
cd awg
CGO_ENABLED=0 go build -mod=readonly -buildvcs=false -trimpath -o "$out/amneziawg-go" .
cp LICENSE "$out/AmneziaWG-LICENSE"
(cd "$out" && echo 'ea504eee87594ee79f9b650a9cfd1154e5c7ab202cf9b8067ec86593beceefa7  amneziawg-go' | sha256sum -c -)
