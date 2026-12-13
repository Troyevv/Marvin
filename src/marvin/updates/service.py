import asyncio
import logging
import os
import random
import threading
import time
from datetime import datetime
from json import JSONDecodeError
from binascii import Error as EncodingError
from pydantic import ValidationError

import httpx
from cryptography.exceptions import InvalidSignature

from marvin.core.config import atomic_write, prepare_profile
from marvin.version import application_version
from marvin import release_notes as notes
from .result import diagnostic, error_code, present
from .history import History, history_page, page_rows
from . import admin, transaction as tx
from .feed import MANIFEST, UpdateError, client, discover, download, signed_release, version_key, digest


class Updates:
    def __init__(self, management, port):
        self.host = management
        self.port = port
        self.enabled = tx.installed() and management.profile == tx.PROFILE and not os.environ.get("MARVIN_DEV_RUN")
        self.stories = {"installed": [], "offer": []}
        self.selection = ("installed", "", "", 0, 0)
        self.offer = None
        self.prepared = None
        self.preferences = {}
        self.metadata = {}
        self.task = None
        self.timer = None
        self.last_check = None
        self.deadline_changed = asyncio.Event()
        self.retry = None
        self.news_rows = []
        self.operation = None
        self.cancel = threading.Event()
        self.view = dict(enabled=self.enabled, current=application_version(), phase="idle", channel="Stable",
                         admin=False, elevated=admin.elevated(), autostart=False, message="", received=0, total=0, changes=[], target="", consent="", checked="", notified="")
        if self.enabled:
            prepare_profile(tx.WORK)
            self.view["autostart"] = tx.autostart()
            self.path = tx.WORK / "preferences.json"
            self.preferences = {}
            try:
                if self.path.exists():
                    saved = tx.read(self.path)
                    if saved.get("channel", "Stable") not in {"Stable", "Preview"} or not isinstance(saved.get("offers", {}), dict):
                        raise UpdateError("Неподдерживаемые настройки")
                    self.preferences = saved
                    self.view["admin"] = saved.get("admin") is True
            except (ValueError, AttributeError):
                self.path.replace(self.path.with_suffix(".previous"))
                self.view["message"] = "Настройки канала восстановлены. Используется Stable."
            self.view.update(channel=self.preferences.get("channel", "Stable"), notified=self.preferences.get("notified", ""))
            if (tx.WORK / "result.json").exists():
                try:
                    self.view["message"] = tx.read(tx.WORK / "result.json")["message"]
                except (ValueError, KeyError):
                    self.view["message"] = "Не удалось прочитать результат предыдущего обновления"

    def snapshot(self, core, ui, modules, tunnel):
        view = self.view.copy()
        if self.operation:
            requests = self.host.requests
            tunnel = dict(tunnel, disabled=self.host.tunnel.user_disconnected)
            subscriptions = []
            if requests and any(m["name"] == "dot" and m["state"] == "running" for m in modules):
                for owner in (requests, requests.briefings, requests.proactive):
                    try:
                        subscriptions.append(owner.describe())
                    except (ValueError, OSError):
                        subscriptions.append({})
            view["result"] = present(self.operation, view["current"], core, ui, self.host.profile == tx.PROFILE,
                                     self.host.jobs.stores, modules, tunnel, subscriptions)
        return view

    def start(self):
        if self.enabled:
            if self.preferences.get("prepared"):
                self.launch(self.restore_prepared())
            self.timer = asyncio.create_task(self.schedule())

    async def schedule(self):
        await self.restore_news()
        await self.restore_history()
        await asyncio.sleep(random.uniform(5, 25))
        while True:
            if self.last_check is not None:
                interval = 1800 if self.view["channel"] == "Preview" else 43200
                remaining = self.last_check + (self.retry or interval) - time.monotonic()
                if remaining > 0:
                    self.deadline_changed.clear()
                    try:
                        await asyncio.wait_for(self.deadline_changed.wait(), remaining)
                    except TimeoutError:
                        pass
                    continue
            if not self.task or self.task.done():
                self.launch(self.check())
            await asyncio.shield(self.task)

    def launch(self, coroutine):
        self.task = asyncio.create_task(self.guard(coroutine))

    async def guard(self, operation):
        self.view.pop("diagnostic", None)
        try:
            await operation
        except Exception as exc:
            logging.getLogger(__name__).exception("Update failed (%s)", type(exc).__name__)
            if isinstance(exc, InvalidSignature):
                message = "Подпись обновления не прошла проверку."
            elif isinstance(exc, (ValidationError, JSONDecodeError, EncodingError)):
                message = "Не удалось прочитать метаданные подписанного выпуска."
            elif isinstance(exc, httpx.HTTPStatusError):
                message = f"GitHub вернул HTTP {exc.response.status_code}."
                delay = exc.response.headers.get("Retry-After", "")
                self.retry = max(900, min(int(delay), 86400)) if delay.isdigit() else 3600
            elif isinstance(exc, httpx.HTTPError):
                message = "Не удалось связаться с GitHub. Проверьте соединение."
                self.retry = 1800
            elif isinstance(exc, (UpdateError, InterruptedError)):
                message = str(exc)[:300]
            else:
                message = "Не удалось подготовить обновление. Подробности в локальном журнале Marvin."
            code = error_code(exc)
            if isinstance(exc, InvalidSignature):
                code = "InvalidSignature"
            elif isinstance(exc, httpx.HTTPStatusError):
                code = f"HTTP {exc.response.status_code}"
            phase = self.view["phase"]
            report = diagnostic(dict(previous=self.view["current"], target=self.view["target"],
                                     channel=self.view["channel"], phase=phase, time=time.time(),
                                     outcome="unknown" if phase == "install" else "error", code=code),
                                "Сохраните отчёт и проверьте причину ошибки перед повтором.")
            self.view.update(phase="ready" if self.prepared else "error", message=message, diagnostic=report)
        finally:
            self.deadline_changed.set()

    def story_page(self, scope, version, module, page, offset):
        self.selection = scope, version, module, page, offset
        self.view["historyPage"] = history_page(self.stories[scope], *self.selection)

    def set_story(self, scope, rows):
        if rows != self.stories[scope]:
            self.stories[scope] = rows
            highlights = [row for row in rows if row.get("urgent")]
            self.view[scope + "Story"] = dict(rows=(highlights or rows)[:2])
            if self.selection[0] == scope:
                self.story_page(*self.selection)

    def load_story(self, scope, version, http=None, manifest=None):
        current = self.view["current"]
        history = History(tx.WORK / "history", (tx.CURRENT / "update-key.txt").read_bytes())
        revision = (tx.CURRENT / "REVISION.txt").read_text(encoding="ascii").strip() if scope == "installed" else None
        try:
            doc = history.read(version, http, manifest=manifest, revision=revision)
        except (FileNotFoundError, httpx.HTTPStatusError) as error:
            if manifest or isinstance(error, httpx.HTTPStatusError) and error.response.status_code != 404:
                raise
            return history.legacy(version, revision, http)
        channel = self.view["channel"] if scope == "offer" else ("Preview" if "-preview." in version else "Stable")
        groups = history.interval(doc, current if scope == "offer" else None, channel, http)
        return page_rows(groups, doc.get("dates"))

    def read_operation(self):
        # The previous release owns the worker. Older workers only wrote a
        # message, so bind their result to the probe receipt and installed hash.
        path = tx.WORK / "result.json"
        if not self.enabled or tx.JOURNAL.exists() or not path.exists():
            return None
        try:
            from uuid import UUID
            result = tx.read(path)
            installed = tx.read(tx.WORK / "installed.json")
            op = result.get("operation")
            if op is None and result.get("message") == "Обновление установлено":
                last = UUID(tx.read(tx.WORK / "last.json")["id"]).hex
                receipt = tx.read(tx.WORK / last / "news.json")
                if receipt["sha256"] != installed["sha256"]:
                    return None
                op = dict(id=last, previous=receipt["previous"], target=installed["version"],
                          channel=receipt["channel"], phase="commit", time=path.stat().st_mtime, outcome="installed")
            if not op or UUID(op["id"]).hex != op["id"] or any(
                not isinstance(op.get(field, []), list) or not all(isinstance(item, str) for item in op.get(field, []))
                for field in ("stores", "running")
            ):
                return None
            if (installed["version"] != self.view["current"] or op["outcome"] not in ("installed", "restored", "deferred")
                    or op["outcome"] == "installed" and (result.get("failed") != "" or op["phase"] != "commit"
                                                         or tx.read(tx.WORK / "last.json")["id"] != op["id"])):
                op["outcome"] = "unknown"
            return op
        except (OSError, KeyError, TypeError, AttributeError, ValueError):
            return None

    def read_news(self):
        if not self.enabled or tx.JOURNAL.exists():
            return None
        try:
            last = tx.read(tx.WORK / "last.json")["id"]
            from uuid import UUID
            if UUID(last).hex != last:
                return None
            receipt = tx.read(tx.WORK / last / "news.json")
            installed = tx.read(tx.WORK / "installed.json")
            if (tx.read(tx.WORK / "result.json").get("failed") != ""
                    or installed["sha256"] != receipt["sha256"]
                    or installed["version"] != self.view["current"]):
                return None
            version = installed["version"]
            store = History(tx.WORK / "history", (tx.CURRENT / "update-key.txt").read_bytes())
            revision = (tx.CURRENT / "REVISION.txt").read_text(encoding="ascii").strip()
            try:
                doc = store.read(version, revision=revision)
            except FileNotFoundError:
                rows = store.legacy(version, revision)
                date = ""
            else:
                channel = receipt.get("channel") or self.view["channel"]
                rows = page_rows(store.interval(doc, receipt["previous"], channel), doc.get("dates"))
                date = doc.get("dates", {}).get(version, "")
            return dict(id=last, version=version, previous=receipt["previous"], date=date,
                        pending=self.preferences.get("newsSeen") != last), rows
        except (OSError, KeyError, ValueError, InvalidSignature):
            return None

    async def restore_news(self):
        op = await asyncio.to_thread(self.read_operation)
        result = await asyncio.to_thread(self.read_news) if not op or op["outcome"] == "installed" else None
        self.operation = op
        if result:
            descriptor, self.news_rows = result
            self.view["whatsNew"] = descriptor
            self.news_page(0)
        elif op:
            self.view["whatsNew"] = dict(id=op["id"], pending=self.preferences.get("newsSeen") != op["id"],
                                         version=self.view["current"], previous=op.get("previous"), rows=[], pages=1)

    def news_page(self, index):
        total = max(1, (len(self.news_rows) + 11) // 12)
        index = max(0, min(index, total - 1))
        self.view["whatsNew"] = dict(self.view["whatsNew"], page=index, pages=total,
                                     rows=self.news_rows[index*12:index*12+12])

    async def restore_history(self):
        for scope, version in (("installed", self.view["current"]), ("offer", self.preferences.get("historyTarget"))):
            if not isinstance(version, str) or not notes.VER.fullmatch(version) or scope == "offer" and (version == self.view["current"] or
                    "-preview." in version and self.view["channel"] == "Stable"):
                continue
            try:
                rows = await asyncio.to_thread(self.load_story, scope, version)
                self.set_story(scope, rows)
                if scope == "offer":
                    self.view["historyTarget"] = version
            except (OSError, ValueError, InvalidSignature):
                continue

    async def read_story(self, scope, version, manifest=None):
        def fetch():
            with client() as http:
                return self.load_story(scope, version, http, manifest)
        try:
            rows = await asyncio.to_thread(fetch)
        except (httpx.HTTPError, OSError, ValueError, InvalidSignature):
            self.view[scope + "Notice"] = "История неполна. Проверьте соединение и повторите проверку."
            return
        self.view[scope + "Notice"] = ""
        self.set_story(scope, rows)
        if scope == "offer":
            self.view["historyTarget"] = self.preferences["historyTarget"] = version
            tx.write(self.path, self.preferences)

    async def check(self):
        self.last_check = time.monotonic()
        self.deadline_changed.set()
        staged = self.prepared is not None
        if not staged:
            self.view.update(phase="checking", message="Проверяем GitHub Releases", target="", consent="", changes=[])
            self.offer = None
        def fetch():
            with client() as http:
                return discover(http, self.view["current"], self.view["channel"], (tx.CURRENT / "update-key.txt").read_bytes(), self.metadata)
        await self.read_story("installed", self.view["current"])
        latest = await asyncio.to_thread(fetch)
        self.view["checked"] = datetime.now().astimezone().strftime("%d.%m %H:%M")
        self.retry = None
        if staged:
            if latest and version_key(latest[0].version) > version_key(self.view["target"]):
                self.view["message"] = f"Также доступна {latest[0].version}. Чтобы выбрать её, отмените подготовленное обновление."
            return
        self.offer = latest
        if not self.offer:
            self.set_story("offer", [])
            self.preferences.pop("historyTarget", None)
            tx.write(self.path, self.preferences)
            self.view.update(phase="current", message="Доступных обновлений нет")
            return
        release = self.offer[0]
        seen = self.preferences.setdefault("offers", {})
        if release.version in seen and seen[release.version] != release.sha256:
            self.offer = None
            raise UpdateError("Опубликован другой пакет с тем же номером версии")
        if release.version not in seen:
            if len(seen) >= 20:
                del seen[next(iter(seen))]
            seen[release.version] = release.sha256
            tx.write(self.path, self.preferences)
        failed = (tx.WORK / "result.json")
        if failed.exists() and tx.read(failed).get("failed") == release.sha256:
            self.view.update(phase="error", message="Эта версия ранее не прошла проверку запуска")
            return
        if self.preferences.get("historyTarget") != release.version:
            self.set_story("offer", [])
        if notes.LEGACY_HINT in release.changes:
            await self.read_story("offer", release.version, notes.checksum(self.offer[1]))
        else:
            store = History(tx.WORK / "history", (tx.CURRENT / "update-key.txt").read_bytes())
            rows = await asyncio.to_thread(store.legacy, release.version, supplied=self.offer[1:])
            self.set_story("offer", rows)
            self.preferences["historyTarget"] = self.view["historyTarget"] = release.version
            tx.write(self.path, self.preferences)
            self.view["offerNotice"] = "Описание прежнего формата."
        self.view.update(phase="available", message="Доступно обновление", target=release.version,
                         consent=release.sha256, changes=[], total=release.size, received=0)

    def action(self, operation, value):
        if self.view["phase"] == "install":
            raise UpdateError("Установка уже началась.")
        if not self.enabled:
            raise UpdateError("Обновление доступно в установленном Marvin")
        if operation in {"news_seen", "news_page"}:
            news = self.view.get("whatsNew", {})
            token, _, index = value.partition("|")
            if token and token == news.get("id"):
                if operation == "news_seen":
                    self.preferences["newsSeen"] = token
                    tx.write(self.path, self.preferences)
                    self.view["whatsNew"] = dict(news, pending=False)
                elif index.isascii() and index.isdigit():
                    self.news_page(int(index))
            return
        if operation == "history":
            parts = value.split("|")
            if len(parts) == 5 and parts[0] in self.stories and all(v.isascii() and v.isdigit() for v in parts[3:]):
                self.story_page(*parts[:3], int(parts[3]), int(parts[4]))
            return
        if operation == "admin":
            if value not in {"on", "off"}:
                raise UpdateError("Неизвестный режим запуска")
            updated = dict(self.preferences, admin=value == "on")
            tx.write(self.path, updated)
            self.preferences.update(updated)
            self.view["admin"] = updated["admin"]
            return
        if operation == "autostart":
            if value not in {"on", "off"}:
                raise UpdateError("Неизвестное значение автозапуска")
            self.view["autostart"] = tx.autostart(value == "on")
            return
        if operation == "cancel":
            if self.prepared and not self.host.closing:
                self.clear_prepared()
                self.view.update(phase="available", message="Подготовленное обновление отменено")
            else:
                self.cancel.set()
            return
        if operation in {"later", "notified"}:
            if self.view["phase"] not in {"available", "ready", "deferred"}:
                return
            self.preferences["notified"] = self.view["target"]
            self.view["notified"] = self.view["target"]
            if operation == "later" and self.prepared:
                self.preferences["prepared"]["later"] = True
                self.view.update(readyPrompt=False, message="Пакет готов. Выберите удобное время для перезапуска.")
                tx.write(self.path, self.preferences)
                return
            tx.write(self.path, self.preferences)
            if operation == "later":
                self.view.update(phase="deferred", message="Установка отложена")
            return
        if operation == "restart":
            if not self.prepared or not value or value != self.view["consent"] or self.host.closing:
                raise UpdateError("Предложение изменилось. Проверьте подготовленную версию.")
            if self.task and not self.task.done():
                raise UpdateError("Дождитесь текущей проверки и повторите перезапуск.")
            self.launch(self.restart())
            return
        if self.task and not self.task.done():
            if operation == "install" and self.view["phase"] not in {"download", "prepare", "waiting"}:
                raise UpdateError("Дождитесь проверки выпуска и подтвердите обновление ещё раз.")
            return
        if operation == "channel":
            if value not in {"Stable", "Preview"}:
                raise UpdateError("Неизвестный канал")
            self.clear_prepared()
            self.set_story("offer", [])
            self.view["offerNotice"] = ""
            self.preferences.pop("historyTarget", None)
            self.view["channel"] = self.preferences["channel"] = value
            tx.write(self.path, self.preferences)
        if operation in {"check", "channel"}:
            self.launch(self.check())
        elif operation == "install":
            if self.prepared or not self.offer or not self.view["consent"] or value != self.view["consent"]:
                raise UpdateError("Предложение изменилось, проверьте обновления снова")
            self.cancel.clear()
            self.launch(self.install())

    async def install(self):
        release, raw, sig = self.offer
        prepare_profile(tx.CACHE)
        for path in tx.CACHE.iterdir():
            if path.is_file() and (path.suffix in {".part", ".nupkg"} or path.name in {MANIFEST, MANIFEST + ".sig"}):
                path.unlink()
        self.view.update(phase="preflight", received=0, message="Проверяем место для пакета и резервной копии")
        def fetch():
            tx.check_space(tx.WORK, release.size + release.unpacked + tx.size(tx.CURRENT) + 2 * tx.size(tx.PROFILE, profile=True))
            with client() as http:
                if notes.LEGACY_HINT in release.changes:
                    # Cache the complete signed interval before committing to an offline switch.
                    self.load_story("offer", release.version, http, notes.checksum(raw))
                self.view.update(phase="download", message="Загрузка подписанного выпуска")
                package = download(http, release, tx.CACHE, lambda n: self.view.update(received=n), self.cancel,
                                   verifying=lambda: self.view.update(phase="verify", message="Проверяем подпись и целостность пакета"))
            if signed_release(raw, sig, (tx.CURRENT / "update-key.txt").read_bytes()) != release:
                raise UpdateError("Предложение изменилось")
            tx.validate_package(package, release)
        await asyncio.to_thread(fetch)
        atomic_write(tx.CACHE / MANIFEST, raw)
        atomic_write(tx.CACHE / (MANIFEST + ".sig"), sig)
        self.view.update(phase="prepare", message="Подготовка локального пакета возврата")
        await self.stage(release, later=False)

    def clear_prepared(self):
        self.prepared = None
        self.view["readyPrompt"] = False
        if self.preferences.pop("prepared", None) is not None:
            tx.write(self.path, self.preferences)

    async def stage(self, release, later):
        prepared = await asyncio.to_thread(tx.prepare, release, self.port)
        self.preferences["prepared"] = dict(sha256=release.sha256, base=self.view["current"],
                                            channel=self.view["channel"], later=later)
        tx.write(self.path, self.preferences)
        self.prepared = prepared
        self.view.update(phase="ready", readyPrompt=not later, consent=release.sha256, target=release.version,
                         received=release.size, total=release.size, message="Пакет проверен и готов к установке.")

    async def restore_prepared(self):
        saved = self.preferences["prepared"]
        if (not isinstance(saved, dict) or saved.get("base") != self.view["current"]
                or saved.get("channel") != self.view["channel"] or tx.JOURNAL.exists()):
            self.clear_prepared()
            return
        previous_result = tx.WORK / "result.json"
        if previous_result.exists() and tx.read(previous_result).get("failed") == saved.get("sha256"):
            self.clear_prepared()
            return
        self.view.update(phase="verify", message="Проверяем сохранённый пакет")
        def load():
            raw = (tx.CACHE / MANIFEST).read_bytes()
            sig = (tx.CACHE / (MANIFEST + ".sig")).read_bytes()
            release = signed_release(raw, sig, (tx.CURRENT / "update-key.txt").read_bytes())
            failed = tx.WORK / "result.json"
            if (saved.get("sha256") != release.sha256 or version_key(release.version) <= version_key(self.view["current"])
                    or self.view["channel"] == "Stable" and release.channel != "Stable"
                    or failed.exists() and tx.read(failed).get("failed") == release.sha256):
                raise UpdateError("Сохранённое предложение больше не доступно")
            package = tx.CACHE / release.filename
            if package.stat().st_size != release.size or digest(package) != release.sha256:
                raise UpdateError("Повреждён сохранённый пакет")
            tx.validate_package(package, release)
            return release, raw, sig
        try:
            self.offer = await asyncio.to_thread(load)
            self.view.update(phase="prepare", target=self.offer[0].version, message="Подготавливаем координатор установки")
            # Recreate from the current installed binaries and bind to this live PID and port.
            await self.stage(self.offer[0], saved.get("later") is True)
        except Exception:
            self.clear_prepared()
            raise

    async def restart(self):
        # Admission and the final task check share one management loop turn.
        self.host.maintenance = True
        try:
            busy = self.host.update_blocker()
            if busy:
                self.view.update(phase="ready", readyPrompt=False,
                                 message="Перезапуск отложен: " + busy + ". Повторите после завершения.")
                return
            txn, state = self.prepared
            state["stores"] = list(self.host.jobs.stores)
            state["modules"] = [name for name, module in self.host.registry.modules.items()
                                if not getattr(module, "registration_error", None)]
            running = {k: v.error for k, v in self.host.registry.modules.items() if v.state == "running"}
            state["running"] = list(running)
            child = tx.begin(txn, state)
            self.view.update(phase="install", readyPrompt=False, message="Передаём установку")
            await asyncio.to_thread(tx.wait_for_viewer, txn, child)
            self.host.update_exit = (txn, state["nonce"], running)
            self.host.closing = True
            self.host.server.should_exit = True
        finally:
            if not self.host.closing:
                self.host.maintenance = False

    async def close(self):
        self.cancel.set()
        if self.timer:
            self.timer.cancel()
            await asyncio.gather(self.timer, return_exceptions=True)
        if self.task and not self.task.done():
            await asyncio.gather(self.task, return_exceptions=True)
