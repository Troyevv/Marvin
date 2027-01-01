"""Desktop lifecycle. No executable, URL or secret is supplied by the MCP client."""
from pathlib import Path
import json
import re
import secrets
import subprocess
import threading
import sys
import time
from uuid import uuid4

import psutil

from marvin.pr_testing.isolation import is_test_profile
from .. import discovery
from ..protocol.stream import current
from ..protocol.x4 import STREAMS, EFFECTS
from .directory import Directory, KINDS
from . import inspection
from .install import Deployment, BUNDLE, BUILD, build_id, write_json

URL = "http://127.0.0.1:48766"
TOOLS = ["marvin_gaming_query_state", "marvin_gaming_query_history"]


def choices(manual):
    result = []
    if "x4" in manual:
        result.append(str(manual["x4"]))
    from .install import regular
    for library in discovery.libraries():
        try:
            # One malformed unrelated Steam manifest must not hide X4.
            root = Path(library).resolve(strict=True)
            apps = (root / "steamapps").resolve(strict=True)
            manifest = apps / "appmanifest_392160.acf"
            regular(manifest)
            if apps.parent != root or manifest.stat().st_size > 1024**2:
                continue
            fields = dict(re.findall(r'"(appid|installdir|StateFlags)"\s+"([^"]+)"',
                                     manifest.read_text("utf-8-sig")))
            folder = fields["installdir"]
            if (fields["appid"] == "392160" and int(fields["StateFlags"]) & 4
                    and Path(folder).name == folder and folder not in (".", "..")):
                base = apps / "common"
                game = (base / folder).resolve(strict=True)
                if game.parent == base:
                    result.append(str(game))
        except (OSError, ValueError, KeyError):
            continue
    return list(dict.fromkeys(v for v in result if (Path(v)/"X4.exe").is_file()))


def focus(fields):
    result = {}
    for name in ("ships", "stations", "ware", "module"):
        text = (fields or {}).get(name, "")
        if not text:
            continue
        if not isinstance(text, str) or not re.fullmatch(
                r"[1-9][0-9]{0,19}(,[1-9][0-9]{0,19})?" if name in ("ships", "stations")
                else r"[a-zA-Z0-9_-]{1,64}" if name == "ware" else r"[1-9][0-9]{0,19}", text):
            raise ValueError("invalid_argument")
        if name in ("ships", "stations"):
            group = text.split(",")
            if len(set(group)) != len(group) or max(map(int, group)) >= 2**64:
                raise ValueError("invalid_argument")
            result[name] = group
        else:
            result[name] = text
    return result


