#!/bin/bash
# CI-only disposable Debian guest. Never expose a release key to guest code.
set -euo pipefail
bundle=$(realpath "$1")
deploy=$(realpath "$(dirname "$0")")
admin_test=$(realpath "$(dirname "$0")/check_admin.py")
transition=$(realpath "$(dirname "$0")/qa-update.in")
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
# Make a synthetic earlier QA installation of the same Core schema, with
# different archive bytes and its own ephemeral key. Never sign a release here.
mkdir -m 700 previous oldkeys
(
    cd previous
    export GNUPGHOME=$tmp/oldkeys
    if [[ -n ${QA_PREVIOUS:-} ]]; then
        cp "$QA_PREVIOUS"/* .
        sha256sum --strict -c SHA256SUMS
    else
        cp "$bundle"/{marvin,install.py,Marvin-Forms.cmd} .
        archive=$(awk 'NR==2 {print $2}' "$bundle/SHA256SUMS")
        gzip -dc "$bundle/$archive" | gzip -1n > "$archive"
        jq '.version="0.0.1" | .history=[{"version":"0.0.1"}]' "$bundle/release.json" > release.json
        sha256sum install.py "$archive" marvin release.json Marvin-Forms.cmd > SHA256SUMS
    fi
    gpg --batch --passphrase '' --quick-generate-key 'Previous QA' ed25519 sign 1d
    gpg --export > marvin.pgp
    gpg --batch --detach-sign SHA256SUMS
)
qa_file_digest() { sha256sum "$1" | cut -d' ' -f1; }
sed -e "s/@OLD_KEY@/$(qa_file_digest previous/marvin.pgp)/" \
    -e "s/@OLD_DIGEST@/$(awk 'NR==2 {print $1}' previous/SHA256SUMS)/" \
    -e "s/@NEW_KEY@/$(qa_file_digest marvin.pgp)/" -e "s/@NEW_MANIFEST@/$(qa_file_digest "$bundle/SHA256SUMS")/" \
    "$transition" > qa-update
gpg --batch --detach-sign qa-update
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
tar -cf - previous | guest 'sudo tar -xf - -C /root'
tar -cf - marvin.pgp SHA256SUMS.sig qa-update qa-update.sig -C "$bundle" . | guest 'sudo mkdir /root/kit && sudo tar -xf - -C /root/kit'
guest 'sudo tee /root/check_admin.py >/dev/null' < "$admin_test"
if [[ -n ${QA_PREVIOUS:-} ]]; then
    python3 "$deploy/check_transition.py" "$QA_PREVIOUS" "$bundle"
    tar -cf - transition | guest 'sudo tar --no-same-owner -xf - -C /root'
    guest 'sudo tee /root/check_previous.sh >/dev/null' < "$deploy/check_previous.sh"
    guest sudo bash -se <<'QA'
cd /root/previous
umask 077
printf '{"schema":1,"profile":"core","confirm":"%s"}' "$(awk 'NR==2 {print $1}' SHA256SUMS)" > /root/profile
bash marvin install --profile /root/profile
bash /root/check_previous.sh
QA
    exit 0
fi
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
(
    cd /root/previous
    sed "s/$digest/$(awk 'NR==2 {print $1}' SHA256SUMS)/" /root/profile > /root/old-profile
    bash marvin install --profile /root/old-profile
)
current=/opt/marvin-server/current
device_id() {
    runuser -u marvin -- "$current/python/bin/python3.12" -IB -c 'from pathlib import Path
from marvin.server.runtime import read_device
print(read_device(Path("/var/lib/marvin-server/state/core.sqlite")))'
}
identity=$(device_id)
runuser -u marvin -- "$current/marvin-serverctl" policy grant server_read --scope always
sha256sum /etc/marvin-server/marvin-route /var/lib/marvin-server/state/access-policy.json > /root/upgrade
if wizard update; then exit 1; fi
if printf 'no\n' | script -qec 'bash qa-update' /dev/null; then exit 1; fi
cmp /root/previous/marvin.pgp /opt/marvin-server/.installer/release.pgp
before=$(readlink "$current")
# An owner-managed service can be enabled but currently paused. Use a
# disposable profile and never bring up a VPN on the VM's management link.
failover=/etc/systemd/system/marvin-failover.service
install -m 644 "$current/kit/marvin-failover.service" "$failover"
install -D -m 600 "$current/kit/adguard_primary.py" /usr/local/lib/marvin-failover/watch.py
install -d -m 700 /var/lib/marvin-failover
echo '["1.0.0.0/8"]' > /var/lib/marvin-failover/prefixes
/usr/bin/python3 -IB - <<'PROFILE'
import base64, os
from pathlib import Path
key = lambda: base64.b64encode(os.urandom(32)).decode()
Path("/root/amnezia.conf").write_text(f"""[Interface]
Address=100.80.1.2/32
PrivateKey={key()}
[Peer]
PublicKey={key()}
AllowedIPs=0.0.0.0/0
Endpoint=1.1.1.1:23456
""")
PROFILE
systemctl enable marvin-failover.service
sha256sum "$failover" /root/amnezia.conf /usr/local/lib/marvin-failover/watch.py \
    /var/lib/marvin-failover/prefixes > /root/vpn-upgrade
"$current/python/bin/python3.12" -IB /root/check_admin.py
test -d "/opt/marvin-server/$before"
test ! -e /etc/marvin-server/admin-route
test ! -e /etc/systemd/system/marvin-admin-tunnel.service
test "$(readlink "$current")" = "$digest"
cmp marvin.pgp /opt/marvin-server/.installer/release.pgp
cmp /root/previous/marvin.pgp /opt/marvin-server/.installer/release.pgp.previous-qa
test "$(device_id)" = "$identity"
sha256sum -c /root/upgrade
echo "QA transition, device_id, route and access policy OK"
sha256sum -c /root/vpn-upgrade
systemctl is-enabled --quiet marvin-failover.service
test "$(systemctl show -p ActiveState --value marvin-failover.service)" = inactive
wizard status | grep -q '"primary": "adguard"'
chmod 644 /root/amnezia.conf
if wizard plan; then exit 1; fi
chmod 600 /root/amnezia.conf
wizard plan | grep -q '"reserve": "amnezia"'
systemctl disable marvin-failover.service
rm "$failover" /root/amnezia.conf /usr/local/lib/marvin-failover/watch.py /var/lib/marvin-failover/prefixes
systemctl daemon-reload
# Start a fresh systemd rate-limit interval after the distinct upgrade scenario.
systemctl reset-failed marvin-server.service
"$current/python/bin/python3.12" -IB /root/check_admin.py grant
systemctl restart marvin-server
"$current/python/bin/python3.12" -IB /root/check_admin.py restarted
systemctl reset-failed marvin-server.service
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
    header = key()
    path.write_text(f"""[Interface]
Address=10.1.0.2/32
PrivateKey={key()}
Jc=3
Jmin=15
Jmax=90
S1=32
S2=36
S3=40
S4=12
H1=100-199
H2=300
H3=700-745
H4=4294967294-4294967295
I1=<b 0xaabb><r 8>
HeaderProtectionKey={header}
RekeyAfterTime=110-120
RekeyTimeout=5
RejectAfterTime=180-190
KeepaliveTimeout=10
MaxHandshakeAttempts=18-20
ContentPaddingAddition=0-16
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
            # Read back from the shipped client without logging key material.
            with socket.socket(socket.AF_UNIX) as control:
                control.settimeout(4)
                control.connect(f"/run/amneziawg/{vpn.AWG}.sock")
                control.sendall(b"get=1\n\n")
                with control.makefile("r") as stream:
                    fields = {}
                    for row in stream:
                        if not row.strip():
                            break
                        name, value = row.strip().split("=", 1)
                        fields[name] = value
            expected = dict(header_protection_key=base64.b64decode(header).hex(), rekey_after_time="110-120",
                            rekey_timeout="5", reject_after_time="180-190", keepalive_timeout="10",
                            max_handshake_attempts="18-20", content_padding_addition="0-16", errno="0")
            for name, value in expected.items():
                assert fields.get(name) == value, name
            print("AWG 3.1 export readback OK")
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
unshare -n ./python/bin/python3.12 -IB - <<'FAILOVER'
import sys
sys.path.insert(0, "kit")
import adguard_primary as pair
ip = pair.ip
for i, dev in enumerate(("wan", "tun0", pair.dev), 1):
    ip(f"link add {dev} type dummy")
    ip(f"addr add 192.0.2.{i}/32 dev {dev}")
    ip(f"link set {dev} up")
ip("route add default dev wan")
ip("route add 192.168.10.0/24 dev wan")
for net in ("1.0.0.0/8", "8.0.0.0/8", "94.140.14.0/24"):
    ip(f"route add {net} dev tun0 table 880")
ip("rule add pref 30801 lookup 880")
ip("rule add pref 30790 to 8.8.4.4 lookup main")
pair.rule(30752, True)
pair.mirror(pair.prefixes())
pair.select(False, True)
assert "tun0" in pair.route("1.1.1.1")
pair.select(True, True)
for host in ("1.1.1.1", *pair.DNS):
    assert pair.dev in pair.route(host)
assert "tun0" in ip("route get 1.1.1.1 oif tun0")
assert "wan" in pair.route("192.168.10.2") and "wan" in pair.route("8.8.4.4")
assert "wan" in ip("route get 8.8.8.8 ipproto tcp sport 443 dport 48000")
pair.select(False, True)
assert "tun0" in pair.route("1.1.1.1")
ip("link del tun0")
assert pair.dev in pair.route("1.1.1.1")
pair.select(False)
assert "wan" in pair.route("1.1.1.1")
print("AdGuard route handover and pause OK")
FAILOVER
cd /root/kit
# Exercise managed installation and hot provider activation before resuming the ordinary wizard.
lan=$(ip -4 -o addr show scope global | awk 'NR==1 {print $4}')
"$current/python/bin/python3.12" -IB - "$lan" <<'MOBILE'
import sys
sys.path.insert(0, "/opt/marvin-server/current/kit")
import administration
administration.enable_mobile(sys.argv[1])
MOBILE
"$current/python/bin/python3.12" -IB /root/check_admin.py manage "${lan%/*}"
curl -fsS http://127.0.0.1:8766/readyz | grep -Eq '"n8n": *"running"'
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
"$current/python/bin/python3.12" -IB /root/check_admin.py degraded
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
