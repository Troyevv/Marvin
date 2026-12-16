"""Trusted panel adapter. Steam data and job lifetimes belong to Runtime."""

import base64
import hashlib
import time
from collections import OrderedDict
import re
from uuid import uuid4

import httpx
from PySide6.QtCore import QBuffer, QIODevice, QObject, QThreadPool, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices, QImage, QImageReader

from marvin.core import ipc
from marvin.core.config import protect_key

from .media import Covers

LINK = re.compile(
    r"https://(?:store\.steampowered\.com/app/[1-9]\d{0,9}/|"
    r"(?:steamstore-a\.akamaihd\.net|store\.steampowered\.com)/news/externalpost/steam_community_announcements/\d{1,20}|"
    r"steamcommunity\.com/dev/apikey)"
)
ERRORS = {
    "invalid_argument": "Проверьте введённые данные и период.",
    "permission_denied": "Источник отключён или игра недоступна в текущем профиле.",
    "source_unavailable": "Источник недоступен. Проверьте подключение и права.",
    "cursor_expired": "Список изменился. Обновите его перед продолжением.",
    "not_found": "У игры пока нет карточки. Загрузите данные витрины.",
    "unavailable": "Нет подключения. Проверьте настройки Steam.",
    "queue_full": "Очередь заполнена. Дождитесь завершения текущих заданий.",
    "ipc_size": "Ответ слишком большой. Уточните фильтры.",
}


class AssetThrottle(Exception):
    pass


def cover_image(url):
    # The control center can also run without the optional Steam package.
    from marvin.steam.artwork import trusted
    from marvin.steam.sources import retry_at, tls_context

    # No redirect, API key, Steam ID, cookie jar or arbitrary news URL.
    if not trusted(url):
        return QImage()
    body = bytearray()
    with httpx.stream("GET", url, timeout=6, follow_redirects=False, verify=tls_context()) as response:
        if response.status_code == 429:
            raise AssetThrottle(retry_at(response.headers.get("Retry-After"), time.time()))
        if response.status_code != 200:
            return QImage()
        for chunk in response.iter_raw(65536):
            if len(body) + len(chunk) > 5_000_000:
                return QImage()
            body.extend(chunk)
    buf = QBuffer()
    buf.setData(bytes(body))
    buf.open(QIODevice.ReadOnly)
    reader = QImageReader(buf)
    reader.setDecideFormatFromContent(True)
    if bytes(reader.format()).lower() not in (b"jpeg", b"png", b"webp", b"avif"):
        return QImage()
    size = reader.size()
    if not (0 < size.width() <= 4096 and 0 < size.height() <= 2160):
        return QImage()
    return reader.read()


class SteamPanel(QObject):
    finished = Signal(str, "QVariantMap")
    coverReady = Signal(str)

    def __init__(self, host):
        super().__init__(host)
        self.host = host
        self.covers = Covers()
        self.store_enabled = False
        self.generation = 0
        self.failures = OrderedDict()
        self.retry_after = 0
        # A bounded primary HTTP reply must not occupy the panel's serial local
        # projection queue (otherwise even cached navigation waits for Steam).
        self.primary_pool = QThreadPool(self)
        self.primary_pool.setMaxThreadCount(1)

    @Slot(str, bool, result=bool)
    def openGame(self, app_id, browser):
        if not re.fullmatch(r"[1-9][0-9]{0,9}", app_id) or int(app_id) > 4294967295:
            return False
        url = f"https://store.steampowered.com/app/{app_id}/" if browser else f"steam://store/{app_id}"
        return QDesktopServices.openUrl(QUrl(url))

    @Slot(str, result=bool)
    def openLink(self, url):
        return bool(LINK.fullmatch(url)) and QDesktopServices.openUrl(QUrl(url))

    @Slot(str, result=str)
    def folder(self, url):
        return QUrl(url).toLocalFile()

    @Slot("QVariantList", result="QVariantMap")
    def artwork(self, urls):
        if not self.store_enabled:
            return {}
        from marvin.steam.artwork import trusted

        images = self.covers.images
        for url in urls:
            if not trusted(url):
                continue
            digest = hashlib.sha256(url.encode()).hexdigest()
            if digest in images:
                images.move_to_end(digest)
                image = images[digest]
                return dict(key=digest, width=image.width(), height=image.height())
            if self.failures.get(digest, 0) > time.time():
                continue
            if self.retry_after <= time.time():
                self.load_asset(images, url, digest)
            break
        return {}

    def load_asset(self, images, url, digest):
        def fetch():
            if self.store_enabled and images is self.covers.images and time.time() >= self.retry_after:
                try:
                    return cover_image(url)
                except AssetThrottle as e:
                    # The existing single export worker observes the pause before dequeuing more URLs.
                    self.retry_after = max(time.time() + 60, e.args[0])
                except (httpx.HTTPError, OSError):
                    return QImage()
            return None

        def done(image):
            if images is not self.covers.images or not self.store_enabled or image is None:
                return
            if isinstance(image, QImage) and not image.isNull():
                images[digest] = image
                while len(images) > 64 or sum(i.sizeInBytes() for i in images.values()) > 48 * 1024**2:
                    images.popitem(last=False)
            else:
                self.failures[digest] = time.time() + 300
                if len(self.failures) > 128:
                    self.failures.popitem(last=False)
            self.coverReady.emit(url)

        self.host.schedule("steam-cover-" + str(self.generation) + digest, fetch, done, priority=-1)

    @Slot()
    def leave(self):
        self.store_enabled = False
        self.generation += 1
        self.failures.clear()
        self.covers.images = type(self.covers.images)()

    def close(self):
        self.leave()
        # Match RuntimePanel's IPC shutdown: no worker may emit into a destroyed
        # host. Leaving/hiding the page does not cancel Runtime collection.
        self.primary_pool.waitForDone()

    @Slot(str, "QVariantMap", str, result=str)
    def send(self, action, fields, secret):
        ticket = uuid4().hex
        if self.host.closed:
            return ticket
        if action in ("clear", "disconnect", "connect"):
            self.leave()
        generation = self.generation

        def call():
            args = dict(fields)
            options = args.get("options", {})
            # QML Number may arrive as an integral double. Do not coerce arbitrary strings.
            for k in ("limit", "app_id", "achievement_limit", "genre", "category"):
                if type(options.get(k)) is float and options[k].is_integer():
                    options[k] = int(options[k])
            if action == "connect":
                options["interests"] = [int(i) for i in options.get("interests", [])]
            if secret and action in {"connect", "key"}:
                args["sealed"] = base64.b64encode(protect_key(secret)).decode("ascii")
            if action in {"findings", "discovery_archive", "discovery_defer"}:
                return ipc.request(
                    self.host.profile,
                    "dot_panel",
                    action=action,
                    panel_token=self.host.token,
                    **args,
                )
            return ipc.request(
                self.host.profile,
                "steam",
                action=action,
                panel_token=self.host.token,
                **args,
            )

        def done(data):
            if action == "settings" and generation == self.generation:
                self.store_enabled = bool((data.get("profile") or {}).get("store"))
            self.finished.emit(ticket, data)

        if action == "sync" and fields.get("options", {}).get("foreground") is True:
            key = "steam-primary-" + ticket
            self.host.pending[key] = done
            self.primary_pool.start(lambda: self.host.run_ipc(key, call))
        else:
            self.host.schedule("steam-panel-" + ticket, call, done)
        return ticket