class Manager:
    def __init__(self, service):
        self.service = service
        self.testing = is_test_profile(service.repo.directory)
        self.deploy = Deployment(service.repo.directory, testing=self.testing)
        if self.testing:
            # The launcher clones the database and sidecars, not the game files.
            # Before the supervisor starts, expose only this test install's bindings.
            # Leave copied Stable rows untouched, including their grants and history.
            source = self.deploy.read().get("test_source")
            for item in self.bindings():
                if item.source != source:
                    service.connections.items.pop(item.id)
        self.child = self.secret = self.pid = None
        self.checked = self.retry = 0
        self.status = ""
        self.scopes = {}
        self.probes = {}
        self.directory = Directory()
        self.paths = []
        self.root = None
        from .dispatch import Dispatch
        self.dispatch = Dispatch(self)

    def check_world(self, item, anchor=None):
        reg = self.service.connections
        point = reg.x4_points.get(item.id)
        if not point or not all(point.world()) or reg.freshness(item, point)[1]:
            raise ValueError("source_unavailable")
        if anchor and (point.world() != anchor.world() or point.stream_epoch != anchor.stream_epoch):
            raise ValueError("x4_world")
        return point

    def query(self, item, query, generation, anchor):
        return inspection.query(self, item, query, generation, anchor)

    def bindings(self):
        return [i for i in tuple(self.service.connections.items.values()) if i.adapter == "x4_live"]

    def key(self, item):
        if (not self.secret or not self.child or self.child.poll() is not None
                or item.target.location != URL or item.target.producer != "marvin_x4" or item.game != "x4"
                or item.target.stream not in STREAMS):
            raise ValueError("source_unavailable")
        return self.secret

    def close(self):
        child, self.child = self.child, None
        self.secret = self.pid = None
        self.scopes.clear()
        self.directory = Directory()
        for item in self.bindings():
            self.service.connections.offered.pop(item.id, None)
            self.service.connections.health[item.id] = "paused"
        if child:
            try:
                child.stdin.close()
                child.wait(timeout=1)
            except (OSError, subprocess.TimeoutExpired):
                child.terminate()
                child.wait(timeout=2)

    def sync(self):
        items = self.bindings()
        try:
            self.service.authorize()
            enabled = any(i.permit.collect for i in items)
        except ValueError:
            enabled = False
        if not enabled:
            if self.child:
                self.close()
            return
        if time.monotonic() < self.checked:
            return
        self.checked = time.monotonic() + 2
        try:
            state = self.deploy.read()
            if not state or not state["enabled"] or self.deploy.tx.exists():
                if self.child:
                    self.close()
                return
            with self.deploy.target(state["root"], state["identity"]) as (root, _):
                self.deploy.verify(root, state)
                if build_id(root) != BUILD:
                    self.close()
                    self.status = "Несовместимая или неизвестная сборка Steam. Доступны сохранения."
                    return
                self.root = root
                current_pid, _ = self.match(root)
                if self.pid != current_pid and self.child:
                    self.close()
                    self.retry = 0
                self.pid = current_pid
                if not current_pid:
                    self.status = ""
                    return
                if self.child and self.child.poll() is None:
                    return
                if time.monotonic() < self.retry:
                    return
                self.retry = time.monotonic() + 10
                pair = (root/"extensions/marvin_x4/ui/pair.lua").read_text("utf8").split('"')[1]
                self.secret = secrets.token_bytes(32)
                kinds = [kind for kind, stream in KINDS.items() if any(
                    i.target.stream == stream and i.permit.collect and i.permit.local for i in items)]
                config = dict(root=str(root), pair=pair, secret=self.secret.hex(), diagnostics=True, directory=kinds,
                              journal=str(self.deploy.profile/("x4-test-receipts.json" if self.testing else "x4-receipts.json")),
                              focus=state["focus"],
                              allowed=self.allowed() if state["version"] == json.loads(
                                  (BUNDLE/"manifest.json").read_text("utf8"))["version"] else [])
                self.child = subprocess.Popen([sys.executable, "-I", "-m", "marvin.gaming.x4_live.producer"],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), cwd=sys.prefix)
                self.directory = Directory()
                threading.Thread(target=self.directory.listen, args=(self.child.stdout,), daemon=True).start()
                self.child.stdin.write(json.dumps(config).encode()+b"\n")
                self.child.stdin.flush()
                self.status = ""
        except (ValueError, KeyError, OSError, IndexError):
            self.close()
            self.status = "Проверьте папку игры, целостность мода и доступ к ней."

    def allowed(self):
        # Native qualification is deliberately limited to the isolated test profile.
        return sorted(set(EFFECTS) - {"x4_queue_trade"}) if self.testing else []

    @staticmethod
    def match(root):
        found = []
        other = ""
        for proc in psutil.process_iter(["name"]):
            if (proc.info["name"] or "").casefold() == "x4.exe":
                try:
                    path = Path(proc.exe())
                    if path.parent.samefile(root) and (root/"X4.exe").samefile(path):
                        found.append(proc.pid)
                    else:
                        other = str(path)
                except psutil.NoSuchProcess:
                    continue
                except (psutil.Error, OSError):
                    other = "?"
        if len(found) == 1:
            return found[0], ""
        return None, "?" if found else other

    def panel(self, cmd=None):
        state = self.deploy.read()
        # The panel is also used with collection disabled. A saved path is a
        # binding, not evidence that the game still sees a working installation.
        problem = other = ""
        missing = False
        repair = self.deploy.tx.exists()
        if repair:
            problem = "Замена прервана. Закройте X4 и восстановите комплект."
        elif state:
            try:
                self.deploy.check(state)
                _, other = self.match(Path(state["root"]))
                if other == "?":
                    problem = "Не удалось однозначно определить запущенную X4. Закройте игру и запустите выбранную копию."
                elif other:
                    problem = "Закройте игру и запустите X4.exe из папки мода. Ярлык Steam может открывать другую копию."
            except FileNotFoundError:
                problem = "Не найден файл игры, мода или DLL. Проверьте папку и восстановите недостающие файлы."
            except (OSError, ValueError, KeyError, TypeError) as exc:
                missing = str(exc) == "x4_missing"
                problem = ("Мод и DLL отсутствуют. Закройте X4 и установите мод заново." if missing else
                           "Не удалось проверить папку, версию или контрольные суммы. Проверьте доступ и файлы мода.")
        if problem and self.child:
            self.close()
        verified = bool(state and not problem)
        status = self.status
        if not state:
            status = "Расширение не установлено"
        elif not state["enabled"] or not self.bindings():
            status = "Мост отключён"
        elif not status:
            if not self.pid:
                status = "Ожидание запуска X4"
            elif not self.child or self.child.poll() is not None:
                status = "Мост недоступен. Проверьте порты 48765 и 48766."
            else:
                status = "Подключение. Если связи нет, проверьте Protected UI Mode."
                for item in self.bindings():
                    reg = self.service.connections
                    if item.permit.local and item.permit.collect:
                        point = current(reg, item)
                        if point:
                            status = ("Последние данные · X4 не отвечает на игровые запросы"
                                      if reg.freshness(item, point)[1] else "Телеметрия подключена")
                            if item.target.stream == "control":
                                if not reg.freshness(item, point)[1]:
                                    available = reg.offered.get(item.id, ([], None))[0]
                                    if any(item.permit.allows(k) for k in available) and item.permit.external:
                                        status += " · доступны планы"
                                    elif not point.complete:
                                        status += " · неполные данные, приказы закрыты"
                                break
        from .overview import overview
        info = overview(self, state, cmd) if cmd else {}
        if cmd:
            info["deliveries"] = self.dispatch.view(cmd.condition or {})
        if problem:
            status = "Запущена другая копия X4" if other and other != "?" else "Установка не подтверждена"
            info.update(live=False, headline=status, hint=problem, observed=None)
        return dict(**info, status=status, testing=self.testing, paths=self.paths, root=state.get("root", ""),
                    verified=verified, missing=missing, otherGame=other if other != "?" else "",
                    version=state.get("version", "") if verified else "",
                    enabled=bool(state.get("enabled") and self.bindings()),
                    rollback=bool(state.get("previous")), repair=repair,
                    focus=state.get("focus", {}), supported=self.allowed())

    def command(self, cmd):
        generation = self.service.authorize()
        verb = cmd.action.removeprefix("x4_")
        state = self.deploy.read()
        authorize = lambda: self.service.authorize(generation=generation)
        if cmd.game_id != "x4":
            raise ValueError("invalid_argument")
        if verb == "delivery":
            return self.dispatch.command(cmd)
        if verb == "access":
            if cmd.right not in ("collect", "local", "external") or type(cmd.enabled) is not bool:
                raise ValueError("invalid_argument")
            self.service.connections.configure(cmd)
            if cmd.right != "external":
                self.close()
                self.checked = self.retry = 0
                self.sync()
            return {}
        if verb in ("install", "remove", "rollback", "repair"):
            repair = self.deploy.tx.exists()
            if (verb == "repair") != repair:
                raise ValueError("stale_target")
            if not repair and (not cmd.folder or cmd.folder not in (
                    [state["root"]] if state else choices(self.service.manual))):
                raise ValueError("stale_target")
            if verb == "install" and cmd.condition and cmd.condition.get("recover") is True:
                if self.testing or state or self.bindings():
                    raise ValueError("x4_conflict")
                verb = "recover"
            self.close()
            self.deploy.change(cmd.folder, verb, authorize)
            state = self.deploy.read()
        elif state and verb in ("enable", "disable", "focus"):
            if verb == "focus" and cmd.condition and (not cmd.snapshot_id or
                    cmd.snapshot_id != self.directory.meta.get("session") or
                    time.monotonic() - self.directory.updated > 5 or self.directory.meta.get("failure")):
                raise ValueError("x4_session")
            if verb == "focus":
                state["focus"] = focus(cmd.condition)
            else:
                state["enabled"] = verb == "enable"
            authorize()
            self.close()
            write_json(self.deploy.path, state)
        else:
            raise ValueError("invalid_argument")
        reg = self.service.connections
        if state and state["enabled"] and not self.bindings():
            binding = reg.configure(cmd.model_copy(update=dict(action="connect", game_id="x4", adapter="x4_live",
                folder=URL, producer="marvin_x4", streams=list(STREAMS))))
            if self.testing:
                state["test_source"] = binding["source_id"]
                write_json(self.deploy.path, state)
        if not state and self.bindings():
            reg.configure(cmd.model_copy(update=dict(action="disconnect", source_id=self.bindings()[0].source)))
        self.checked = self.retry = 0
        self.sync()
        return {}

    def assistant(self, pid):
        reg = self.service.connections
        if not self.pid or self.pid != pid or not self.child or self.child.poll() is not None:
            return None
        generation = self.service.authorize()
        items = [i for i in self.bindings() if i.permit.external and i.permit.local and i.permit.collect]
        points = {i.target.stream:current(reg, i) for i in items}
        items = [i for i in items if points[i.target.stream] and not reg.freshness(i, points[i.target.stream])[1]]
        if not items:
            return None
        first = items[0]
        point = points[first.target.stream]
        world = point.world()
        if not all(world) or any(points[i.target.stream].world() != world or i.source != first.source for i in items):
            return None
        token = uuid4().hex
        streams = {i.target.stream: i for i in items}
        child = self.child

        def guard():
            self.service.authorize(generation=generation)
            if child is not self.child or child.poll() is not None or self.pid != pid:
                raise ValueError("permission_denied")
            for item in items:
                reg.authorize(item, "external", generation)
                latest = reg.x4_points.get(item.id)
                if (not latest or latest.world() != world or latest.stream_epoch != point.stream_epoch
                        or reg.freshness(item, latest)[1]):
                    raise ValueError("permission_denied")

        guard()
        tools = TOOLS.copy()
        if set(streams) == set(STREAMS):
            tools.append("marvin_gaming_x4_deliveries")
            try:
                self.dispatch.authorized(streams["control"])
            except ValueError:
                pass
            else:
                tools.extend(("marvin_gaming_x4_create_delivery","marvin_gaming_x4_manage_delivery"))
        info = dict(game_id="x4", available=True, source_type="live", source_id=first.source, scope=token,
                    streams=list(streams), source_time=point.observed, observed_at=point.observed,
                    campaign=point.campaign, branch=point.branch, session=point.session,
                    freshness="live", completeness="partial", views=["state.v1", "history.v1"], tools=tools)
        return (generation, first.source, world, tuple(streams)), info, guard
