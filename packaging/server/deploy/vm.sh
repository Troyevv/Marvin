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
# A private dummy uplink has routes for both families and no physical peers.
# Check the kernel's actual verdict instead of relying on the ruleset text.
import base64
import os
import socket
import subprocess
import tempfile
from pathlib import Path
import vpn
for command in ("link add wan type dummy", "link set wan up", "addr add 192.168.1.10/24 dev wan",
                "-6 addr add 2001:db8::10/64 dev wan nodad", "route add default dev wan",
                "-6 route add default dev wan"):
    run("ip", *command.split())

def send(address, port, allowed):
    with socket.socket(socket.AF_INET6 if ":" in address else socket.AF_INET, socket.SOCK_DGRAM) as sock:
        try:
            sock.sendto(b"probe", (address, port))
        except PermissionError:
            assert not allowed
        else:
            assert allowed

send("192.168.1.12", 22, True)
send("192.168.1.12", 53, False)
send("198.51.100.1", 443, False)
send("2001:db8::1", 443, False)
send("1.1.1.1", 23456, False)
# Exercise the shipped TUN binary and the real UAPI with disposable keys.
with tempfile.TemporaryDirectory(dir="/root") as folder:
    vpn.CONFIG = Path(folder)
    key = lambda: base64.b64encode(os.urandom(32)).decode()
    path = vpn.CONFIG / "amnezia.conf"
    path.write_text(f"""[Interface]
Address=10.1.0.2/32
PrivateKey={key()}
[Peer]
PublicKey={key()}
AllowedIPs=0.0.0.0/0
Endpoint=1.1.1.1:23456
""")
    path.chmod(0o600)
    with subprocess.Popen(["./amneziawg-go", "-f", vpn.AWG], stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL) as client:
        try:
            vpn.configure()
            assert "10.1.0.2" in vpn.ip("address", "show", vpn.AWG)
            vpn.policy()
            vpn.ip("route", "replace", "default", "dev", vpn.AWG, "table", vpn.TABLE)
            assert vpn.AWG in vpn.ip("route", "get", "198.51.100.1")
        finally:
            client.kill()
            client.wait()
    send("198.51.100.1", 443, False)
    send("192.168.1.12", 22, True)
print("AmneziaWG UAPI, LAN and kernel drops OK")
NETWORK
cd /root/kit
# Disposable owner. No production trust, approvals, credentials or external MCP.
printf 'probe@example.invalid' > /root/email
for label in form password owner; do
    printf 'Aa2!%s' "$(cat /proc/sys/kernel/random/uuid)" > "/root/$label"
done
printf '{"schema":1,"profile":"custom","components":["n8n","desktop"],"files":{"email":"/root/email","password":"/root/password","form":"/root/form","owner":"/root/owner"},"confirm":"%s"}' "$digest" > /root/profile
rc=0
wizard install > /root/result || rc=$?
cat /root/result
test "$rc" = 2
grep -Fq '"n8n_reason": "Нужно подтверждение доверия на клиенте"' /root/result
grep -Fq '"desktop_connected": "awaiting_owner"' /root/result
nft list table inet marvin_workflow | grep -q 'tcp dport 18767 drop'
test -s /opt/marvin-server/.installer/provisioned
systemctl is-active marvin-forms
test "$(curl -sS -o /dev/null -w '%{http_code}' --cacert /etc/marvin-server/marvin-ca.crt -4 https://forms.marvin.localhost:19443/rest/settings)" = 403
test "$(curl -sS -o /dev/null -w '%{http_code}' --cacert /etc/marvin-server/marvin-ca.crt -4 https://forms.marvin.localhost:19443/form/marvin-tools)" = 401
curl -fsS http://127.0.0.1:8766/readyz | grep -Eq '"n8n": *"running"'
compose() { docker compose -p marvin-p2d -f /etc/marvin-server/n8n.yaml "$@"; }
compose stop
systemctl restart marvin-server
invocation=$(systemctl show marvin-server -p InvocationID --value)
curl -fsS http://127.0.0.1:8766/readyz | grep -Eq '"n8n": *"degraded"'
compose start
for i in {1..100}; do
    if curl -fsS http://127.0.0.1:8766/readyz | grep -Eq '"n8n": *"running"'; then break; fi
    sleep 1
done
curl -fsS http://127.0.0.1:8766/readyz | grep -Eq '"n8n": *"running"'
test "$invocation" = "$(systemctl show marvin-server -p InvocationID --value)"
# Exercise the same TTY and confirmation path on this disposable machine.
printf 'yes\n' | script -qec 'bash marvin backup' /dev/null
test -s /opt/marvin-server/.installer/snapshot
printf 'yes\nyes\n' | script -qec 'bash marvin restore' /dev/null
sha256sum -c /root/checks
systemctl is-active marvin-server
printf 'yes\nyes\n' | script -qec 'bash marvin remove --purge' /dev/null
test ! -e /opt/marvin-server/current
test ! -e /var/lib/marvin-server
test -s /opt/marvin-server/.installer/last-snapshot/core.sqlite
! docker volume inspect marvin-p2d_data
GUEST
