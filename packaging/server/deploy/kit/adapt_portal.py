"""Narrow, fail-on-drift edits for an existing two-page home portal."""


def once(text, old, new):
    if text.count(old) != 1:
        raise ValueError("Неизвестная версия портала")
    return text.replace(old, new)


def overview(text):
    """Adapt the optional home service. Keep the four-second cache free of game data."""
    game = '''        try:
            data["wow"]=json.loads(Path("/app/wow-stats.json").read_text())
        except (OSError,ValueError):
            data["wow"]=None
'''
    text = once(text, game, "")
    text = once(text, "def collect():", '''def full_status():
    data = collect().copy()
    try:
        data["wow"] = json.loads(Path("/app/wow-stats.json").read_text())
    except (OSError, ValueError):
        data["wow"] = None
    return data

def collect():''')
    text = once(text, '''        elif self.path=="/api/status":
            try: body=json.dumps(collect(),ensure_ascii=False).encode();''', '''        elif self.path in ("/api/status", "/api/overview"):
            if self.path == "/api/overview" and self.client_address[0] != HOST:
                self.send_error(403); return
            get_data = collect if self.path == "/api/overview" else full_status
            try: body=json.dumps(get_data(),ensure_ascii=False).encode();''')
    return once(text, '        self.send_header("Content-Type",content)', '''        if self.path == "/":
            self.send_header("X-Marvin-Overview", "1")
        self.send_header("Content-Type",content)''')


def monitor(text):
    return once(
        text,
        "def healthy():",
        """def healthy():
    # A healthy primary is probed on its own interface even when the owner
    # has deliberately selected the other route.
    try:
        import json
        pair=json.loads(Path('/run/marvin-failover.json').read_text())
        if pair.get('active')=='amnezia' and pair.get('adguard') is True and 0<=time.time()-pair['ts']<40:
            return True
    except (OSError,ValueError,TypeError,KeyError):
        pass""",
    )


def backend(text):
    text = once(
        text,
        "import os, json, socketserver",
        """import sys
sys.path.insert(0, '/opt/marvin-vpn-control')
from vpn_portal import MANUAL, request_mode
import os, json, socketserver""",
    )
    text = once(text, "return dict(service=", "return dict(manual=MANUAL.exists(), service=")
    text = once(
        text,
        "        if action=='on':",
        """        if action in ('reserve','auto'):
            if action=='reserve' and (not active('marvin-failover.service') or not active(UNIT)): raise RuntimeError()
            request_mode(action)
        elif action=='on':""",
    )
    text = once(
        text,
        "        elif action=='keep_off':",
        """            MANUAL.unlink(missing_ok=True)
        elif action=='keep_off':""",
    )
    return once(text, "('status','on','off','keep_off')", "('status','on','off','keep_off','reserve','auto')")


def controls(text):
    text = once(
        text,
        "STYLE='''",
        """import sys
sys.path.insert(0, '/opt/marvin-vpn-control')
import vpn_portal
STYLE='''""",
    )
    text = once(text, "'+STYLE+'", "'+STYLE+vpn_portal.STYLE+'")
    start = text.index("        def button(action,label")
    end = text.index("    def do_GET(self):", start)
    text = (
        text[:start]
        + """        self.reply(vpn_portal.panel(d,csrf,message))
"""
        + text[end:]
    )
    text = once(text, "('on','off','keep_off')", "('on','off','keep_off','reserve','auto')")
    text = once(
        text,
        "        try:d=backend(fields['action']);message='Команда выполнена.' if not d.get('error') else 'Команда не выполнена.'",
        """        try:
            d=backend(fields['action'])
            if not d.get('error'):
                self.send_response(303);self.send_header('Location','/');self.send_header('Cache-Control','no-store');self.send_header('Content-Length','0');self.end_headers();return
            message='Переключение не подтверждено. Проверьте состояние каналов.'""",
    )
    return text


def collector(text, source):
    # The unauthenticated home page receives only labels and a health flag.
    public = source[source.index("def snapshot(") : source.index("def request_mode(")]
    public = once(public, "path=STATE", 'path=Path("/app/vpn-status.json")')
    text = once(text, "def collect():", public + "\ndef collect():")
    text = once(text, '"vpn":Path("/sys/class/net/tun0").exists()', '"vpn":False')
    return once(
        text,
        "        CACHE=(now,data)",
        """        title, a, b, mode, ok = describe(snapshot())
        data['services']['vpn'] = ok
        data['vpn'] = dict(title=title, adguard=a, amnezia=b, mode=mode, ok=ok)
        CACHE=(now,data)""",
    )


def home(text):
    text = once(
        text,
        '<div class="muted">AdGuard · Berlin</div><div class="muted">AmneziaWG · не настроена</div>',
        '<div class="muted" id="vpn-primary">AdGuard · …</div><div class="muted" id="vpn-backup">AmneziaWG · …</div><div class="muted" id="vpn-mode">Проверка…</div>',
    )
    text = once(text, "VPN · интерфейс tun0", "Активный VPN")
    text = once(
        text,
        "n8n и SSH проверяются по доступности порта; VPN — по наличию интерфейса. Авторизация и внешний адрес VPN здесь не проверяются.",
        "Для VPN проверяются DNS и HTTPS через каждый канал. Для n8n и SSH проверяется доступность порта.",
    )
    text = once(
        text,
        'set("app-vpn",d.services.vpn?"Подключён":"Отключён");el("app-vpn").className="status "+(d.services.vpn?"ok":"");',
        "renderVpn(d.vpn);",
    )
    text = once(text, 'status("svc-vpn",d.services.vpn,"Есть интерфейс","Нет интерфейса");', "")
    text = once(
        text,
        'catch(e){el("updated").className="error";',
        'catch(e){renderVpn(null);el("updated").className="error";',
    )
    return once(
        text,
        'async function refresh(){try{let r=await fetch("/api/status"',
        """function renderVpn(v){
 for(const id of ["app-vpn","svc-vpn"]){
  set(id,v?.title??"Нет данных");
  el(id).className="status "+(v?.ok?"ok":v?.title==="Нет связи"?"bad":"");
 }
 set("vpn-primary","AdGuard · "+(v?.adguard??"—"));
 set("vpn-backup","AmneziaWG · "+(v?.amnezia??"—"));
 set("vpn-mode",v?.mode??"Нет свежей проверки");
}
async function refresh(){try{let r=await fetch("/api/status" """.rstrip(),
    )
