#!/bin/bash
# Inside the disposable Debian guest only. No real owner credentials or remote control plane.
set -eu
cd /root
umask 077
cat > poll.py <<'PY'
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import time, json
class Peer(BaseHTTPRequestHandler):
 def log_message(self,*a):pass
 def do_GET(self):
    poll=self.path.split('?')[0].endswith('/poll')
    if poll:time.sleep(.4)
    data=json.dumps(dict(commands=[]) if poll else {}).encode()
    self.send_response(200)
    self.send_header('Content-Type','application/json')
    self.send_header('Content-Length',str(len(data)))
    self.end_headers();self.wfile.write(data)
 def do_POST(self):
    self.rfile.read(int(self.headers.get('Content-Length',0)))
    self.do_GET()
ThreadingHTTPServer(('127.0.0.1',17885),Peer).serve_forever()
PY
systemd-run --unit=qa-poll /usr/bin/python3 -I /root/poll.py
systemctl set-environment CONTROL_PLANE_BASE_URL=http://127.0.0.1:17885
current=/opt/marvin-server/current
"$current/python/bin/python3.12" -IB - <<'PY'
import os,sys,secrets
from pathlib import Path
sys.path.insert(0,"/opt/marvin-server/current/kit")
import administration as a
from common import managed
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding,PublicFormat,PrivateFormat,NoEncryption
managed(a.CONFIG/'control-plane',secrets.token_hex(32))
managed(a.CONFIG/'tunnel.env','CONTROL_PLANE_TUNNEL_ID=tunnel_0123456789abcdef0123456789abcdef\n')
a.core.ctl("enable","--now",a.core.TUNNEL)
pwd=secrets.token_hex(24)
Path("/root/admin-test").write_text(pwd)
a.provision(pwd)
key=ec.generate_private_key(ec.SECP256R1())
Path("/root/testkey").write_bytes(key.private_bytes(Encoding.PEM,PrivateFormat.PKCS8,NoEncryption()))
point=key.public_key().public_bytes(Encoding.X962,PublicFormat.UncompressedPoint).hex()
managed(a.PINS / a.fingerprint(point),point)
assert a.enrolled()
Path("/root/id").write_text(a.identity()[0].splitlines()[0])
PY
for grant in server_read server_command; do runuser -u marvin -- "$current/marvin-serverctl" policy grant "$grant" --scope always; done
systemctl restart marvin-server
systemctl start marvin-tunnel
systemctl reset-failed marvin-server marvin-tunnel
systemctl is-active marvin-server marvin-tunnel marvin-review
ip addr add 192.168.1.123/24 dev "$(ip -o -4 addr show scope global|awk '{print $2;exit}')"
"$current/python/bin/python3.12" -IB -c 'import sys;sys.path.insert(0,"/opt/marvin-server/current/kit");import administration as a;print(a.report())'
test "$(readlink "$current")" = 634d5267e540750e7755cdd791e33c8b04bf4b7c4c1b9f599c7c05e54b66d438
sha256sum /etc/marvin-server/{approvers/*,marvin-route,tunnel.env,control-plane} /var/lib/marvin-server/state/access-policy.json >/root/baseline
test -e /root/transition/upgrade.py
cd /root/transition
sqv --keyring marvin.pgp --signature-file UPDATE.sig UPDATE
sha256sum --strict -c UPDATE >/dev/null
# Inject one failure after publishing in this test process only. Prove
# recovery and read the actual report through 0.1.3 without a root grant.
"$current/python/bin/python3.12" -IB - <<'FAULT'
import sys
from pathlib import Path
sys.path.insert(0,"/root/transition")
import upgrade
step = upgrade.Progress.step
def fault(progress, stage):
    step(progress, stage)
    if stage == "identity":
        raise RuntimeError("PRIVATE_MARKER_MUST_NOT_LEAK")
upgrade.Progress.step = fault
try:
    upgrade.main("192.168.1.123/24", Path("/root/id").read_text())
except RuntimeError as error:
    assert str(error) == "PRIVATE_MARKER_MUST_NOT_LEAK"
else:
    raise AssertionError("fault not reached")
FAULT
sha256sum --strict -c /root/baseline
test "$(readlink "$current")" = 634d5267e540750e7755cdd791e33c8b04bf4b7c4c1b9f599c7c05e54b66d438
systemctl reset-failed marvin-server marvin-tunnel
"$current/python/bin/python3.12" -IB /root/check_admin.py transition
for attempt in {1..230}; do
    if grep -qs '"state": "succeeded"' /opt/marvin-server/qa-transition.json; then break; fi
    if systemctl is-failed --quiet qa-transition.service; then break; fi
    sleep 1
done
grep -q '"state": "succeeded"' /opt/marvin-server/qa-transition.json || {
    journalctl -q --no-pager -u qa-transition.service -n 40 -o cat
    journalctl -q --no-pager -u marvin-server -n 16 -o cat
    runuser -u marvin-shell -- cat /opt/marvin-server/qa-transition.json
    exit 1
}
sha256sum --strict -c /root/baseline
runuser -u marvin-shell -- cat /opt/marvin-server/qa-transition.json
grep -q '"state": "succeeded"' /opt/marvin-server/qa-transition.json
runuser -u marvin -- "$current/marvin-serverctl" policy list | grep -E '^server_(command|admin) .*постоянно$' | grep -c . | grep -qx 2
"$current/python/bin/python3.12" -IB /root/check_admin.py restarted
echo "Real QA 0.1.3 upgrade with enrolled key, live tunnel, persistent grants OK"
