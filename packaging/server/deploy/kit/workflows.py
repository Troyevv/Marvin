"""Private, pinned Compose project and P2 onboarding. Never retry an uncertain POST."""
import base64
import ipaddress
import json
import os
import re
import secrets
import subprocess
import time
from pathlib import Path

import httpx
import private_https as tls
from common import STATE, approved, atomic, managed, read, require, run, save, secret, verify_managed
from install import CONFIG, CURRENT, DATA, PROFILE, PYTHON, SERVER, UNITS, account, as_server, ctl
from marvin.server.n8n.owner import derive

PROJECT = "marvin-p2d"
ROOT = CURRENT / "n8n"
SETTINGS = DATA / "workflow-settings"
KEY = CONFIG / "n8n-key"
COMPOSE = ["docker", "compose", "-p", PROJECT, "-f", CONFIG / "n8n.yaml"]


def subnet(routes):
    occupied = [ipaddress.ip_network(item["dst"], strict=False) for item in routes
                if item.get("dst", "default") != "default"]
    for index in range(248, 0, -1):
        block = ipaddress.ip_network(f"172.29.{index}.0/29")
        if not any(block.overlaps(net) for net in occupied):
            return str(block)
    raise ValueError("Нет свободной сети Docker для n8n")


def prepare():
    run("systemctl", "enable", "--now", "docker.service")
    run("docker", "compose", "version")
    plan = read("compose")
    if not plan:
        require(not run("docker", "ps", "-aq", "--filter", "label=com.docker.compose.project=" + PROJECT)
                and PROJECT + "_data" not in run("docker", "volume", "ls", "-q").split()
                and PROJECT + "_default" not in run("docker", "network", "ls", "--format", "{{.Name}}").split()
                and not (Path("/sys/class/net") / "mv-n8n").exists(), "Заняты ресурсы Docker Marvin")
        routes = json.loads(run("ip", "-j", "-4", "route"))
        for network in run("docker", "network", "ls", "-q").split():
            for item in json.loads(run("docker", "network", "inspect", network))[0]["IPAM"]["Config"] or []:
                if "Subnet" in item and ":" not in item["Subnet"]:
                    routes.append(dict(dst=item["Subnet"]))
        plan = dict(network=subnet(routes), identity=secrets.token_hex(16))
        require(not KEY.exists(), "Чужой ключ n8n")
        save("compose", plan)
    if not KEY.exists():
        require(not plan.get("started") and PROJECT + "_data" not in run("docker", "volume", "ls", "-q").split(),
                "Утрачен ключ шифрования n8n")
        atomic(KEY, secrets.token_hex(32), 0o400)
        os.chown(KEY, 1000, -1)  # container node, parent accessible only to root
    info = KEY.lstat()
    require(info.st_uid == 1000 and info.st_mode == 0o100400 and info.st_nlink == 1, "Неверные права ключа n8n")
    block = ipaddress.ip_network(plan["network"])
    network = str(block[1])
    peer = str(block[2])
    template = (ROOT / "compose.yaml").read_text()
    template = template.replace('    environment:', f'''    labels:
      marvin.owner: "{plan['identity']}"
    networks:
      default:
        ipv4_address: {peer}
    environment:
      WEBHOOK_URL: "{tls.ORIGIN}/"
      N8N_PROXY_HOPS: "1"
      N8N_SECURE_COOKIE: "true"''')
    template = template.replace('  data:\n', f'  data:\n    labels:\n      marvin.owner: "{plan["identity"]}"\n')
    template = re.sub(r"file: \$\{N8N_KEY_FILE[^}]*}", "file: " + str(KEY), template)
    template += f"""
networks:
  default:
    driver_opts:
      com.docker.network.bridge.name: mv-n8n
    ipam:
      config:
        - subnet: {block}
          gateway: {network}
"""
    managed(CONFIG / "n8n.yaml", template)
    image = next(line.split()[1] for line in template.splitlines() if line.strip().startswith("image:"))
    require(re.fullmatch(r"docker.n8n.io/n8nio/n8n:[0-9.]+@sha256:[0-9a-f]{64}", image), "Требуется закреплённый образ")
    if plan.get("started"):
        volume(plan)
    protect_management(network, peer)
    if subprocess.run(["docker", "image", "inspect", image], capture_output=True).returncode:
        run(*COMPOSE, "pull", timeout=900)
    run(*COMPOSE, "up", "-d", "--wait", "--wait-timeout", "180", "--pull", "never", timeout=240)
    volume(plan)
    save("compose", dict(plan, started=True, image=image, host=network, peer=peer))
    return network, peer


