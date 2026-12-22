#!/bin/bash
# CI-only disposable Debian guest. Never expose a release key to guest code.
set -euo pipefail
bundle=$(realpath "$1")
tmp=$(mktemp -d)
trap 'if [[ -f "$tmp/pid" ]]; then kill "$(cat "$tmp/pid")" || true; fi; rm -rf -- "$tmp"' EXIT
cd "$tmp"
image=debian-13-genericcloud-amd64-20261217-2695.qcow2
curl -fsSL --retry 3 "https://cloud.debian.org/images/cloud/trixie/20261217-2695/$image" -o disk
echo '95353a3ba8480eb3560ccbb6cff82738d9d0fb066cc30fff9ce8d6978468f8cb82d5b935b8f150d3f481f33dba62be6b2236e7a79111e33569762269867a2e42  disk' | sha512sum -c -
qemu-img resize disk 14G
mkdir -m 700 keys
export GNUPGHOME=$tmp/keys
gpg --batch --passphrase '' --quick-generate-key 'Ephemeral QA' ed25519 sign 1d
gpg --export > marvin.pgp
gpg --detach-sign -o SHA256SUMS.sig "$bundle/SHA256SUMS"
ssh-keygen -q -t ed25519 -N '' -f qa
printf '#cloud-config\nusers:\n  - name: verifier\n    shell: /bin/bash\n    sudo: ALL=(ALL) NOPASSWD:ALL\n    ssh_authorized_keys:\n      - %s\n' "$(cat qa.pub)" > user-data
cloud-localds seed user-data
accel=tcg
if [[ -w /dev/kvm ]]; then accel=kvm; fi
qemu-system-x86_64 -accel "$accel" -m 3072 -smp 2 -display none -serial file:console -daemonize -pidfile pid \
  -drive file=disk,if=virtio,format=qcow2 -drive file=seed,if=virtio,format=raw \
  -nic user,model=virtio-net-pci,hostfwd=tcp:127.0.0.1:2222-:22
guest() {
  ssh -i qa -o BatchMode=yes -o ConnectTimeout=3 -o UserKnownHostsFile=known -o StrictHostKeyChecking=accept-new \
    -p 2222 verifier@127.0.0.1 "$@"
}
for _ in {1..100}; do if guest true 2>/dev/null; then break; fi; sleep 3; done
guest 'cloud-init status --wait' || { tail -50 console; exit 1; }
tar -cf - marvin.pgp SHA256SUMS.sig -C "$bundle" . | guest 'sudo mkdir /root/kit && sudo tar -xf - -C /root/kit'
guest sudo bash -se <<'GUEST'
cd /root/kit
test "$(cat /proc/1/comm)" = systemd
digest=$(awk 'NR==2 {print $1}' SHA256SUMS)
umask 077
printf '{"schema":1,"profile":"core","confirm":"%s"}' "$digest" > /root/profile
wizard() { bash marvin "$@" --profile /root/profile; }
cp release.json good
echo x >> release.json
if wizard plan; then exit 1; fi
test ! -e /opt/marvin-server
mv good release.json
wizard plan
test ! -e /opt/marvin-server
wizard install
sha256sum /etc/marvin-server/marvin-route > /root/checks
wizard install
sha256sum -c /root/checks
systemctl is-active marvin-server
! systemctl is-enabled marvin-tunnel
test ! -e /etc/systemd/system/marvin-vpn.service
curl -fsS http://127.0.0.1:8766/readyz
wizard check --offline
apt-get update -qq
DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends nftables
cd /opt/marvin-server/current
./amneziawg-go --version
unshare -n ./python/bin/python3.12 -IB - <<'NETWORK'
import sys
sys.path.insert(0, "kit")
from vpn import rules, run
policy = rules(dict(lan="192.168.1.0/24", endpoint="1.1.1.1", port=23456))
run("nft", "add", "table", "inet", "unrelated")
for _ in range(2):
    run("nft", "-f", "-", data=policy.encode())
assert "unrelated" in run("nft", "list", "tables")
assert run("nft", "list", "table", "inet", "marvin_vpn").count("policy drop") == 2
NETWORK
GUEST
