"""Trusted panel adapter. Steam data and job lifetimes belong to Runtime."""

import base64
import hashlib
import re
from uuid import uuid4

import httpx
from PySide6.QtCore import QBuffer, QIODevice, QObject, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices, QImage, QImageReader

from marvin.core import ipc
from marvin.core.config import protect_key
from marvin.steam.profile import Profile

from .media import Covers

HEADER = re.compile(
    r"https://(?:shared|cdn|store)(?:\.(?:akamai|fastly|cloudflare))?\.steamstatic\.com/(?:store_item_assets/)?steam/apps/[1-9]\d{0,9}/"
    r"(?:[a-f0-9]{32,64}/)?header(?:_[a-z]+)?\.jpg(?:\?t=\d+)?"
)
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


def cover_image(url):
    # No redirect, API key, Steam ID, cookie jar or arbitrary news URL.
    if not HEADER.fullmatch(url):
        return QImage()
    body = bytearray()
    with httpx.stream("GET", url, timeout=6, follow_redirects=False) as response:
        if (
            response.status_code != 200
            or response.headers.get("content-type", "").split(";")[0] != "image/jpeg"
        ):
            return QImage()
        for chunk in response.iter_raw(65536):
            if len(body) + len(chunk) > 2_000_000:
                return QImage()
            body.extend(chunk)
    buf = QBuffer()
    buf.setData(bytes(body))
    buf.open(QIODevice.ReadOnly)
    reader = QImageReader(buf, b"jpeg")
    reader.setAutoDetectImageFormat(False)
    size = reader.size()
    if not (0 < size.width() <= 4096 and 0 < size.height() <= 2048):
        return QImage()
    return reader.read().scaledToWidth(920) if size.width() > 920 else reader.read()


class SteamPanel(QObject):
    finished = Signal(str, "QVariantMap")
    coverReady = Signal(str)

    def __init__(self, host):
        super().__init__(host)
        self.host = host
        self.covers = Covers()
        self.store_enabled = False
        self.generation = 0

    @Slot(str, result=bool)
    def openLink(self, url):
        return bool(LINK.fullmatch(url)) and QDesktopServices.openUrl(QUrl(url))

    @Slot(str, result=str)
    def folder(self, url):
        return QUrl(url).toLocalFile()

    @Slot(str, result=str)
    def cover(self, url):
        if not self.store_enabled or not HEADER.fullmatch(url):
            return ""
        digest = hashlib.sha256(url.encode()).hexdigest()
        images = self.covers.images
        if digest in images:
            images.move_to_end(digest)
            return digest

        def done(image):
            if images is not self.covers.images or not self.store_enabled:
                return
            if isinstance(image, QImage) and not image.isNull():
                images[digest] = image
                while (
                    len(images) > 32
                    or sum(i.sizeInBytes() for i in images.values()) > 24 * 1024**2
                ):
                    images.popitem(last=False)
                self.coverReady.emit(url)

        self.host.schedule(
            "steam-cover-" + digest,
            lambda: (
                cover_image(url)
                if self.store_enabled and images is self.covers.images
                else None
            ),
            done,
            priority=-1,
        )
        return ""

    @Slot()
    def leave(self):
        self.store_enabled = False
        self.generation += 1
        self.covers.images = type(self.covers.images)()

    @Slot(str, "QVariantMap", str, result=str)
    def send(self, action, fields, secret):
        ticket = uuid4().hex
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
                Profile.model_validate(options)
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

        self.host.schedule("steam-panel-" + ticket, call, done)
        return ticket