def protect_management(host, peer):
    table = "marvin_workflow"
    service = UNITS / "marvin-workflow-filter.service"
    if not read("management-filter"):
        require("table inet " + table not in run("nft", "list", "tables"), "Чужая таблица управления n8n")
    policy = f"""destroy table inet {table}
table inet {table} {{
 chain local_output {{
  type filter hook output priority -110; policy accept;
  ip daddr {{ 127.0.0.1, {peer} }} tcp dport 5678 meta skuid != {{ 0, "marvin", "www-data" }} drop
 }}
 chain input {{
  type filter hook input priority -10; policy accept;
  iifname "mv-n8n" ip saddr {peer} ip daddr {host} tcp dport 18767 accept
  ip daddr {host} tcp dport 18767 drop
 }}
}}
"""
    managed(CONFIG / "management.nft", policy)
    managed(service, f"""[Unit]
Before=docker.service marvin-server.service
After=nftables.service
[Service]
Type=oneshot
ExecStart=/usr/sbin/nft -f {CONFIG}/management.nft
RemainAfterExit=yes
[Install]
WantedBy=multi-user.target
""", 0o644)
    ctl("daemon-reload")
    ctl("enable", "--now", service.name)
    run("nft", "-f", "-", data=policy.encode())
    save("management-filter", True)


def volume(plan):
    verify_managed(CONFIG / "n8n.yaml")
    containers = run("docker", "ps", "-aq", "--filter", "label=com.docker.compose.project=" + PROJECT)
    for cid in containers.split():
        label = run("docker", "inspect", "--format", '{{index .Config.Labels "marvin.owner"}}', cid)
        require(label == plan["identity"], "Обнаружен сторонний контейнер проекта")
    item = json.loads(run("docker", "volume", "inspect", PROJECT + "_data"))[0]
    require(item["Driver"] == "local" and item["Labels"]["marvin.owner"] == plan["identity"]
            and not item["Options"], "Неизвестный том n8n")
    return Path(item["Mountpoint"])


def once(name, effect):
    log = read("n8n-effects", {})
    if name in log:
        require(log[name] is not None, "Исход запроса " + name + " неизвестен. Сверьте его в n8n до повтора.")
        return log[name]
    log[name] = None
    save("n8n-effects", log)
    value = effect()
    log[name] = value
    save("n8n-effects", log)
    return value


def bind_form(flow, host, ids):
    for node in flow["nodes"]:
        params = node["parameters"]
        if params.get("authentication") == "basicAuth":
            name, kind = "form", "httpBasicAuth"
        elif params.get("authentication") == "genericCredentialType":
            name, kind = ("propose" if node["name"] == "Предложение" else "read"), "httpHeaderAuth"
            params["url"] = params["url"].replace("127.0.0.1:18767", host + ":18767")
        else:
            continue
        node["credentials"] = {kind: ids[name]}
    return flow


