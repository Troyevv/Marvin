"""User-selected files over the current authenticated Desktop session."""

import asyncio
import base64
import hashlib
import os
from pathlib import Path
import tempfile

from marvin.core.link import FILE_CHUNK, FILE_LIMIT, filename


def publish(part, name):
    """Same-directory, no replacement, including a concurrent download."""
    if os.name == "nt":
        with open(str(part) + ":Zone.Identifier", "wb") as stream:
            stream.write(b"[ZoneTransfer]\r\nZoneId=3\r\n")
    for number in range(10000):
        dest = part.parent / name
        if number:
            dest = dest.with_name(f"{dest.stem} ({number}){dest.suffix}")
        try:
            if os.name == "nt":
                part.rename(dest)
            else:
                os.link(part, dest)
            return dest.name
        except FileExistsError:
            continue
    raise FileExistsError


class Transfers:
    def __init__(self):
        self.link = self.task = self.incoming = None
        self.peers = []
        self.message = self.handled = self.ticket = ""
        self.waiting = self.cancelled = False
        self.percent = 0

    def poll(self, link, allowed, response):
        self.link, self.allowed = link, allowed
        owners = response.get("profiles", {})
        self.peers = [
            dict(id=row["device_id"], label=row["label"], kind=row.get("kind", "windows"),
                 owner="Общее" if row.get("shared") else owners.get(row.get("profile_id"), "Без профиля"))
            for row in response["devices"] if row.get("files") and row["online"] and row["device_id"] != link.device
        ]
        offer = response.get("incoming_file")
        if not self.task:
            self.incoming = offer if offer and offer["id"] != self.handled else None

    def view(self):
        return dict(enabled=bool(self.link and self.allowed()), peers=self.peers, incoming=self.incoming,
                    active=bool(self.task), waiting=self.waiting, message=self.message, percent=self.percent)

    async def disconnect(self):
        self.link = self.incoming = None
        self.peers = []
        if self.task:
            task = self.task
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            self.task = None
            self.message = "Связь прервалась. Проверьте «Загрузки» получателя."

    def command(self, cmd):
        if cmd.action == "cancel" and self.task:
            self.cancelled = True
        elif cmd.action == "dismiss" and not self.task:
            self.message = ""
        elif not self.task and self.link and self.allowed():
            offer = self.incoming
            if cmd.action == "send" and not offer and any(p["id"] == cmd.target for p in self.peers):
                self.message = "Ожидаем приёма · " + Path(cmd.path).name
            elif offer and cmd.action in ("accept", "decline") and cmd.target == offer["id"]:
                self.handled = offer["id"]
                self.incoming = None
                self.message = "Принимаем файл…" if cmd.action == "accept" else "Отклоняем…"
            else:
                return {"ok": False}
            self.waiting = cmd.action == "send"
            self.cancelled = False
            self.percent = 0
            self.ticket = offer["id"] if offer else ""
            self.task = asyncio.create_task(self.run(cmd, offer))
        else:
            return {"ok": False}
        return {"ok": True}

    async def request(self, op, **args):
        while self.link and self.allowed():
            if self.cancelled and op != "cancel":
                raise asyncio.CancelledError
            response = await self.link.exchange("files", result=dict(op=op, id=self.ticket, **args))
            result = response["transfer"]
            if self.cancelled and op not in ("offer", "cancel"):
                raise asyncio.CancelledError
            if result.get("error"):
                raise ConnectionError
            if not result.get("retry"):
                return result
        raise ConnectionError

    async def run(self, cmd, offer):
        try:
            if cmd.action == "send":
                await self.send(Path(cmd.path), cmd.target)
            elif cmd.action == "accept":
                await self.receive(offer, Path(cmd.path))
            else:
                self.message = ""
        except asyncio.CancelledError:
            self.message = "Передача отменена"
        except Exception:
            self.message = "Передача не завершена. Проверьте связь и свободное место."
        finally:
            if self.ticket and self.link:
                try:
                    async with asyncio.timeout(4):
                        await self.request("cancel")
                except Exception:
                    pass
            self.waiting = False
            self.task = None

    async def send(self, path, target):
        if not path.is_absolute() or path.drive.startswith("\\\\") or not await asyncio.to_thread(path.is_file):
            raise ValueError
        size = (await asyncio.to_thread(path.stat)).st_size
        if size > FILE_LIMIT:
            self.message = "Выберите файл размером до 1 ГиБ"
            return
        result = await self.request("offer", name=filename(path.name), size=size, target=target)
        self.ticket = result["id"]
        try:
            if (await self.request("wait"))["state"] != "sending":
                raise ConnectionError
        except ConnectionError:
            self.message = "Получатель не принял файл"
            return
        self.waiting = False
        self.message = "Отправляем · " + path.name
        digest = hashlib.sha256()
        offset = 0
        with path.open("rb") as source:
            while block := await asyncio.to_thread(source.read, FILE_CHUNK):
                if offset + len(block) > size:
                    raise ValueError
                digest.update(block)
                await self.request("put", offset=offset, data=base64.b64encode(block).decode())
                offset += len(block)
                self.percent = offset * 100 // size
        if offset != size:
            raise ValueError
        await self.request("finish", offset=size, digest=digest.hexdigest())
        if (await self.request("wait"))["state"] != "saved":
            raise ValueError
        self.ticket = ""
        self.message = "Файл доставлен · " + path.name

    async def receive(self, offer, folder):
        name, size = filename(offer["name"]), offer["size"]
        if not folder.is_absolute() or not 0 <= size <= FILE_LIMIT:
            raise ValueError
        await asyncio.to_thread(folder.mkdir, parents=True, exist_ok=True)
        digest = hashlib.sha256()
        offset = 0
        temp = tempfile.NamedTemporaryFile(dir=folder, suffix=".part", delete=False)
        part = Path(temp.name)
        try:
            with temp:
                await self.request("accept")
                self.message = "Получаем · " + name
                while offset < size:
                    result = await self.request("get", offset=offset)
                    block = base64.b64decode(result["data"], validate=True)
                    if not 0 < len(block) <= min(FILE_CHUNK, size - offset):
                        raise ValueError
                    await asyncio.to_thread(temp.write, block)
                    digest.update(block)
                    offset += len(block)
                    self.percent = offset * 100 // size
                await asyncio.to_thread(temp.flush)
            if (await self.request("get", offset=size))["digest"] != digest.hexdigest():
                raise ValueError
            saved = await asyncio.to_thread(publish, part, name)
            self.message = "Сохранено в «Загрузки» · " + saved
            try:
                result = await self.link.exchange("files", result=dict(op="saved", id=self.ticket, digest=digest.hexdigest()))
                if result["transfer"].get("state") != "saved":
                    raise ConnectionError
            except Exception:
                self.message += " · Отправитель мог не получить подтверждение"
            finally:
                self.ticket = ""
        finally:
            part.unlink(missing_ok=True)
