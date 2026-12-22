"""Two loopback HTTPS origins. Only the form paths go to the n8n container."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from ipaddress import ip_address
import ssl

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from common import managed, require, run, secret, read, save
from install import CONFIG, UNITS, ctl

FORMS = "forms.marvin.localhost"
OWNER = "owner.marvin.localhost"
ORIGIN = f"https://{FORMS}:19443"
APPROVAL = f"https://{OWNER}:18443"
UNIT = "marvin-forms.service"
PEM = serialization.Encoding.PEM


def certificates(labels=("forms", "owner"), *, authority="marvin-ca.crt", marker="pki", title="Marvin local forms", address=None):
    if not read(marker):
        now = datetime.now(timezone.utc)
        ca_key = ec.generate_private_key(ec.SECP256R1())
        issuer = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, title)])

        def certificate(name, key, ca=False):
            subject = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, name)])
            builder = (x509.CertificateBuilder().subject_name(subject).issuer_name(issuer)
                       .public_key(key.public_key()).serial_number(x509.random_serial_number())
                       .not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + timedelta(days=365))
                       .add_extension(x509.BasicConstraints(ca=ca, path_length=0 if ca else None), critical=True))
            if not ca:
                san = x509.IPAddress(ip_address(address)) if address else x509.DNSName(name)
                builder = builder.add_extension(x509.SubjectAlternativeName([san]), critical=False)
            return builder.sign(ca_key, hashes.SHA256())

        ca = certificate(title, ca_key, True)
        managed(CONFIG / authority, ca.public_bytes(PEM).decode())
        for label in labels:
            name = label + ".marvin.localhost"
            key = ec.generate_private_key(ec.SECP256R1())
            managed(CONFIG / (label + ".crt"), certificate(name, key).public_bytes(PEM).decode())
            managed(CONFIG / (label + ".key"), key.private_bytes(
                PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode())
        # The CA private key never leaves memory.
        save(marker, ca.fingerprint(hashes.SHA256()).hex())
    for name in labels:
        run("openssl", "verify", "-CAfile", CONFIG / authority, "-verify_ip" if address else "-verify_hostname",
            address or name + ".marvin.localhost", CONFIG / (name + ".crt"))


def configure_proxy():
    # apache2-bin provides the binary and modules without enabling a public site.
    modules = ("mpm_event", "authz_core", "ssl", "headers", "proxy", "proxy_http", "rewrite")
    lines = [f"LoadModule {name}_module /usr/lib/apache2/modules/mod_{name}.so" for name in modules]
    config = CONFIG / "forms.conf"
    managed(config, "\n".join(lines) + rf"""
ServerName {FORMS}
Listen 127.0.0.1:19443
DefaultRuntimeDir /run/marvin-forms
PidFile /run/marvin-forms/httpd.pid
ErrorLog /dev/null
User www-data
Group www-data
SSLProtocol -all +TLSv1.2 +TLSv1.3
SSLEngine on
SSLCertificateFile {CONFIG}/forms.crt
SSLCertificateKeyFile {CONFIG}/forms.key
ProxyRequests Off
ProxyPreserveHost On
RequestHeader unset Forwarded
RequestHeader unset X-Forwarded-For
RequestHeader unset X-Forwarded-Host
RequestHeader set X-Forwarded-Proto https
RewriteEngine On
RewriteCond %{{HTTP_HOST}} !^forms\.marvin\.localhost:19443$ [NC]
RewriteRule ^ - [F]
<Location />
 Require all denied
</Location>
<LocationMatch "^/(form/marvin-tools/?$|form-waiting/[A-Za-z0-9_-]+/?$|webhook/marvin-result/?$|assets/)">
 Require all granted
</LocationMatch>
ProxyPass / http://127.0.0.1:5678/
ProxyPassReverse / http://127.0.0.1:5678/
""")
    managed(UNITS / UNIT, f"""[Unit]
After=local-fs.target
[Service]
Type=simple
RuntimeDirectory=marvin-forms
ExecStartPre=/usr/sbin/apache2 -t -f {config}
ExecStart=/usr/sbin/apache2 -DFOREGROUND -f {config}
Restart=on-failure
NoNewPrivileges=yes
PrivateTmp=yes
ProtectHome=yes
ProtectSystem=strict
[Install]
WantedBy=multi-user.target
""", 0o644)
    ctl("daemon-reload")
    ctl("enable", "--now", UNIT)


def check(name, port, path, statuses, authority="marvin-ca.crt"):
    address = "127.0.0.1" if name.endswith(".marvin.localhost") else str(ip_address(name))
    code = run("curl", "--noproxy", "*", "--max-time", "8", "--silent", "--output", "/dev/null", "-w", "%{http_code}",
               "--cacert", CONFIG / authority, "--resolve", f"{name}:{port}:{address}",
               f"https://{name}:{port}{path}")
    require(int(code) in statuses, "Проверьте HTTPS и изоляцию " + name)