def register(client, host, values):
    def post(path, **body):
        response = client.post("/rest/" + path, json=body)
        require(200 <= response.status_code < 300, f"n8n {path.split('/')[0]} HTTP {response.status_code}")
        if response.cookies:
            # Relay only the session just received to this same fixed loopback endpoint.
            client.headers["Cookie"] = "; ".join(k + "=" + v for k, v in response.cookies.items())
        return response.json()["data"]

    if "owner" not in read("n8n-effects", {}):
        once("owner", lambda: post("owner/setup", email=values["email"], firstName="Marvin",
                                   lastName="Owner", password=values["password"])["id"])
    else:
        require(read("n8n-effects").get("owner"), "Сверьте первоначальную регистрацию владельца")
        post("login", emailOrLdapLoginId=values["email"], password=values["password"])
    keys = {}
    for scope in ("read", "list"):
        def scoped():
            result = post("api-keys", label="Marvin " + scope, expiresAt=None, scopes=["workflow:" + scope])
            require(result.get("scopes") == ["workflow:" + scope], "n8n не подтвердил узкий API-ключ")
            return result["rawApiKey"]
        keys["workflow-" + scope] = once("api-" + scope, scoped)
    require(len(set(keys.values())) == 2, "Нужны разные ключи чтения и списка")
    ids = {}
    for name in ("form", "read", "propose", "echo"):
        kind = "httpHeaderAuth"
        if name == "form":
            kind = "httpBasicAuth"
            data = dict(user="marvin", password=values["form"])
        elif name == "echo":
            data = dict(name="X-Marvin-Workflow-Key", value=values["webhook-echo_report"])
        else:
            data = dict(name="Authorization", value="Bearer " + values["manage-" + name])

        def credential():
            row = post("credentials", name="Marvin " + name, type=kind, data=data)
            return dict(id=row["id"], name=row["name"])
        ids[name] = once("credential-" + name, credential)
    echo = json.loads((ROOT / "workflows/echo_report.json").read_bytes())
    echo["nodes"][0]["credentials"] = {"httpHeaderAuth": ids["echo"]}
    form = bind_form(json.loads((ROOT / "marvin-tools.json").read_bytes()), host, ids)
    publications = {}
    for label, flow in (("echo", echo), ("form", form)):
        def create():
            row = post("workflows", **flow)
            return dict(id=row["id"], version=row["versionId"])
        saved = once("workflow-" + label, create)
        require(re.fullmatch("[a-zA-Z0-9_-]+", saved["id"]), "Неверный ID n8n")
        once("publish-" + label, lambda: post("workflows/" + saved["id"] + "/activate",
                                            versionId=saved["version"])["id"])
        publications[label] = saved["id"]
    return keys, publications["echo"], ids["echo"]["id"]


def setup(host, peer, values):
    with httpx.Client(base_url="http://127.0.0.1:5678", trust_env=False, timeout=30) as client:
        keys, workflow, header = register(client, host, values)
    uid = account("marvin", False).pw_uid
    settings = dict(operator_uid=uid, operator_socket=str(DATA / "operator.sock"),
                    management_host=host, management_peer=peer, management_port=18767,
                    allowed_ids=[workflow], header_ids=dict(echo_report=header), read_execution=True,
                    browser=dict(bind="127.0.0.1", origin=tls.APPROVAL, n8n_origin=tls.ORIGIN))
    salt = secrets.token_bytes(16)
    files = {**keys, "owner-verifier": salt + derive(values["owner"], salt),
             "settings.json": json.dumps(settings), "owner.crt": (CONFIG / "owner.crt").read_bytes(),
             "owner.key": (CONFIG / "owner.key").read_bytes()}
    for key in ("webhook-echo_report", "manage-read", "manage-propose"):
        files[key] = values[key]
    # Do not let root follow a service-controlled path. The recipient writes its own files.
    encoded = {name: base64.b64encode(value if isinstance(value, bytes) else value.encode()).decode()
               for name, value in files.items()}
    run("runuser", "-u", "marvin", "--", PYTHON, "-IB", "-c", """
import base64, json, os, sys
from pathlib import Path
os.umask(0o077)
folder = Path(sys.argv[1])
folder.mkdir()
for name, data in json.load(sys.stdin).items():
    with (folder / name).open("xb") as f:
        f.write(base64.b64decode(data))
""", SETTINGS, data=json.dumps(encoded).encode())
    save("workflow", workflow)


