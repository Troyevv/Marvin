import asyncio
import logging
import os
import random
import shutil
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
from . import transaction as tx
from .feed import MANIFEST, UpdateError, client, discover, download


class Updates:
    def __init__(self, management, port):
        self.host = management
        self.port = port
        self.enabled = tx.installed() and management.profile == tx.PROFILE and not os.environ.get("MARVIN_DEV_RUN")
        self.offer = None
        self.metadata = {}
        self.task = None
        self.timer = None
        self.cancel = threading.Event()
        self.view = dict(enabled=self.enabled, current=application_version(), phase="idle", channel="Stable",
                         autostart=False, message="", received=0, total=0, changes=[], target="", consent="", checked="", notified="")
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
            except (ValueError, AttributeError):
                self.path.replace(self.path.with_suffix(".previous"))
                self.view["message"] = "Настройки канала восстановлены. Используется Stable."
            self.view.update(channel=self.preferences.get("channel", "Stable"), notified=self.preferences.get("notified", ""))
            if (tx.WORK / "result.json").exists():
                try:
                    self.view["message"] = tx.read(tx.WORK / "result.json")["message"]
                except (ValueError, KeyError):
                    self.view["message"] = "Не удалось прочитать результат предыдущего обновления"

    def start(self):
        if self.enabled:
            self.timer = asyncio.create_task(self.schedule())

    async def schedule(self):
        await asyncio.sleep(random.uniform(5, 25))
        while True:
            if not self.task or self.task.done():
                self.launch(self.check())
                await asyncio.shield(self.task)
            await asyncio.sleep(getattr(self, "retry", 12 * 3600))

    def launch(self, coroutine):
        self.task = asyncio.create_task(self.guard(coroutine))

    async def guard(self, operation):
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
            self.view.update(phase="error", message=message)

    async def check(self):
        self.view.update(phase="checking", message="Проверяем GitHub Releases", target="", consent="", changes=[])
        self.offer = None
        def fetch():
            with client() as http:
                return discover(http, self.view["current"], self.view["channel"], (tx.CURRENT / "update-key.txt").read_bytes(), self.metadata)
        self.offer = await asyncio.to_thread(fetch)
        self.view["checked"] = datetime.now().astimezone().strftime("%d.%m %H:%M")
        self.retry = 12 * 3600
        if not self.offer:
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
        self.view.update(phase="available", message="Доступно обновление", target=release.version,
                         consent=release.sha256, changes=release.changes, total=release.size, received=0)

    def action(self, operation, value):
        if not self.enabled:
            raise UpdateError("Обновление доступно в установленном Marvin")
        if operation == "autostart":
            if value not in {"on", "off"}:
                raise UpdateError("Неизвестное значение автозапуска")
            self.view["autostart"] = tx.autostart(value == "on")
            return
        if operation == "cancel":
            self.cancel.set()
            return
        if operation in {"later", "notified"}:
            self.preferences["notified"] = self.view["target"]
            self.view["notified"] = self.view["target"]
            tx.write(self.path, self.preferences)
            if operation == "later":
                self.view.update(phase="deferred", message="Установка отложена")
            return
        if self.task and not self.task.done():
            return
        if operation == "channel":
            if value not in {"Stable", "Preview"}:
                raise UpdateError("Неизвестный канал")
            self.view["channel"] = self.preferences["channel"] = value
            tx.write(self.path, self.preferences)
        if operation in {"check", "channel"}:
            self.launch(self.check())
        elif operation == "install":
            if not self.offer or not self.view["consent"] or value != self.view["consent"]:
                raise UpdateError("Предложение изменилось, проверьте обновления снова")
            self.cancel.clear()
            self.launch(self.install())

    async def install(self):
        release, raw, sig = self.offer
        prepare_profile(tx.CACHE)
        for path in tx.CACHE.iterdir():
            if path.is_file() and (path.suffix in {".part", ".nupkg"} or path.name in {MANIFEST, MANIFEST + ".sig"}):
                path.unlink()
        self.view.update(phase="download", received=0, message="Скачивание пакета")
        def fetch():
            tx.check_space(tx.WORK, release.size + release.unpacked + tx.size(tx.CURRENT) + 2 * tx.size(tx.PROFILE, profile=True))
            with client() as http:
                package = download(http, release, tx.CACHE, lambda n: self.view.update(received=n), self.cancel)
            tx.validate_package(package, release)
        await asyncio.to_thread(fetch)
        atomic_write(tx.CACHE / MANIFEST, raw)
        atomic_write(tx.CACHE / (MANIFEST + ".sig"), sig)
        self.view.update(phase="prepare", message="Подготовка локального пакета возврата")
        txn, state = await asyncio.to_thread(tx.prepare, release, self.port)
        self.view.update(phase="waiting", message="Проверяем активные задачи")
        try:
            deadline = time.monotonic() + 120
            while not self.cancel.is_set():
                self.host.maintenance = True
                try:
                    busy = self.host.update_blocker()
                    if not busy:
                        # Admission, the final queue check and shutdown share one loop turn.
                        state["stores"] = list(self.host.jobs.stores)
                        state["modules"] = [name for name, module in self.host.registry.modules.items()
                                            if not getattr(module, "registration_error", None)]
                        tx.begin(txn, state)
                        self.host.update_exit = (txn, state["nonce"],
                                                 {k: v.error for k, v in self.host.registry.modules.items() if v.state == "running"})
                        self.host.closing = True
                        self.host.server.should_exit = True
                        return
                finally:
                    if not self.host.closing:
                        self.host.maintenance = False
                self.view["message"] = "Ожидаем: " + busy
                if time.monotonic() >= deadline:
                    break
                await asyncio.sleep(1)
            self.view.update(phase="available", message="Установка отложена")
        finally:
            if not self.host.closing:
                await asyncio.to_thread(shutil.rmtree, txn, True)

    async def close(self):
        self.cancel.set()
        if self.timer:
            self.timer.cancel()
            await asyncio.gather(self.timer, return_exceptions=True)
        if self.task and not self.task.done():
            await asyncio.gather(self.task, return_exceptions=True)
