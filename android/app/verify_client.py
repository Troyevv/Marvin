"""Temporary headless Marvin Server with the emulator's 10.0.2.2 host alias."""
import asyncio
import time
import base64
import hashlib
from contextlib import contextmanager
from ipaddress import IPv4Interface, IPv4Address
from pathlib import Path
import socket
import tempfile
import subprocess
import unittest

from marvin.core.link import STATUS
from marvin.server import private_link
from marvin.server.n8n.runtime import serve
import test_link
from verify_emulator import adb, find, tap

APP = "dev.marvin.app.debug"


def open_app():
    adb("shell", "am", "start", "-W", "-n", APP + "/dev.marvin.app.Home")


@contextmanager
def landscape(height):
    # Only the disposable lab phone. Reset geometry before QR, keyboard and gesture tests.
    try:
        adb("shell", "wm", "size", f"{height}x1920")
        adb("shell", "wm", "density", "240")
        adb("shell", "wm", "user-rotation", "lock", "1")
        time.sleep(2)
        yield
    finally:
        adb("shell", "wm", "user-rotation", "lock", "0")
        adb("shell", "wm", "size", "reset")
        adb("shell", "wm", "density", "reset")
        adb("shell", "wm", "user-rotation", "free")
        time.sleep(2)


class AdaptiveDisplay(unittest.TestCase):
    def test_agent_views(self):
        def capture(name):
            Path("agent-" + name + ".png").write_bytes(subprocess.check_output(
                ["adb", "-s", "emulator-5582", "exec-out", "screencap", "-p"], timeout=20))

        def scene(name, *expected):
            adb("shell", "am", "start", "-S", "-W", "-n", APP + "/dev.marvin.app.DisplayLab",
                "--es", "agent", name, "--ez", "amber", "true" if name in ("done", "waiting") else "false")
            for title in expected:
                find("text", title, package=APP)
            if name != "waiting":
                capture(name)

        def reveal_bottom():
            # Keep the swipe entirely inside the message list, above the pinned composer.
            adb("shell", "input", "swipe", "540", "1740", "540", "680", "400")
            time.sleep(.6)

        try:
            scene("history", "Чаты с Марвином", "Марвин ответил")
            scene("new", "Чем помочь?")
            tap(find("text", "Авто", package=APP, exact=True))
            find("text", "Резервная модель", package=APP)
            find("text", "Недоступна", package=APP)
            capture("models")
            scene("running", "Готовлю сводку", "Свернуть чат", "Остановить проверку")
            scene("done", "Загрузка процессора")
            tap(find("text", "Выполнено 2 этапа", package=APP))
            find("text", "Проверил доступность", package=APP)
            reveal_bottom()
            tap(find("text", "Все значения", package=APP))
            reveal_bottom()
            find("text", "Скрыть значения", package=APP)
            find("text", "09:12", package=APP)
            capture("values")
            scene("waiting", "Нужно решение", "Разрешить один раз", "Отклонить")
            scene("failed", "Служба не ответила")
            scene("offline", "Нет связи с сервером")
        finally:
            adb("shell", "am", "force-stop", APP)

    def widget_report(self, predicate):
        # View.post reads actual RemoteViews labels. adb uiautomator dump waits for an idle
        # accessibility tree which cannot be assumed while the launcher's clock ticks.
        for _ in range(24):
            lines = adb("logcat", "-d", "-v", "raw", "-s", "MarvinWidgetLab:I").splitlines()
            for line in reversed(lines):
                if predicate(line):
                    return line
            time.sleep(.5)
        self.fail(f"Missing widget host evidence: {lines[-8:]}")

    def check_widget_process(self):
        def publish(online, prior=""):
            adb("shell", "am", "broadcast", "-n", APP + "/dev.marvin.app.WidgetPublisherLab",
                "--ez", "publish", "true" if online else "false")
            expected = "|1 / 1|" if online else "|—|Нет связи|"
            return self.widget_report(lambda line: expected in line and not line.startswith(prior + "|"))

        # Only the disposable lab's debug package. Keep the independent widget host running.
        adb("shell", "am", "start", "-S", "-W", "-n", APP + "/dev.marvin.app.WidgetHostLab")
        self.widget_report(lambda line: line == "host ready")
        first = publish(True)
        generation = first.split("|")[0]
        host = adb("shell", "pidof", APP + ":widgethost").strip()
        publisher = adb("shell", "pidof", APP).strip()
        self.assertTrue(host.isdigit() and publisher.isdigit() and host != publisher)
        adb("shell", "run-as", APP, "kill", "-9", publisher)
        time.sleep(1.5)
        prefix = generation + "|1 / 1|"
        stopped = self.widget_report(lambda line: line.startswith(prefix))
        self.widget_report(lambda line: line.startswith(prefix) and line > stopped)
        self.assertEqual(adb("shell", "pidof", APP + ":widgethost").strip(), host)
        publish(False)
        publish(True, generation)
        self.assertEqual(adb("shell", "pidof", APP + ":widgethost").strip(), host)

    def test_remote(self):
        def frame(name):
            time.sleep(.8)
            prefix = ["adb", "-s", "emulator-5582", "exec-out", "screencap"]
            Path(name + ".png").write_bytes(subprocess.check_output([*prefix, "-p"], timeout=20))
            raw = subprocess.check_output(prefix, timeout=20)
            w, h = (int.from_bytes(raw[i:i + 4], "little") for i in (0, 4))
            self.assertGreater(w, h)
            pixels = raw[-w*h*4:]
            return b"".join(pixels[4*(row*w+w*2//3):4*(row*w+w*11//12)] for row in range(h//5, 2*h//5))

        def key(code):
            adb("shell", "input", "keyevent", "KEYCODE_" + code)
            time.sleep(.45)

        def label(text):
            return find("text", text, exact=True, package=APP)

        original = adb("shell", "settings", "get", "global", "animator_duration_scale").strip()
        try:
            with landscape(1080):
                for scale, name in (("1", "marvin"), ("0", "covas")):
                    adb("shell", "settings", "put", "global", "animator_duration_scale", scale)
                    adb("shell", "am", "start", "-S", "-W", "-n", APP + "/dev.marvin.app.DisplayLab",
                        "--ez", "amber", "true" if scale == "0" else "false")
                    base = name + "-tv"
                    frame(base + "-start")
                    label("Общие устройства")
                    label("Телевизор")
                    tree = adb("exec-out", "cat", "/data/local/tmp/lab.xml")
                    self.assertNotIn("Личный телефон", tree)
                    self.assertNotIn("Брифинг Dot", tree)
                    first = frame(base)
                    self.assertEqual(first == frame(base + "-next"), scale == "0")
                    key("DPAD_LEFT")  # leave touch mode on the phone emulator
                    key("DPAD_RIGHT")
                    frame(base + "-focus")
                    label("37%")
                    key("DPAD_CENTER")
                    label("Готово")
                    key("BACK")
                    label("Общие устройства")
                    key("DPAD_UP")
                    key("DPAD_CENTER")
                    label("К устройствам")
                    key("BACK")
                    label("Общие устройства")
                    adb("shell", "am", "start", "-S", "-W", "-n", APP + "/dev.marvin.app.DisplayLab",
                        "--es", "resident", "orbi", "--ez", "amber", "true" if scale == "0" else "false")
                    label("Общие устройства")
                    frame(base + "-pet")
            for name in ("marvin", "covas"):
                adb("shell", "am", "start", "-S", "-W", "-n", APP + "/dev.marvin.app.DisplayLab",
                    "--es", "resident", "koda", "--ez", "widgets", "true", "--ez", "amber",
                    "true" if name == "covas" else "false")
                for title in ("Брифинг Dot", "Планшет"):
                    expected = f"preview {str(name == 'covas').lower()} {title}"
                    self.widget_report(lambda line: line == expected)
                Path(name + "-widgets.png").write_bytes(subprocess.check_output(
                    ["adb", "-s", "emulator-5582", "exec-out", "screencap", "-p"], timeout=20))
            self.check_widget_process()
        finally:
            adb("shell", "am", "force-stop", APP)
            if original == "null":
                adb("shell", "settings", "delete", "global", "animator_duration_scale")
            else:
                adb("shell", "settings", "put", "global", "animator_duration_scale", original)


def check_pet_tablet():
    with landscape(1200):
        find("content-desc", "Кода", exact=True, package=APP)
        Path("marvin-pet-tablet.png").write_bytes(subprocess.check_output(
            ["adb", "-s", "emulator-5582", "exec-out", "screencap", "-p"], timeout=15))
        adb("shell", "wm", "user-rotation", "lock", "0")
        time.sleep(2)
        find("content-desc", "Кода", exact=True, package=APP)
        find("text", "Брифинг Dot", exact=True, package=APP)
        Path("marvin-pet-portrait.png").write_bytes(subprocess.check_output(
            ["adb", "-s", "emulator-5582", "exec-out", "screencap", "-p"], timeout=15))


def check_tablet():
    with landscape(1200):
        find("text", "Адрес сервера", exact=True, package=APP)
        tap(find("text", "Это устройство", exact=True, package=APP))
        find("text", "За 7 дней", exact=True, package=APP)
        find("text", "Отправить файл", exact=True, package=APP)
        find("text", "Ноутбук", exact=True, package=APP)
        Path("covas-tablet.png").write_bytes(subprocess.check_output(
            ["adb", "-s", "emulator-5582", "exec-out", "screencap", "-p"], timeout=15))
    # The same explicitly selected peer must survive the transition into a compact window.
    find("text", "За 7 дней", exact=True, package=APP)
    tap(find("text", "Готово", exact=True, package=APP))
    find("text", "Мой дом", exact=True, package=APP)


def record_dot():
    # The lab shows only synthetic data. Older virtual GPUs may lack a video encoder.
    adb("shell", "dumpsys", "gfxinfo", APP, "reset")
    time.sleep(4)
    report = adb("shell", "dumpsys", "gfxinfo", APP)
    clip = "/sdcard/Movies/animated-dot.mp4"
    try:
        adb("shell", "screenrecord", "--size", "720x1560", "--time-limit", "7", clip)
        adb("pull", clip, "animated-dot.mp4")
    except subprocess.CalledProcessError:
        print("Video encoder unavailable, see the mandatory motion and reduced-motion checks.")
    print("Dot frame statistics", [line for line in report.splitlines()
                                   if "frames rendered" in line or "Janky frames" in line or "percentile:" in line][:7])


def check_camera():
    # The disposable emulator camera is fed a synthetic, unusable invitation.
    def click(text):
        tap(find("text", text, exact=True, package=APP))

    def capture(name):
        time.sleep(.6)
        Path(name + ".png").write_bytes(subprocess.check_output(
            ["adb", "-s", "emulator-5582", "exec-out", "screencap", "-p"], timeout=15))

    adb("shell", "pm", "grant", APP, "android.permission.CAMERA")
    open_app()
    find("text", "Выбрать снимок QR-кода", exact=True, package=APP)
    capture("qr-marvin")
    click("Сменить тему")
    capture("qr-covas")
    click("Сканировать QR-код")
    try:
        find("text", "Подключить устройство?", exact=True, package=APP)
        find("text", "10.0.2.2:8769 · aaaaaaaaaaaaaaaa", package=APP)
    finally:
        capture("qr-invite")
    click("Отмена")
    find("text", "Сканировать QR-код", exact=True, package=APP)
    click("Сменить тему")


def cancel_saved_invite(folder, url, pin):
    import segno

    # Private to this disposable emulator. Never upload the live test invitation.
    image = folder / "Marvin-invite.png"
    segno.make_qr(url).save(str(image), scale=8)
    pick_image(image, "Выбрать снимок QR-кода")
    find("text", "Подключить устройство?", exact=True, package=APP)
    find("text", "10.0.2.2:8769 · " + pin[:16], package=APP)
    tap(find("text", "Отмена", exact=True, package=APP))
    find("text", "Сканировать QR-код", exact=True, package=APP)


def pick_image(image, button):
    album = "MarvinLab"
    path = f"/sdcard/Pictures/{album}/{image.name}"
    adb("shell", "mkdir", "-p", f"/sdcard/Pictures/{album}")
    adb("push", str(image), path)
    adb("shell", "am", "broadcast", "-a", "android.intent.action.MEDIA_SCANNER_SCAN_FILE", "-d", "file://" + path)
    # The scanner broadcast can return before the image reaches MediaStore.
    for _ in range(40):
        names = adb("shell", "content", "query", "--uri", "content://media/external/images/media",
                    "--projection", "_display_name:bucket_display_name")
        if any(image.name in row and album in row for row in names.splitlines()):
            break
        time.sleep(.25)
    else:
        raise RuntimeError("Training image not indexed by Android MediaStore")
    tap(find("text", button, exact=True, package=APP))
    # Recents and Downloads are separate queries. Browse the indexed MediaStore album directly.
    picker = "com.android.documentsui"

    def choose(label):
        from xml.etree import ElementTree

        for _ in range(8):
            adb("shell", "uiautomator", "dump", "/data/local/tmp/lab.xml")
            root = ElementTree.fromstring(adb("exec-out", "cat", "/data/local/tmp/lab.xml"))
            nodes = [n for n in root.iter("node") if n.get("package") == picker]
            for node in nodes:
                # The grid can expose a thumbnail description instead of the list's text.
                if any(node.get(field, "").startswith(label) for field in ("text", "content-desc")):
                    tap(node)
                    return
            time.sleep(.5)
        # Only synthetic images. Never capture the invitation pixels.
        visible = [(n.get("resource-id"), n.get("text") or n.get("content-desc")) for n in nodes
                   if n.get("text") or n.get("content-desc")]
        raise RuntimeError(f"Missing picker entry {label}: {visible}")

    # Android can remember the previous album for a second request.
    bar = find("resource-id", ":id/toolbar", package=picker)
    if any(n.get("text") == album for n in bar.iter("node")):
        choose(image.stem)
        return
    drawer = next(node for node in bar.iter("node") if node.get("class") == "android.widget.ImageButton")
    tap(drawer)
    choose("Images")
    choose(album)
    choose(image.stem)


def enter_link(link):
    open_app()
    tap(find("text", "Ссылка с сервера", package=APP))
    # Wait for the text editor and its input connection before injecting the invitation.
    field = find("focused", "true", exact=True, package=APP)
    if field.get("class") != "android.widget.EditText":
        raise RuntimeError("Invitation field has no input focus")
    # adb input emits individual hardware key events. Give the editor time to commit
    # each segment, including the shifted characters in the invitation prefix.
    for offset in range(0, len(link), 32):
        adb("shell", "input", "text", link[offset:offset+32])
    field = find("focused", "true", exact=True, package=APP)
    print("Invitation length (masked / expected)", len(field.get("text", "")), len(link))
    adb("shell", "input", "keyevent", "KEYCODE_BACK")
    tap(find("text", "Подключить по ссылке", exact=True, package=APP))
    try:
        tap(find("text", "Позже", exact=True, package=APP))
    except RuntimeError:
        # Only report known UI states, never the invitation or key material.
        from xml.etree import ElementTree
        screen = ElementTree.fromstring(adb("exec-out", "cat", "/data/local/tmp/lab.xml"))
        markers = ("Подключить устройство", "Проверьте имя", "Сертификат сервера", "Код не принят",
                   "Не удалось найти", "Мой дом", "Нет связи", "Сервер отклонил", "Сервер на связи")
        print("Pairing state", [m for m in markers if any(n.get("text", "").startswith(m)
                                                         for n in screen.iter("node"))])
        raise


class RealDevice(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = test_link.Devices.asyncSetUp
    route = test_link.Devices.route
    post = test_link.Devices.post
    attach = test_link.Devices.attach

    async def transfer(self, target):
        tools = [dict(name=STATUS, read=True, grant="read", schema={}, description="Read")]
        args, session = await self.attach(0, tools)
        sequence = 0

        async def send(op, **fields):
            nonlocal sequence
            while True:
                sequence += 1
                response = await self.post(0, "files", session, sequence, result=dict(op=op, **fields))
                result = response.raise_for_status().json()["transfer"]
                self.assertNotIn("error", result)
                if not result.get("retry"):
                    return result

        async def online():
            step = 3
            while True:
                response = await self.post(0, "poll", session, step, revision=args["expected_revision"],
                                           result={"file_transfer": 1})
                response.raise_for_status()
                step += 1

        task = asyncio.create_task(online())
        try:
            async with asyncio.timeout(60):
                while not self.app.gateway.devices.sessions[args["device_id"]].files:
                    await asyncio.sleep(.1)
                raw = b"Marvin file test " * 2048
                offer = await send("offer", name="marvin-transfer.txt", size=len(raw), target=target)
                ticket = offer["id"]
                accept = await asyncio.to_thread(lambda: find("text", "Принять", exact=True, package=APP))
                screen = await asyncio.to_thread(subprocess.check_output,
                    ["adb", "-s", "emulator-5582", "exec-out", "screencap", "-p"], timeout=15)
                Path("file-receive.png").write_bytes(screen)
                await asyncio.to_thread(tap, accept)
                self.assertEqual((await send("wait", id=ticket))["state"], "sending")
                await send("put", id=ticket, offset=0, data=base64.b64encode(raw).decode())
                await send("finish", id=ticket, offset=len(raw), digest=hashlib.sha256(raw).hexdigest())
                self.assertEqual((await send("wait", id=ticket))["state"], "saved")
                saved = await asyncio.to_thread(adb, "exec-out", "cat", "/sdcard/Download/marvin-transfer.txt")
                self.assertEqual(saved.encode(), raw)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def check_tasks(self, profile):
        from marvin.server import household
        devices = self.app.gateway.devices
        family = devices.store.run(household.read)
        self.assertEqual(family.group(self.rows[0])["profile_id"], profile)
        tools = [dict(name=name, read=True, grant="read", schema={}, description="Read")
                 for name in (STATUS, "marvin_list_tasks", "system_get_current_load")]
        args, session = await self.attach(0, tools)
        now = time.time()
        lines = [dict(kind="backup", state="running", done=3, total=5, updated=now),
                 dict(kind="system_file_analysis", state="running", done=5830, updated=now-20),
                 dict(kind="codex", state="succeeded", done=1, updated=now-240),
                 dict(kind="verify_storage", state="interrupted", done=1, total=5, updated=now-720)]

        async def click(text, attribute="text"):
            await asyncio.to_thread(lambda: tap(find(attribute, text, exact=True, package=APP)))

        async def snapshot(theme):
            await asyncio.sleep(.6)
            data = await asyncio.to_thread(subprocess.check_output,
                ["adb", "-s", "emulator-5582", "exec-out", "screencap", "-p"], timeout=15)
            Path(theme + "-alerts.png").write_bytes(data)

        async def online():
            sequence = 3
            wanted = False
            while True:
                result = await self.post(0, "poll", session, sequence, revision=args["expected_revision"],
                                         measurement_generation=family.generation, task_source=True,
                                         measurement=dict(observed=time.time(), disk=94),
                                         task_lines=lines if wanted else None)
                wanted = result.raise_for_status().json().get("tasks_requested", False)
                sequence += 1
                if stop.is_set():
                    (await self.post(0, "close", session, sequence)).raise_for_status()
                    return

        stop = asyncio.Event()
        async with asyncio.TaskGroup() as group:
            group.create_task(online())
            await asyncio.to_thread(adb, "shell", "pm", "grant", APP, "android.permission.POST_NOTIFICATIONS")
            await click("События дома", "content-desc")
            await click("Устройства", "content-desc")
            await click("Задачи ПК", "content-desc")
            await asyncio.to_thread(lambda: find("text", "Занято на диске · 94%", exact=True, package=APP))
            await snapshot("marvin")
            await click("Готово")
            for theme in ("MARVIN", "COVAS"):
                if theme == "COVAS":
                    await click("Настройки")
                    await click("Сменить на COVAS")
                await click("Задачи")
                await asyncio.to_thread(lambda: find("text", "Настроить подтверждения", exact=True, package=APP))
                await asyncio.to_thread(lambda: find("text", "Шаги · 3 из 5", exact=True, package=APP))
                screen = await asyncio.to_thread(subprocess.check_output,
                    ["adb", "-s", "emulator-5582", "exec-out", "screencap", "-p"], timeout=15)
                Path(theme.lower() + "-tasks.png").write_bytes(screen)
            await click("Обзор")
            lines[0].update(state="succeeded", updated=time.time(), done=5)
            async with asyncio.timeout(35):
                while True:
                    notices = await asyncio.to_thread(adb, "shell", "dumpsys", "notification", "--noredact")
                    if "Откройте Marvin, чтобы посмотреть изменения" in notices:
                        break
                    await asyncio.sleep(1)
            await click("События дома", "content-desc")
            await asyncio.to_thread(lambda: find("text", "Резервная копия · Готово", exact=True, package=APP))
            await snapshot("covas")
            await click("Очистить")
            await asyncio.to_thread(lambda: find("text", "Новых событий нет", exact=True, package=APP))
            await click("Готово")
            await click("Задачи")
            stop.set()
        await asyncio.to_thread(lambda: find("text", "Компьютер не в сети", package=APP))
        await click("Настройки")
        await click("Сменить на MARVIN")
        await click("Обзор")

    async def inbox(self, device, profile, after_update=False):
        from marvin.server import household
        devices = self.app.gateway.devices
        session = devices.sessions[device]

        async def click(text, attribute="text"):
            await asyncio.to_thread(lambda: tap(find(attribute, text, exact=True, package=APP)))

        async def wait_for(enabled):
            async with asyncio.timeout(30):
                while ("marvin_show_message" in session.tools) != enabled or not session.receiver:
                    await asyncio.sleep(.2)

        async def call(name, message="test", error=None, **data):
            await wait_for(True)
            result = await self.route("call_device_tool", device_id=device, tool_name="marvin_" + name,
                                      expected_revision=session.revision,
                                      arguments=dict(profile_id=profile, message_id=message, **data))
            value = result.structuredContent
            if error:
                self.assertTrue(result.isError, value)
                self.assertEqual(value["code"], error)
            else:
                self.assertFalse(result.isError, value)
                self.assertNotIn("title", value)
            return value

        async def snapshot(name):
            await asyncio.sleep(.6)
            data = await asyncio.to_thread(subprocess.check_output,
                ["adb", "-s", "emulator-5582", "exec-out", "screencap", "-p"], timeout=15)
            Path(name + ".png").write_bytes(data)

        await click("Ответы")
        await click("Включить приём")
        await wait_for(True)
        if after_update:
            self.assertEqual((await call("get_message_status"))["delivery"], "displayed")
            await snapshot("covas-inbox")
            await click("Настройки ответов", "content-desc")
            await asyncio.to_thread(lambda: find("text", "14 дней", exact=True, package=APP))
            await click("Готово")
            # Leave and rejoin the original profile between two polls.
            family = devices.store.run(household.read)
            credentials = {item.device_id: item.digest for item in devices.clients()}
            for i, owner in enumerate(("shared", profile)):
                devices.store.run(household.change, family.generation+i, credentials, "assign", device, owner)
            await wait_for(False)
            await click("Включить приём")
            await call("get_message_status", error="source_unavailable")
            return

        schema = await self.route("get_device_tool_schema", device_id=device, tool_name="marvin_show_message")
        self.assertIn("rich_response", schema.structuredContent["input_schema"]["properties"])
        fields = dict(title="Проверка компьютера", source="ChatGPT", content_markdown="**Проверка завершена.**",
                      rich_response=dict(version=1, blocks=[
                          dict(type="metrics", items=[dict(label="Свободно", value=128, unit="ГБ")]),
                          dict(type="status", tone="success", text="Ошибок нет")]))
        for _ in range(2):
            self.assertEqual((await call("show_message", **fields))["delivery"], "stored")
        await call("show_message", error="conflict", **dict(fields, title="Changed"))
        await click(fields["title"])
        await asyncio.to_thread(lambda: find("text", "Ошибок нет", exact=True, package=APP))
        await snapshot("marvin-reply")
        self.assertEqual((await call("get_message_status"))["delivery"], "displayed")
        await click("Все ответы")
        for revision, update in enumerate((
            dict(op="create", title="Отчёт", source="ChatGPT", response=dict(version=1, blocks=[])),
            dict(op="append", blocks=[dict(type="markdown", text="Ожидаем данные")]),
            dict(op="replace", index=0, block=dict(type="markdown", text="Готово")),
            dict(op="finish")), 1):
            value = await call("update_message", "stream", revision=revision, update=update)
            self.assertEqual(value["revision"], revision)
        self.assertEqual((await call("get_stream_status", "stream"))["stream_state"], "complete")
        await click("Настройки ответов", "content-desc")
        await click("30 дней")
        await click("14 дней")
        await click("Готово")
        await click("Модули")
        await click("Приём ответов", "content-desc")
        await wait_for(False)
        await click("Обзор")

    async def modules(self, device, profile, read):
        session = self.app.gateway.devices.sessions[device]
        initial = session.revision

        async def click(text, attribute="text"):
            await asyncio.to_thread(lambda: tap(find(attribute, text, exact=True, package=APP)))

        async def expect(test):
            async with asyncio.timeout(25):
                while not test():
                    await asyncio.sleep(.2)
            self.assertIs(self.app.gateway.devices.sessions[device], session)

        async def snapshot(name):
            await asyncio.sleep(.7)
            data = await asyncio.to_thread(subprocess.check_output,
                ["adb", "-s", "emulator-5582", "exec-out", "screencap", "-p"], timeout=15)
            Path(name + ".png").write_bytes(data)

        tool = "android_ext_sensors_available_sensors"
        self.assertNotIn(tool, session.tools)
        missing = await self.route("get_device_status", device_id=device)
        self.assertEqual(missing.structuredContent["code"], "permission_denied")
        async with asyncio.timeout(30):
            while True:
                result = await self.route("get_device_status", device_id=device, profile_id=profile)
                self.assertFalse(result.isError, result)
                if result.structuredContent["latest"]:
                    self.assertIn("ram", result.structuredContent["latest"])
                    self.assertNotIn("samples", result.structuredContent)
                    break
                await asyncio.sleep(.2)
        await click("Ноутбук")
        await click("Показать как ноутбук")
        await click("Готово")
        await snapshot("marvin-home")
        await asyncio.to_thread(record_dot)
        await click("Dot", "content-desc")
        await snapshot("marvin-reader")
        await asyncio.to_thread(lambda: find("text", "Домашний компьютер", exact=True, package=APP))
        await asyncio.to_thread(lambda: find("text", "12%", exact=True, package=APP))
        await click("Разделы")
        await snapshot("reader-sections")
        await click("Сервер")
        await asyncio.to_thread(lambda: find("text", "Сервер на связи", exact=True, package=APP))
        await snapshot("marvin-server-reader")
        await click("Мой дом")
        await click("Это устройство")
        await asyncio.to_thread(lambda: find("text", "За 7 дней", exact=True, package=APP))
        await snapshot("marvin-measurements")
        await click("Готово")
        await click("Настройки")
        await click("Персонаж")
        await click("Кода")
        await asyncio.to_thread(lambda: find("content-desc", "Анимация · Кода", exact=True, package=APP))
        await snapshot("marvin-picker")
        await click("Далее")
        await asyncio.to_thread(lambda: find("text", "1 / 78", exact=True, package=APP))
        await click("Готово")
        await click("Обзор")
        await click("Кода", "content-desc")
        await snapshot("marvin-pet")
        await snapshot("marvin-pet-next")
        await asyncio.to_thread(check_pet_tablet)
        await click("Брифинг Dot")
        await click("Мой дом")
        await click("Настройки")
        await click("Персонаж")
        await click("Dot")
        await click("Готово")
        await click("Модули")
        await click("Доступ к системе", "content-desc")
        await expect(lambda: len(session.tools) == 2 and session.revision != initial)
        hidden = await self.route("get_device_status", device_id=device, profile_id=profile)
        self.assertIsNone(hidden.structuredContent["latest"])
        stale = await self.route("call_device_tool", device_id=device, tool_name="android_get_battery",
                                 expected_revision=initial, arguments={})
        self.assertTrue(stale.isError)
        await click("Доступ к системе", "content-desc")
        await expect(lambda: session.revision == initial)
        await click("Обмен файлами", "content-desc")
        await expect(lambda: not session.files)
        await click("Обмен файлами", "content-desc")
        await expect(lambda: session.files)
        await click("Приложения")
        await asyncio.to_thread(lambda: find("text", "Настроить статистику", exact=True, package=APP))
        await snapshot("marvin-apps")
        await click("К модулям")
        await click("Датчики")
        self.assertNotIn(tool, session.tools)
        await click("Подключить")
        await expect(lambda: tool in session.tools)
        sensors = await read(tool)
        self.assertIsInstance(sensors["gyroscope"], bool)
        await snapshot("android-modules")
        await click("Расширение Датчики", "content-desc")
        await expect(lambda: tool not in session.tools)
        await click("Датчики")
        await click("Подключить")
        await expect(lambda: tool in session.tools)
        await asyncio.to_thread(adb, "uninstall", "dev.marvin.sensors.debug")
        await expect(lambda: tool not in session.tools)
        await click("Настройки")
        await snapshot("marvin-settings")
        await click("Сменить на COVAS")
        await snapshot("covas-settings")
        await click("Обзор")
        await snapshot("covas-home")
        await click("Брифинг Dot")
        await snapshot("covas-reader")
        await asyncio.to_thread(lambda: find("text", "Домашний компьютер", exact=True, package=APP))
        await click("Разделы")
        await snapshot("covas-sections")
        await click("Система")
        await click("Все значения")
        await asyncio.to_thread(lambda: find("text", "Скрыть значения", exact=True, package=APP))
        await snapshot("covas-values")
        # A real tap and signed Android poll, with an isolated receiver and no live Windows peer.
        from marvin.core.receiver import Subscription
        watch = self.app.gateway.devices.watch
        self.core.set_policy("server_read", "always")
        watch.configure(dict(units=[], devices={}, share={}, resources=True, n8n=False, zone="UTC"))
        channel = watch.briefings
        channel.configure(profile, "09:00")
        channel.profiles[profile]["manual"] = True
        sent = []

        def accept(sub, body, event_id, check):
            check()
            sent.append(body)
            return 200, b""

        channel.sender = accept
        channel.sub = Subscription("lab", "https://example.org/lab", b"x"*32,
                                   channel.permission_generation(), None)
        await click("Мой дом")
        await click("Брифинг Dot")
        await click("Обновить")
        await expect(lambda: len(sent) == 1)
        self.assertEqual(sent[0]["data"]["profile_id"], profile)
        await asyncio.to_thread(lambda: find("text", "Dot готовит выпуск…", exact=True, package=APP))
        await snapshot("covas-dot-refresh")
        await click("Мой дом")
        channel.configure(profile, None)
        watch.configure()
        await asyncio.to_thread(check_tablet)
        await asyncio.to_thread(adb, "shell", "wm", "size", "900x1980")
        try:
            await asyncio.to_thread(lambda: find("text", "Мой дом", exact=True, package=APP))
            await snapshot("covas-narrow")
        finally:
            await asyncio.to_thread(adb, "shell", "wm", "size", "reset")

    async def applications(self, device, profile):
        devices = self.app.gateway.devices
        listing = "android_list_apps"
        info = "android_get_app_info"
        stats = "android_get_usage_stats"

        async def click(text, attribute="text"):
            await asyncio.to_thread(lambda: tap(find(attribute, text, exact=True, package=APP)))

        async def catalogue(enabled):
            async with asyncio.timeout(30):
                while True:
                    session = devices.sessions.get(device)
                    if session and session.receiver and set(session.tools) & {listing, info, stats} == enabled:
                        return session.revision
                    await asyncio.sleep(.2)

        async def call(tool, revision, error=None, **args):
            result = await self.route("call_device_tool", device_id=device, tool_name=tool,
                                      expected_revision=revision, arguments={"profile_id": profile, **args})
            self.assertEqual(result.isError, bool(error), result.structuredContent)
            if error:
                self.assertEqual(result.structuredContent["code"], error)
            return result.structuredContent

        await catalogue(set())
        await click("Модули")
        await click("Приложения")
        await click("Список и версии", "content-desc")
        basic = await catalogue({listing, info})
        schema = await self.route("get_device_tool_schema", device_id=device, tool_name=info)
        self.assertIn("package_name", schema.structuredContent["input_schema"]["required"])
        await call(listing, basic, "permission_denied", profile_id="other")
        await call(listing, basic, "invalid_argument", query=1)
        await call(info, basic, "invalid_argument")
        await call(info, basic, "source_unavailable", package_name="invisible.package")
        apps = await call(listing, basic, query=APP)
        marvin = next(row for row in apps["apps"] if row["package_name"] == APP)
        self.assertNotIn("foreground_ms", marvin)
        self.assertEqual((await call(info, basic, package_name=APP))["version_code"], marvin["version_code"])
        self.assertEqual((await call(listing, basic, query=APP, after_package=APP))["apps"], [])
        await click("К модулям")
        # Only the disposable lab emulator gets the special Android access.
        await asyncio.to_thread(adb, "shell", "appops", "set", APP, "GET_USAGE_STATS", "allow")
        try:
            await click("Приложения")
            await asyncio.to_thread(lambda: find("text", "Сегодня", exact=True, package=APP))
            await catalogue({listing, info})
            await click("Время по приложениям", "content-desc")
            full = await catalogue({listing, info, stats})
            await call(stats, full, "invalid_argument", period="all")
            await call(stats, full, "invalid_argument", hidden=True)
            data = await call(stats, full, period="week", package_name=APP)
            self.assertTrue(data["approximate"])
            self.assertEqual([row["package_name"] for row in data["apps"]], [APP])
            self.assertGreater(data["apps"][0]["foreground_ms"], 0)
            await click("7 дней")
            await asyncio.sleep(.8)
            image = await asyncio.to_thread(subprocess.check_output,
                ["adb", "-s", "emulator-5582", "exec-out", "screencap", "-p"], timeout=15)
            Path("covas-apps.png").write_bytes(image)
            await click("Marvin")
            await asyncio.to_thread(lambda: find("text", f"Сборка · {marvin['version_code']}", exact=True, package=APP))
            await click("Готово")
            await click("Время по приложениям", "content-desc")
            basic = await catalogue({listing, info})
            await call(stats, full, "stale_revision")
            self.assertEqual((await call(info, basic, package_name=APP))["package_name"], APP)
            await click("Время по приложениям", "content-desc")
            await catalogue({listing, info, stats})
            await click("К модулям")
        finally:
            await asyncio.to_thread(adb, "shell", "appops", "set", APP, "GET_USAGE_STATS", "default")
        await catalogue({listing, info})

    async def controls(self, device, profile, *, lab_only=False):
        devices = self.app.gateway.devices
        volume = "android_set_volume"
        launch = "android_launch_app"

        async def click(text, attribute="text"):
            await asyncio.to_thread(lambda: tap(find(attribute, text, exact=True, package=APP)))

        async def snapshot(name):
            await asyncio.sleep(.6)
            data = await asyncio.to_thread(subprocess.check_output,
                ["adb", "-s", "emulator-5582", "exec-out", "screencap", "-p"], timeout=15)
            Path(name + ".png").write_bytes(data)

        async def call(tool, operation=None, error=None, **args):
            async with asyncio.timeout(30):
                while True:
                    session = devices.sessions.get(device)
                    if session and session.receiver and tool in session.tools:
                        break
                    await asyncio.sleep(.2)
            if operation is not None:
                args["operation_id"] = operation
            result = await self.route("call_device_tool", device_id=device, tool_name=tool,
                                      expected_revision=session.revision, arguments={"profile_id": profile, **args})
            self.assertEqual(result.isError, bool(error), result.structuredContent)
            if error:
                self.assertEqual(result.structuredContent["code"], error)
            if tool == "android_collect_share":
                images = [item for item in result.content if item.type == "image"]
                if result.structuredContent.get("kind") == "image":
                    image, = images
                    self.assertEqual(image.mimeType, "image/jpeg")
                    self.assertTrue(base64.b64decode(image.data, validate=True).startswith(b"\xff\xd8"))
                    self.assertNotIn("_jpeg", result.structuredContent)
                    self.assertNotIn(image.data, str(result.structuredContent))
                else:
                    self.assertFalse(images)
            return result.structuredContent

        async def expect(operation, status):
            async with asyncio.timeout(30):
                while True:
                    data = await call("operations_get", operation)
                    if data["status"] != "approved":
                        self.assertEqual(data["status"], status, data)
                        return data
                    await asyncio.sleep(.5)

        self.assertNotIn(volume, devices.sessions[device].tools)
        if lab_only:
            await click("Модули")
        await click("Управление")
        await click("Команды ChatGPT", "content-desc")
        if lab_only:
            await self.podcasts(device, click, call, snapshot)
            await click("Управление")
            await click("Команды ChatGPT", "content-desc")
            await click("Готово")
            return
        await snapshot("covas-control")
        lab, settings = "dev.marvin.lab", "com.android.settings"
        inspect, run, link = "android_get_app_actions", "android_run_app_action", "android_open_url"
        query = dict(package_name=lab, action="search", query="Марс и Луна")
        url = dict(package_name=lab, url="https://example.org/demo")
        first = await call(inspect, **url)
        self.assertIn("search", first["actions"])
        self.assertFalse(first["selected"])
        self.assertTrue(first["handles_url"])
        await call(inspect, error="permission_denied", package_name=lab, profile_id="wrong")
        await call(run, "unsafe-01", "invalid_argument", **query, component="arbitrary")
        await call(run, "unsafe-02", "invalid_argument", package_name=lab, action="send", query="x")
        await call(link, "unsafe-03", "invalid_argument", package_name=lab, url="intent://ignored")
        await call(link, "unsafe-04", "source_unavailable", package_name=lab, url="https://different.example.org/")
        await call("android_open_settings", "unsafe-05", "invalid_argument", section="permissions")
        await click("Выбрать приложения")

        async def choose(pkg):
            await asyncio.to_thread(lambda: tap(find("class", "android.widget.EditText", package=APP)))
            await asyncio.to_thread(adb, "shell", "input", "text", pkg)
            await asyncio.to_thread(lambda: find("text", pkg, exact=True, package=APP))
            # A hardware keyboard may leave the IME hidden. Back would dismiss the picker itself.
            ime = await asyncio.to_thread(adb, "shell", "dumpsys", "input_method")
            if "mInputShown=true" in ime:
                await asyncio.to_thread(adb, "shell", "input", "keyevent", "KEYCODE_BACK")
            await click("Приложение " + pkg, "content-desc")
            await asyncio.to_thread(lambda: find("text", "Выбрано · " + ("1" if pkg == lab else "2"),
                                                exact=True, package=APP))

        await choose(lab)
        await snapshot("covas-choose-apps")
        await click("Сохранить")
        await click("Приложения сессии · 1")
        await choose(settings)
        await click("Сохранить")
        await asyncio.to_thread(lambda: find("text", "Приложения сессии · 2", exact=True, package=APP))
        await click("Готово")
        self.assertTrue((await call(inspect, **url))["selected"])
        self.assertEqual((await call(run, "query-001", **query))["status"], "awaiting_approval")
        await asyncio.to_thread(lambda: find("text", query["query"], exact=True, package=APP))
        await snapshot("covas-app-request")
        await click("Отклонить")
        await expect("query-001", "denied")
        # COVAS theme. No real editor or message is involved.
        await call("android_compose_message", "sms-test", text="Тестовый черновик")
        await asyncio.to_thread(lambda: find("text", "Тестовый черновик", exact=True, package=APP))
        await click("Отклонить")
        await expect("sms-test", "denied")
        self.assertEqual((await call(run, "query-001", **query))["status"], "denied")
        await call(run, "query-001", "invalid_argument", **dict(query, query="other"))
        self.assertEqual((await call(link, "link-0001", **url))["status"], "awaiting_approval")
        await click("Разрешить один раз")
        await expect("link-0001", "submitted")
        await asyncio.to_thread(lambda: find("text", "Пример ссылки", exact=True, package=lab))
        await asyncio.to_thread(open_app)
        await call(volume, "invalid-1", "invalid_argument", percent=101)
        await call(volume, "invalid-2", "invalid_argument", percent=True)
        await call(volume, "invalid-3", "permission_denied", percent=20, profile_id="wrong")
        await call(launch, "invalid-4", "invalid_argument", package_name=APP, uri="file:///ignored")
        await call(launch, "invalid-5", "source_unavailable", package_name="no.such.package")
        self.assertEqual((await call(volume, "cancel-01", percent=20))["status"], "awaiting_approval")
        self.assertEqual((await call("operations_cancel", "cancel-01"))["status"], "cancelled")
        await click("Настройки")
        await click("Сменить на MARVIN")
        await click("Обзор")
        self.assertEqual((await call(volume, "single-01", percent=20))["status"], "awaiting_approval")
        await asyncio.to_thread(lambda: find("text", "Разрешить один раз", exact=True, package=APP))
        await snapshot("marvin-confirm")
        await click("Разрешить один раз")
        actual = await expect("single-01", "succeeded")
        self.assertLessEqual(abs(actual["actual_percent"] - 20), 8)
        self.assertEqual((await call(volume, "single-01", percent=20))["status"], "succeeded")
        await call(volume, "single-01", "invalid_argument", percent=21)
        self.assertEqual((await call(volume, "session-01", percent=30))["status"], "awaiting_approval")
        await click("Только это действие на 2 часа", "content-desc")
        await click("Начать сессию")
        await expect("session-01", "succeeded")
        self.assertEqual((await call(volume, "session-02", percent=40))["status"], "succeeded")
        self.assertEqual((await call(launch, "reject-01", package_name=APP))["status"], "awaiting_approval")
        await click("Отклонить")
        await expect("reject-01", "denied")
        await click("Остановить")
        self.assertEqual((await call(volume, "stopped-1", percent=20))["status"], "awaiting_approval")
        await click("Отклонить")
        await expect("stopped-1", "denied")
        self.assertEqual(len((await call("operations_list", limit=2))["items"]), 2)
        await click("Модули")
        await click("Управление")
        await click("Разрешить всё на 2 часа")
        self.assertEqual((await call(volume, "all-settings", percent=40))["status"], "succeeded")
        self.assertIn(run, (await call(inspect, **url))["session_actions"])
        self.assertEqual((await call(launch, "other-001", package_name=APP))["status"], "awaiting_approval")
        await click("Отклонить")
        await expect("other-001", "denied")
        self.assertEqual((await call("android_open_settings", "display01", section="display"))["status"], "submitted")
        await asyncio.to_thread(lambda: find("class", "android.", package=settings))
        await asyncio.to_thread(open_app)
        await asyncio.to_thread(adb, "shell", "input", "keyevent", "KEYCODE_HOME")
        await asyncio.sleep(.8)
        self.assertEqual((await call(launch, "settings1", package_name=settings))["status"], "awaiting_foreground")
        await asyncio.to_thread(open_app)
        await click("Открыть")
        await expect("settings1", "submitted")
        await asyncio.to_thread(lambda: find("class", "android.", package=settings))
        await asyncio.to_thread(open_app)
        await click("Остановить")

        # Use the disposable emulator only. A real phone grants this in Settings.
        brightness = "android_set_brightness"
        finder = "android_find_device"
        torch = "android_set_flashlight"
        alarm, timer = "android_set_alarm", "android_set_timer"
        await asyncio.to_thread(adb, "shell", "appops", "set", APP, "WRITE_SETTINGS", "allow")
        try:
            await call(brightness, "light-000", "invalid_argument", automatic=True, percent=20)
            await call(brightness, "light-001", "invalid_argument", percent=0)
            await call(brightness, "light-002", "invalid_argument", automatic=False)
            await call(brightness, "light-003", "invalid_argument", percent="55")
            await call(brightness, "light-004", "invalid_argument", percent=101)
            await call(brightness, "light-005", "invalid_argument")
            self.assertEqual((await call(brightness, "light-006", percent=55))["status"], "awaiting_approval")
            await asyncio.to_thread(lambda: find("text", "Автояркость выключится", package=APP))
            await snapshot("marvin-brightness")
            await click("Только это действие на 2 часа", "content-desc")
            await click("Начать сессию")
            value = await expect("light-006", "succeeded")
            self.assertLessEqual(abs(value["actual_percent"] - 55), 1)
            self.assertEqual((await call(brightness, "light-007", automatic=True))["reason"], "automatic")
            self.assertEqual((await asyncio.to_thread(adb, "shell", "settings", "get", "system",
                                                       "screen_brightness_mode")).strip(), "1")
        finally:
            await asyncio.to_thread(adb, "shell", "appops", "set", APP, "WRITE_SETTINGS", "default")
        async with asyncio.timeout(30):
            while brightness in devices.sessions[device].tools:
                await asyncio.sleep(.2)

        await call(finder, "find-000", "invalid_argument", duration=3600)
        self.assertEqual((await call(finder, "find-001"))["status"], "awaiting_approval")
        await click("Отклонить")
        await expect("find-001", "denied")
        await click("Модули")
        await click("Управление")
        await click("Разрешить поиск", "content-desc")
        await snapshot("marvin-finder")
        await click("Готово")
        data = await call(finder, "find-002")
        self.assertEqual(data["status"], "succeeded", data)
        self.assertTrue(data["ringing"])
        self.assertEqual((await call(finder, "find-002"))["status"], "succeeded")
        self.assertEqual((await call("operations_cancel", "find-002"))["reason"], "playback_stopped")
        self.assertFalse((await call("operations_get", "find-002"))["ringing"])
        await click("Управление")
        await click("Разрешить поиск", "content-desc")
        await click("Готово")
        self.assertEqual((await call(finder, "find-003"))["status"], "awaiting_approval")
        await call("operations_cancel", "find-003")

        capabilities = devices.sessions[device].tools
        if torch in capabilities:
            await call(torch, "torch-001", "invalid_argument", enabled=1)
            self.assertEqual((await call(torch, "torch-002", enabled=False))["status"], "awaiting_approval")
            await call("operations_cancel", "torch-002")
        if alarm in capabilities:
            await call(alarm, "clock-001", "invalid_argument", hour=24, minute=0)
            await call(alarm, "clock-002", "invalid_argument", hour=12, minute=60)
            await call(alarm, "clock-003", "invalid_argument", hour=12, minute=0, label="x"*61)
            self.assertEqual((await call(alarm, "clock-004", hour=7, minute=5, label="Утро"))["status"],
                             "awaiting_approval")
            await asyncio.to_thread(lambda: find("text", "Будильник · 07:05", exact=True, package=APP))
            await snapshot("marvin-alarm")
            await click("Отклонить")
            await expect("clock-004", "denied")
        if timer in capabilities:
            await call(timer, "timer-001", "invalid_argument", seconds=86401)
            await call(timer, "timer-002", "invalid_argument", seconds=0)
            self.assertEqual((await call(timer, "timer-003", seconds=3600))["status"], "awaiting_approval")
            await click("Разрешить один раз")
            self.assertEqual((await expect("timer-003", "submitted"))["reason"], "clock_unverified")
            await asyncio.to_thread(open_app)
        self.assertEqual((await call(finder, "all-first"))["status"], "awaiting_approval")
        await asyncio.to_thread(lambda: find("text", "Разрешить всё на 2 часа", exact=True, package=APP))
        await snapshot("marvin-all")
        await click("Разрешить всё на 2 часа")
        await expect("all-first", "succeeded")
        await call("operations_cancel", "all-first")
        self.assertEqual((await call(volume, "all-second", percent=35))["status"], "succeeded")
        await self.personal(call, click, expect)
        await click("Остановить")
        self.assertEqual((await call(volume, "all-ended", percent=40))["status"], "awaiting_approval")
        await call("operations_cancel", "all-ended")
        print("Android lab capabilities", sorted(set(capabilities) & {alarm, timer, torch, finder}))
        await self.navigation(call, click, snapshot, lab, query)

    async def personal(self, call, click, expect):
        # Home APK, while the two-hour all-actions session is active.
        request, collect = "android_request_share", "android_collect_share"
        prepare = "android_prepare_text"
        await call(request, "bad-kind", "invalid_argument", kind="window")
        await call(request, "bad-user", "permission_denied", kind="text", profile_id="wrong")
        await call(prepare, "bad-text", "invalid_argument", text="hidden\u202e")
        await call("android_compose_message", "bad-send", "invalid_argument", text="x", recipient="123")
        await call("android_prepare_calendar_event", "bad-time", "invalid_argument", title="Тест",
                   start="2027-01-01T10:00", end="2027-01-01T11:00Z")
        await call("android_create_note", "note-001", title="Пример", text="План на завтра")
        await asyncio.to_thread(lambda: find("text", "План на завтра", exact=True, package=APP))
        await click("Отклонить")
        await expect("note-001", "denied")
        event = await call("android_prepare_calendar_event", "cal-0001", title="Тест",
                           start="2027-01-01T10:00+03:00", end="2027-01-01T11:00+03:00")
        self.assertEqual(event["status"], "awaiting_approval")
        await click("Отклонить")
        await expect("cal-0001", "denied")

        async def lab_click(label):
            await asyncio.to_thread(lambda: tap(find("text", label, exact=True)))
            # The request notification can also open Marvin. Check which activity
            # received the tap before inspecting a protected preview.
            for _ in range(20):
                tasks = await asyncio.to_thread(adb, "shell", "dumpsys", "activity", "activities")
                foreground = [line for line in tasks.splitlines() if "resumedactivity" in line.lower()]
                if any(APP + "/dev.marvin.app.SelectedText" in line for line in foreground):
                    return
                await asyncio.sleep(.2)
            self.fail(f"Expected SelectedText after {label}. Resumed activities: {foreground}")

        original = await call(request, "share-01", kind="text")
        self.assertEqual(original["status"], "awaiting_approval")
        token = original["collection_token"]
        self.assertEqual(original["check_code"], token[:6].upper())
        self.assertNotIn("collection_token", await call(request, "share-01", kind="text"))
        await call(request, "share-01", "invalid_argument", kind="image")
        await call(prepare, "busy-001", "busy", text="new")
        self.assertNotIn("text", await call(collect, "share-01", collection_token=token))
        await asyncio.to_thread(adb, "shell", "am", "start", "-W", "-n", "dev.marvin.lab/.TextEditor")
        await lab_click("Передать фрагмент")
        await asyncio.to_thread(lambda: find("text", "Сверьте код в чате · " + original["check_code"],
                                             exact=True, package=APP))
        await asyncio.to_thread(lambda: find("text", "Марс", exact=True, package=APP))
        await click("Передать один раз")
        await asyncio.to_thread(lambda: find("text", "Отмена", exact=True))
        receipt = await expect("share-01", "ready")
        self.assertNotIn("text", receipt)
        history = await call("operations_list")
        for private in (token, "Марс", "План на завтра", "collection_token"):
            self.assertNotIn(private, str(history))
        await call(collect, "share-01", "permission_denied", collection_token="a" * 32)
        await call(collect, "share-01", "permission_denied", collection_token=token, profile_id="wrong")
        result = await call(collect, "share-01", collection_token=token)
        self.assertEqual(result["text"], "Марс")
        self.assertTrue(result["untrusted"])
        await call(collect, "share-01", "permission_denied", collection_token=token)
        await expect("share-01", "succeeded")

        revoked = await call(request, "share-02", kind="text")
        await lab_click("Только чтение")
        await click("Передать один раз")
        await asyncio.to_thread(open_app)
        await click("Отозвать")
        await expect("share-02", "cancelled")
        await call(collect, "share-02", "permission_denied", collection_token=revoked["collection_token"])
        await asyncio.to_thread(adb, "shell", "am", "start", "-W", "-n", "dev.marvin.lab/.TextEditor")
        for op, button, output in (("insert-1", "Заменить", "Венера"), ("insert-2", "Вставить после", "МарсВенера")):
            data = await call(prepare, op, text="Венера")
            self.assertEqual(data["status"], "awaiting_approval")
            if op == "insert-1":
                await lab_click("Только чтение")
                await asyncio.to_thread(lambda: find("text", "Вставка доступна только", package=APP))
                await click("Закрыть")
                await expect(op, "awaiting_approval")
            await lab_click("Обработать")
            await click(button)
            await asyncio.to_thread(lambda: find("text", output, exact=True))
            self.assertEqual((await expect(op, "submitted"))["reason"], "editor_unverified")
            await call(prepare, op, "invalid_argument", text="Другой текст")

        await asyncio.to_thread(open_app)
        image = await call(request, "share-03", kind="image")
        with tempfile.TemporaryDirectory() as folder:
            import segno
            sample = Path(folder) / "Sample.png"
            segno.make_qr("Marvin Lab preview").save(str(sample), scale=5)
            await asyncio.to_thread(pick_image, sample, "Выбрать снимок")
        await asyncio.to_thread(lambda: find("text", "JPEG · ", package=APP))
        await expect("share-03", "awaiting_approval")
        await click("Передать один раз")
        await expect("share-03", "ready")
        response = await call(collect, "share-03", collection_token=image["collection_token"])
        self.assertEqual(response["kind"], "image")
        await call(collect, "share-03", "permission_denied", collection_token=image["collection_token"])

    async def navigation(self, call, click, snapshot, lab, query):
        # Only the disposable API 35 CI emulator. Never alter an existing device configuration.
        nav = "android_navigate_app"
        service = APP + "/dev.marvin.app.AppNavigation"
        async def shell(*args):
            return (await asyncio.to_thread(adb, "shell", *args)).strip()

        stride = 1080 * 4

        async def lab_frame():
            raw = await asyncio.to_thread(subprocess.check_output,
                ["adb", "-s", "emulator-5582", "exec-out", "screencap"], timeout=15)
            self.assertIn(len(raw) - stride * 2340, (12, 16))
            return memoryview(raw)[-2340 * stride:]

        async def wait_indicator(x, y):
            # Only on the fixed API 35 fixture. UIAutomator suspends this service.
            # Wait for the opaque badge background under the test button, then tap once.
            # An absent badge or ineffective stop must still fail the test.
            for _ in range(12):
                frame = await lab_frame()
                count = 0
                for row in range(y - 20, y + 20):
                    left = row * stride + (x - 60) * 4
                    count += bytes(frame[left:left + 120 * 4]).count(bytes((20, 28, 38, 255)))
                if count > 2400:
                    return
                await asyncio.sleep(.2)
            self.fail(f"Marvin indicator missing at {x},{y} ({count} matching pixels)")

        async def list_pixels():
            # Compare the centre of this synthetic list, excluding status, navigation and consent UI.
            # The MCP receipt alone does not establish that the screen changed.
            raw = await lab_frame()
            # Exclude the transient scrollbar on the right, which fades after a scroll.
            pixels = memoryview(raw)[-1500 * stride:-500 * stride]
            digest = hashlib.sha256()
            for row in range(0, len(pixels), stride):
                digest.update(pixels[row:row + 500 * 4])
            return digest.digest()

        async def receipt(operation, expected):
            async with asyncio.timeout(12):
                while True:
                    data = await call("operations_get", operation)
                    if data["status"] not in ("approved", "awaiting_approval"):
                        self.assertEqual(data["status"], expected, data)
                        return
                    await asyncio.sleep(.2)

        self.assertIn("1", (await shell("getprop", "ro.kernel.qemu"), await shell("getprop", "ro.boot.qemu")))
        self.assertIn("1080x2340", await shell("wm", "size"))
        key = "enabled_accessibility_services"
        self.assertIn(await shell("settings", "get", "secure", key), ("null", ""))
        previous = await shell("settings", "get", "secure", "accessibility_enabled")
        await click("Модули")
        await click("Управление")
        try:
            await shell("settings", "put", "secure", key, service)
            async with asyncio.timeout(30):
                while not (await call("android_get_app_actions", package_name=lab))["navigation"]:
                    await asyncio.sleep(.2)
            # UIAutomator temporarily suppresses services during a hierarchy dump.
            # Let Android reconnect the service before touching the button.
            start = await asyncio.to_thread(lambda: find("text", "Разрешить всё на 2 часа", exact=True, package=APP))
            await asyncio.sleep(2)
            await asyncio.to_thread(tap, start)
            await asyncio.sleep(1)
            options = await call("android_get_app_actions", package_name=lab)
            self.assertIn(nav, options["session_actions"], options)
            await call(nav, "badstep1", "invalid_argument", package_name=lab, action="tap")
            await call(nav, "badstep2", "permission_denied", package_name=APP, action="back")
            await call(nav, "badstep3", "source_unavailable", package_name=lab, action="home")
            self.assertEqual((await call("android_run_app_action", "query-002", **query))["status"], "submitted")
            await wait_indicator(875, 220)
            await snapshot("marvin-navigation")
            top = await list_pixels()
            args = dict(package_name=lab, action="scroll_down")
            result = await call(nav, "page-001", **args)
            self.assertEqual(result["status"], "submitted", result)
            self.assertEqual((await call(nav, "page-001", **args))["status"], "submitted")
            await call(nav, "page-001", "invalid_argument", **dict(args, action="home"))
            await snapshot("marvin-scrolled")
            self.assertNotEqual(await list_pixels(), top)
            reverse = await call(nav, "page-002", **dict(args, action="scroll_up"))
            self.assertEqual(reverse["status"], "submitted", reverse)
            await snapshot("marvin-reversed")
            self.assertEqual(await list_pixels(), top)
            boundary = await call(nav, "page-top", **dict(args, action="scroll_up"))
            self.assertEqual(boundary["reason"], "scroll_unavailable", boundary)
            self.assertEqual((await call(nav, "page-003", **dict(args, action="home")))["status"], "submitted")
            await asyncio.sleep(1)
            await call(nav, "badstep4", "source_unavailable", **args)
            await shell("am", "start", "-W", "-S", "-n", lab + "/.SearchResults")
            await wait_indicator(875, 220)
            await shell("input", "tap", "875", "220")
            async with asyncio.timeout(8):
                while (await call("android_get_app_actions", package_name=lab))["session_actions"]:
                    await asyncio.sleep(.2)
            before = await list_pixels()
            step = await call(nav, "step-deny", **args)
            self.assertEqual(step["status"], "awaiting_approval", step)
            await wait_indicator(810, 445)
            await snapshot("marvin-one-step")
            await shell("input", "tap", "810", "445")
            await receipt("step-deny", "denied")
            self.assertEqual(await list_pixels(), before)
            step = await call(nav, "step-once", **args)
            self.assertEqual(step["status"], "awaiting_approval", step)
            await wait_indicator(810, 310)
            await shell("input", "tap", "810", "310")
            await receipt("step-once", "submitted")
            await snapshot("marvin-once-scrolled")
            after = await list_pixels()
            self.assertNotEqual(after, before)
            self.assertEqual((await call(nav, "step-once", **args))["status"], "submitted")
            await asyncio.sleep(.6)
            self.assertEqual(await list_pixels(), after)
            self.assertEqual((await call(nav, "step-next", **args))["status"], "awaiting_approval")
            self.assertEqual((await call("operations_cancel", "step-next"))["status"], "cancelled")
            self.assertEqual(await list_pixels(), after)
            back = await call(nav, "step-back", **dict(args, action="back"))
            self.assertEqual(back["status"], "awaiting_approval", back)
            await wait_indicator(810, 310)
            await shell("input", "tap", "810", "310")
            await receipt("step-back", "submitted")
            await asyncio.sleep(1)
            await call(nav, "left-app", "source_unavailable", **args)
        finally:
            await shell("settings", "delete", "secure", key)
            if previous == "null":
                await shell("settings", "delete", "secure", "accessibility_enabled")
            else:
                await shell("settings", "put", "secure", "accessibility_enabled", previous)
            await asyncio.to_thread(open_app)

    async def podcasts(self, device, click, call, snapshot):
        devices = self.app.gateway.devices
        active, tree = "android_get_active_app", "android_get_ui_tree"
        lab = "dev.marvin.lab"

        async def lab_click(text):
            await asyncio.to_thread(lambda: tap(find("text", text, exact=True, package=lab)))

        async def absent():
            async with asyncio.timeout(30):
                while {active, tree} & devices.sessions[device].tools.keys():
                    await asyncio.sleep(.2)

        await absent()
        await click("Открыть стенд")
        await lab_click("Отказаться")
        await absent()
        await click("Управление")
        await click("Открыть стенд")
        await asyncio.to_thread(lambda: find("text", "Показать названия", exact=True, package=lab))
        await snapshot("lab-consent")
        await absent()
        await lab_click("Показать названия")
        self.assertTrue((await call(active, package_name=lab))["active"])
        await call(tree, error="permission_denied", package_name=lab, profile_id="wrong")
        await call(tree, error="invalid_argument", package_name=APP)
        await call(tree, error="invalid_argument", package_name=lab, hidden=True)
        visible = await call(tree, package_name=lab)
        self.assertTrue(visible["screen_id"])
        self.assertEqual([row["text"] for row in visible["elements"]],
                         ["Марс · Следы воды", "Луна · Обратная сторона", "Марс · Посадка ровера"])
        await snapshot("lab-podcasts")
        action, nav = "android_prepare_ui_action", "android_navigate"
        self.assertNotIn(action, devices.sessions[device].tools)
        await lab_click("Остановить")
        await absent()
        await click("Управление")
        await click("Открыть стенд")
        await lab_click("Разрешить просмотр выпусков")

        async def view():
            return await call(tree, package_name=lab)

        first = await view()
        self.assertEqual(first["remaining_steps"], 10)
        before = dict(package_name=lab, screen_id=first["screen_id"])
        await call(action, "wrong-id", "invalid_argument", **before, action="tap", element_id="row-1", x=1)
        self.assertEqual((await call(action, "hidden-1", **before, action="tap", element_id="row-4"))["status"], "denied")
        move = dict(**before, action="scroll_down", element_id="list")
        self.assertEqual((await call(action, "move-001", **move))["status"], "succeeded")
        self.assertEqual((await call(action, "move-001", **move))["status"], "succeeded")
        self.assertEqual((await call(action, "old-view", **move))["reason"], "stale_screen")
        second = await view()
        self.assertEqual(second["remaining_steps"], 9)
        self.assertEqual(second["elements"][0]["element_id"], "row-3")
        self.assertEqual((await call(action, "open-row", package_name=lab, screen_id=second["screen_id"],
                                     action="tap", element_id="row-3"))["status"], "succeeded")
        self.assertEqual((await call("operations_get", "open-row"))["status"], "succeeded")
        details = await view()
        self.assertEqual(len(details["elements"]), 1)
        await snapshot("lab-episode")
        self.assertEqual((await call(nav, "nav-back", package_name=lab, screen_id=details["screen_id"],
                                     action="back"))["status"], "succeeded")
        listing = await view()
        self.assertEqual(listing["remaining_steps"], 7)
        self.assertEqual((await call(nav, "nav-home", package_name=lab, screen_id=listing["screen_id"],
                                     action="home"))["status"], "submitted")
        await absent()
        await asyncio.to_thread(open_app)
        await click("Модули")
        await click("Управление")
        await click("Открыть стенд")
        await lab_click("Разрешить поиск по теме")
        initial = await view()
        prompt = next(x for x in initial["elements"] if x["role"] == "search")
        self.assertEqual(prompt["allowed_text"], "Марс")
        fill = dict(package_name=lab, screen_id=initial["screen_id"], action="set_text", element_id="search")
        await call(action, "search-0", "invalid_argument", **fill)
        await call(action, "search-1", "invalid_argument", **fill, text="x"*61)
        self.assertEqual((await call(action, "other-01", **fill, text="Венера"))["reason"], "outside_plan")
        self.assertEqual((await call(action, "search-2", **fill, text="Марс"))["status"], "succeeded")
        await call(action, "search-2", "invalid_argument", **fill, text="Луна")
        ready = await view()
        self.assertEqual((await call(action, "search-3", package_name=lab, action="tap", element_id="submit",
                                     screen_id=ready["screen_id"]))["status"], "succeeded")
        result = await view()
        self.assertEqual(result["remaining_steps"], 8)
        self.assertEqual([x["text"] for x in result["elements"] if x["role"] == "title"],
                         ["Марс · Следы воды", "Марс · Посадка ровера", "Марс · Пылевые бури"])
        await snapshot("lab-search")
        # A second caller cannot reuse a stale screen or extend the owner's ten steps.
        self.assertEqual((await call(action, "search-4", **fill, text="Марс"))["reason"], "stale_screen")
        for index in range(4):
            self.assertEqual((await call(action, f"result-{index}", package_name=lab, action="tap",
                                         element_id="row-0", screen_id=result["screen_id"]))["status"], "succeeded")
            detail = await view()
            self.assertEqual((await call(nav, f"return-{index}", package_name=lab, action="back",
                                         screen_id=detail["screen_id"]))["status"], "succeeded")
            result = await view()
        self.assertEqual(result["remaining_steps"], 0)
        self.assertEqual((await call(action, "over-limit", package_name=lab, action="tap",
                                     element_id="row-0", screen_id=result["screen_id"]))["reason"], "access_ended")
        await lab_click("Остановить")
        await absent()

    async def test_real_android(self):
        self.rows[1] = self.rows[1].model_copy(update={"label": "Ноутбук"})
        devices = self.app.gateway.devices
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        file, pin = private_link.identity(root, IPv4Address("10.0.2.2"))
        sock = self.enterContext(socket.socket())
        sock.bind(("127.0.0.1", 8769))
        # Host sees 127.0.0.1. The emulator addresses that same socket as 10.0.2.2.
        link = private_link.PrivateLink(devices, IPv4Interface("127.0.0.1/8"), pin, 8769)
        link.host = "10.0.2.2:8769"
        devices.private_link = link
        await self.enterAsyncContext(serve(link, sock, limit_concurrency=48, ssl_certfile=str(file)))
        from marvin.server import household
        pc = self.rows[0]
        credentials = {item.device_id: item.digest for item in self.rows}
        devices.store.run(household.change, 0, credentials, "create", "", "Дом")
        profile, = devices.store.run(household.read).profiles
        devices.store.run(household.change, 1, credentials, "assign", pc.device_id, profile)
        await asyncio.to_thread(check_camera)
        ticket = link.offer(profile)
        url = f"marvin://pair/{link.host}#{pin}/{ticket.server}/{ticket.invitation}/{ticket.code}"
        await asyncio.to_thread(cancel_saved_invite, root, url, pin)
        self.assertTrue(ticket.active)
        self.assertFalse(devices.enrolled())
        await asyncio.to_thread(enter_link, url)
        row, = devices.enrolled()
        self.assertFalse(ticket.active)
        self.assertEqual(row.kind, "phone")

        async def read(tool, old=None):
            async with asyncio.timeout(90):
                while True:
                    session = devices.sessions.get(row.device_id)
                    if session and session is not old and session.active and session.receiver:
                        break
                    await asyncio.sleep(.2)
            result = await self.route("call_device_tool", device_id=row.device_id, tool_name=tool,
                                      expected_revision=session.revision, arguments={})
            self.assertFalse(result.isError, result.structuredContent)
            self.assertGreater(result.structuredContent["observed_at"], 0)
            return result.structuredContent

        status = await read("marvin_get_status")
        self.assertEqual(status["device_id"], row.device_id)
        self.assertEqual(status["status"], "ok")
        tools = (await read("marvin_get_capabilities"))["tools"]
        for name in ("android_get_battery", "android_get_storage", "android_get_system_load",
                     "android_get_network", "android_get_device_info"):
            self.assertIn(name, tools)
            await read(name)
        # Signed Desktop publication, then disconnect it before opening Dot on Android.
        catalogue = [dict(name=name, read=True, grant="read", schema={}, description="Read")
                     for name in (STATUS, "dot_get_latest_briefing", "dot_get_context")]
        args, session = await self.attach(0, catalogue)
        stamp = time.time() - 15
        edition = dict(briefing_id="reader-ci", generated=stamp, valid_until=stamp+3600, cards=[
            dict(category="system", title="Домашний компьютер", text="Загрузка процессора в норме.",
                 provenance="Система", observed=stamp, availability="available", severity="info",
                 rich_response=dict(version=1, blocks=[
                     dict(type="metrics", items=[dict(label="Процессор", value=12, unit="%"),
                                                 dict(label="Память", value=8.4, unit="ГБ")]),
                     dict(type="chart", kind="line", title="Нагрузка за час", unit="%",
                          labels=[f"09:{i:02}" for i in range(0, 60, 5)],
                          series=[dict(name="Процессор", values=[8, 24, 17, 16, 44, 18, None, 25, 29, 15, 19, 12])]),
                     dict(type="progress", label="Занято на диске", value=62),
                     dict(type="comparison", label="Память", before=9.2, after=8.4, unit="ГБ"),
                     dict(type="divider"),
                     dict(type="heading", text="Наблюдения"),
                     dict(type="markdown", text="**Пик** в 09:20. Сейчас всё в норме."),
                     dict(type="table", columns=["Служба", "Состояние"], rows=[["Marvin", "В сети"], ["VPN", None]]),
                     dict(type="code", language="text", text="ok"),
                 ])),
            dict(category="server", title="Сервер на связи", text="Службы работают.",
                 provenance="Marvin Server", observed=stamp, availability="available", severity="info",
                 rich_response=dict(version=1, blocks=[
                     dict(type="status", tone="success", text="Ошибок нет"),
                     dict(type="chart", kind="donut", title="Хранилище", unit="ГБ", labels=["Занято", "Свободно"],
                          series=[dict(name="Системный диск", values=[320, 180])]),
                     dict(type="steps", items=[dict(label="Проверка служб", state="success")]),
                     dict(type="chart", kind="bar", title="Изменения", labels=["Утро", "Вечер"],
                          series=[dict(name="Баланс", values=[-1, 2])]),
                     dict(type="chart", kind="horizontal", title="Сеть", labels=["Приём", "Отдача"],
                          series=[dict(name="Трафик", values=[0, None])]),
                 ]))])
        publication = dict(generation=devices.store.run(household.read).generation, profile_id=profile, edition=edition)
        (await self.post(0, "poll", session, 3, revision=args["expected_revision"], publication=publication)).raise_for_status()
        (await self.post(0, "close", session, 4)).raise_for_status()
        await self.check_tasks(profile)
        await self.inbox(row.device_id, profile)
        await self.modules(row.device_id, profile, read)
        await self.transfer(row.device_id)
        await self.controls(row.device_id, profile, lab_only=True)
        old = devices.sessions[row.device_id]

        # Leave a non-default grant and theme on the paired debug installation.
        async def click(text, attribute="text"):
            await asyncio.to_thread(lambda: tap(find(attribute, text, exact=True, package=APP)))

        await click("Модули")
        await click("Доступ к системе", "content-desc")
        async with asyncio.timeout(25):
            while len(old.tools) != 2:
                await asyncio.sleep(.2)
        installed = await asyncio.to_thread(adb, "install", "-r", "android/app/build/outputs/apk/home/app-home.apk")
        self.assertIn("Success", installed)
        # No launcher, no new invitation. The old server lease can remain fresh for 15 s.
        async with asyncio.timeout(35):
            status = await read("marvin_get_status", old)
        self.assertEqual(status["device_id"], row.device_id)
        self.assertEqual(len(devices.enrolled()), 1)
        self.assertEqual(len(devices.sessions[row.device_id].tools), 2)
        await asyncio.to_thread(open_app)
        await click("Настройки")
        await asyncio.to_thread(lambda: find("text", "Сменить на MARVIN", exact=True, package=APP))
        await click("Модули")
        await click("Доступ к системе", "content-desc")
        async with asyncio.timeout(25):
            while len(devices.sessions[row.device_id].tools) != 7:
                await asyncio.sleep(.2)
        await read("android_get_battery")
        old = devices.sessions[row.device_id]
        await asyncio.to_thread(adb, "shell", "am", "force-stop", APP)
        await asyncio.to_thread(open_app)
        status = await read("marvin_get_status", old)
        self.assertEqual(status["device_id"], row.device_id)
        self.assertEqual(len(devices.enrolled()), 1)
        await self.applications(row.device_id, profile)
        await self.controls(row.device_id, profile)
        await self.inbox(row.device_id, profile, after_update=True)
        self.assertNotIn("android_list_apps", devices.sessions[row.device_id].tools)
        self.assertNotIn("android_set_volume", devices.sessions[row.device_id].tools)
        # A manual stop must survive another package replacement.
        await click("Настройки")
        await asyncio.sleep(.6)
        await asyncio.to_thread(adb, "shell", "input", "swipe", "590", "1670", "590", "600", "380")
        await click("Остановить связь")
        await asyncio.sleep(.8)
        await asyncio.to_thread(adb, "shell", "input", "swipe", "590", "1670", "590", "600", "380")
        await asyncio.to_thread(lambda: find("text", "Возобновить связь", exact=True, package=APP))
        installed = await asyncio.to_thread(adb, "install", "-r", "android/app/build/outputs/apk/home/app-home.apk")
        self.assertIn("Success", installed)
        await asyncio.to_thread(open_app)
        await click("Настройки")
        await asyncio.sleep(.6)
        await asyncio.to_thread(adb, "shell", "input", "swipe", "590", "1670", "590", "600", "380")
        await asyncio.to_thread(lambda: find("text", "Возобновить связь", exact=True, package=APP))
        await asyncio.sleep(16)
        stopped = devices.sessions.get(row.device_id)
        self.assertFalse(stopped and stopped.active and stopped.fresh())
        await click("Возобновить связь")
        self.assertEqual((await read("marvin_get_status", stopped))["device_id"], row.device_id)
        await asyncio.to_thread(adb, "shell", "am", "force-stop", APP)


if __name__ == "__main__":
    unittest.main()