def provision():
    if read("provisioned"):
        return
    require(not read("provisioning"), "Проверьте историю P2 перед продолжением. Повторный provision закрыт.")
    import administration as admin
    resume = admin.running_tunnel()
    save("provisioning", True)
    ctl("stop", SERVER)
    try:
        as_server("-c", """
from pathlib import Path
import sys
from marvin.server.runtime import open_core
from marvin.server.n8n.runtime import configure
with open_core(Path(sys.argv[1]), create=False) as core:
    configure(core, Path(sys.argv[2]), True)
""", PROFILE, SETTINGS)
        from common import administration
        administration(workflows=True)
        save("provisioned", True)
    finally:
        ctl("start", SERVER)
        admin.resume_tunnel(resume)


def approval():
    source = json.loads((ROOT / "manifests/echo_report.json").read_bytes())
    body = {key: source[key] for key in ("title", "description", "effect", "input_schema", "output_schema")}
    body.update(action="create", expected_catalogue_revision=0, idempotency_key="marvin-install-echo",
                n8n_workflow_id=read("workflow"))

    def api(path, payload=None):
        token = "manage-read" if payload is None else "manage-propose"
        script = """const fs=require('node:fs');
const {url,token,body}=JSON.parse(fs.readFileSync(0,'utf8'));
fetch(url,{method:body?'POST':'GET',headers:{Authorization:'Bearer '+token,'Content-Type':'application/json'},
 body:body?JSON.stringify(body):undefined,redirect:'error'}).then(async r=>{
 if(!r.ok)process.exit(2); console.log(JSON.stringify(await r.json()))})"""
        data = dict(url=f"http://{read('compose')['host']}:18767/v1/n8n-management/{path}",
                    token=read("tokens")[token], body=payload)
        return json.loads(run(*COMPOSE, "exec", "-T", "n8n", "node", "-e", script, data=json.dumps(data).encode()))
    op = once("proposal", lambda: api("proposals", body))
    oid = op["operation_id"]
    require(re.fullmatch("[a-f0-9]{32}", oid), "Неверная заявка")
    print("Сверьте план и подтвердите чтение echo_report в браузере", tls.APPROVAL + "/v1/owner/registration-approvals/" + oid)
    for _ in range(90):
        state = api("proposals/" + oid)["state"]
        if state == "succeeded":
            save("registered", True)
            return
        require(state in ("awaiting_approval", "approved", "running"), "Заявка закрыта, проверка регистрации нужна заново")
        time.sleep(2)
    raise ValueError("Ожидается подтверждение по приватному HTTPS")


def install(config, interactive):
    host, peer = prepare()
    tls.certificates()
    tls.configure_proxy()
    if not read("workflow"):
        def ask(key):
            path = config.get("files", {}).get(key)
            if path:
                return secret(path)
            require(interactive, "Нужен закрытый файл " + key)
            return config["answers"][key]

        values = read("tokens")
        if not values:
            values = {name: secrets.token_hex(32) for name in ("manage-read", "manage-propose", "webhook-echo_report")}
            save("tokens", values)
        values.update({key: ask(key) for key in ("email", "password", "form", "owner")})
        require(len({values[key] for key in ("form", "password", "owner")}) == 3 and
                all(len(values[key]) >= 12 for key in ("form", "password", "owner")), "Нужны три разных пароля от 12 символов")
        setup(host, peer, values)
    provision()
    tls.check(tls.FORMS, 19443, "/rest/settings", {403})
    tls.check(tls.FORMS, 19443, "/form/marvin-tools", {401})
    tls.check(tls.OWNER, 18443, "/", {404, 403})
    if not read("trusted"):
        require(interactive, "Нужно подтверждение доверия на клиенте")
        print("Проверьте сертификат на клиенте. SHA-256", read("pki"))
        print((CONFIG / "marvin-ca.crt").read_text())
        print("Откройте Marvin-Forms.cmd через административный SSH и проверьте", tls.ORIGIN + "/form/marvin-tools")
        require(approved("Оба частных имени доверены, форма открылась?"), "Не подтверждено доверие TLS")
        save("trusted", True)
    if not read("registered"):
        require(interactive, "Требуется решение владельца для echo_report")
        approval()


def verify_volume(path):
    import pysqlite3 as sqlite
    from contextlib import closing
    target = path / "database.sqlite"
    require(target.is_file() and not target.is_symlink(), "Нет SQLite в копии тома")
    with closing(sqlite.connect(target.as_uri() + "?mode=ro", uri=True)) as db:
        require(db.execute("pragma quick_check").fetchall() == [("ok",)], "Повреждена SQLite n8n")


def snapshot():
    import tempfile
    import shutil
    from common import digest
    plan = read("compose")
    folder = Path(tempfile.mkdtemp(prefix="n8n-backup-", dir=STATE))
    source = volume(plan)
    run(*COMPOSE, "stop", timeout=150)
    try:
        verify_volume(source)
        require(not KEY.is_symlink() and KEY.is_file(), "Проверьте ключ n8n")
        atomic(folder / "key", KEY.read_bytes())
        archive = folder / "data.tar"
        run("tar", "--one-file-system", "-C", source, "-cf", archive, ".", timeout=1200)
        with tempfile.TemporaryDirectory(dir=folder) as test:
            run("tar", "-C", test, "-xf", archive, timeout=1200)
            verify_volume(Path(test))
        data = dict(folder=str(folder), image=plan["image"], archive=digest(archive), key=digest(folder / "key"))
        atomic(folder / "snapshot.json", json.dumps(data))
        save("n8n-snapshot", data)
        return data
    finally:
        run(*COMPOSE, "start")


def restore(data):
    import shutil
    import tempfile
    from common import digest, private_path
    folder = private_path(data["folder"])
    plan = read("compose")
    require(folder.parent == STATE and folder.name.startswith("n8n-backup-")
            and data["image"] == plan["image"] and digest(folder / "key") == data["key"]
            and digest(folder / "data.tar") == data["archive"], "Проверьте версию и хеши копии n8n")
    target = volume(plan)
    run(*COMPOSE, "stop", timeout=150)
    # Keep the more recent volume beside the replacement for inspection.
    candidate = Path(tempfile.mkdtemp(dir=target.parent, prefix="restore-"))
    run("tar", "-C", candidate, "-xf", folder / "data.tar", timeout=1200)
    verify_volume(candidate)
    old = target.parent / ("previous-" + secrets.token_hex(8))
    target.rename(old)
    try:
        candidate.rename(target)
    except OSError:
        old.rename(target)
        raise
    atomic(KEY, (folder / "key").read_bytes(), 0o400)
    os.chown(KEY, 1000, -1)
    run(*COMPOSE, "up", "-d", "--force-recreate", "--wait", "--pull", "never", timeout=240)


def remove(purge):
    from common import digest
    volume(read("compose"))
    snapshot()
    path = tls.UNITS / tls.UNIT
    if path.exists():
        require(read("files")[str(path)] == digest(path), "Изменён HTTPS unit")
        ctl("disable", "--now", tls.UNIT)
        path.unlink()
    run(*COMPOSE, "down", *(["--volumes"] if purge else []), timeout=160)
    if read("management-filter"):
        path = UNITS / "marvin-workflow-filter.service"
        verify_managed(path, 0o644)
        ctl("disable", "--now", path.name)
        path.unlink()
        run("nft", "destroy", "table", "inet", "marvin_workflow")
    if purge:
        for name in ("tokens", "n8n-effects"):
            (STATE / name).unlink(missing_ok=True)
