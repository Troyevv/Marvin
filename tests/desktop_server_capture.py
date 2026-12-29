"""Production settings QML, disposable profile, local synthetic IPC responses."""

from pathlib import Path
import sys
import tempfile
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from PySide6.QtCore import QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from marvin.core.config import Settings
from marvin.core.metadata import Device
from marvin.core.models import now
from marvin.desktop.catalogue import Catalogue, Snapshot
from marvin.mcp.access import LocalAccess
from marvin.ui.panel import RuntimePanel
from control_center_capture import click, visual_item


def capture(output):
    output.mkdir(exist_ok=True, parents=True)
    app = QApplication([])
    server = str(uuid4())
    client = SimpleNamespace(label="Ноутбук", device_id=str(uuid4()))
    paused, release = Event(), Event()
    items = [
        ("system_summary", "Сводка системы", "Загрузка, память и диски Beelink"),
        ("wf_report", "Проверка отчёта", "Возвращает короткую метку и число записей"),
        ("read_logs", "Журналы служб", "Последние события доступных служб"),
        ("wf_shop", "Обновить список покупок", "Для запуска требуется отдельное решение владельца"),
    ]

    def request(_, op, **fields):
        if not op.startswith("server_"):
            return {}
        assert fields["panel_token"] == "a"*64
        if op == "server_transfer":
            assert fields["action"] == "decline" and fields["target"] == "a"*32
            return {"ok": True}
        if op == "server_pair_quick":
            if fields["invite"]:
                assert fields["pin"] == "a"*64 and fields["invite"] == "012345"
                catalogue.join_error = "Код не принят. Проверьте срок приглашения и список устройств на сервере."
            else:
                catalogue.offer = SimpleNamespace(host="192.168.1.25:8769", pin="a"*64)
            catalogue.generation += 1
        if op == "server_pair_begin":
            return dict(id=client.device_id, fingerprint="SHA256:"+"z"*43, request="test")
        if op == "server_pair_inspect":
            assert len(fields["answer"]) == 1200
            return dict(id=server, fingerprint="SHA256:"+"x"*43)
        if op == "server_pair_confirm":
            catalogue.connection = SimpleNamespace(invitation=SimpleNamespace(device_id=server, client=client, link_token=True))
            catalogue.snapshot = Snapshot(device=Device(version=1, device_id=server, instance_id=str(uuid4()),
                                                        label="Beelink", state="connected", observed_at=now()),
                                          etag="test", items=[
                dict(name="marvin_server_" + name, title=title, description=description,
                     effect="read" if i != 3 else "change", permissions=["server_read"], inputs=[])
                for i, (name, title, description) in enumerate(items)])
            catalogue.update("connected")
        if op in ("server_mode", "server_pair_confirm"):
            catalogue.portal = True
            catalogue.connected_mode = op == "server_pair_confirm" or fields["mode"] == "server"
            catalogue.snapshot.profiles = {client.device_id: "Дом"}
            catalogue.snapshot.devices = [
                dict(device_id=client.device_id, label=client.label, profile_id=client.device_id, online=True, tools=27, last_seen=now(),
                     catalogue=[dict(name="marvin_get_status", title="Состояние модулей",
                                     description="Доступность модулей на этом устройстве", inputs=[],
                                     permissions=["read"], effect="read")]),
                dict(device_id=str(uuid4()), label="Рабочий ПК", shared=True, online=True, tools=35, last_seen=now())]
            catalogue.update("connected")
        if op == "server_forget":
            catalogue.clear_pair()
        result = catalogue.view(fields.get("query", ""), fields.get("page", 0), fields.get("device", ""))
        if fields.get("query") == "журналы" and not paused.is_set():
            paused.set()
            assert release.wait(5)
        return result

    def wait(predicate):
        for _ in range(160):
            QTest.qWait(20)
            if predicate():
                return
        raise AssertionError("Panel did not reach expected state")

    def ready():
        wait(lambda: not any(k.startswith("server-") for k in panel.pending))

    def shot(name):
        ready()
        QTest.qWait(270)
        assert window.grabWindow().save(str(output / (name + ".png")))

    def item(name):
        return visual_item(window, "server-" + name)

    def check_modes():
        card = item("mode-card")
        buttons = [item("switch") if catalogue.connection else item("connect")]
        if catalogue.connection:
            assert buttons[0].property("text") == ("Включить резерв" if catalogue.connected_mode else "Вернуться на сервер")
        for button in buttons:
            origin = button.mapToItem(card, QPointF())
            assert button.width() + 1 >= button.implicitWidth(), button.width()
            assert 0 <= origin.x() <= card.width() - button.width() + 1, (origin, card.width(), button.width())
            assert 0 <= origin.y() <= card.height() - button.height() + 1
            left = button.mapToScene(QPointF()).x()
            assert 0 <= left <= window.width() - button.width() + 1, (left, window.width(), button.width())
        print("mode bounds", window.width(), window.devicePixelRatio(), [b.width() for b in buttons], flush=True)

    def press(name):
        target = item(name)
        wait(target.isEnabled)
        assert target.isEnabled(), name
        target.forceActiveFocus()
        QTest.keyClick(window, Qt.Key_Space)
        ready()

    with (tempfile.TemporaryDirectory() as tmp, patch.object(RuntimePanel, "tick", lambda *_: None),
          patch("marvin.ui.panel.ipc.request", request)):
        profile = Path(tmp)
        catalogue = Catalogue(profile)
        access = LocalAccess()
        access.set_grant("read", True)
        panel = RuntimePanel(Mock(), access, profile, Mock(), Mock(), "a"*64)
        panel.timer.stop()
        window = panel.window
        try:
            window.firstOpen()
            window.finishStartup()
            window.resize(1920, 1080)
            panel.snapshot = dict(settings=Settings().model_dump(), onboarding={}, modules=[], server_generation=0)
            panel.changed.emit()
            window.go("settings", "", 0)
            shot("unpaired")
            check_modes()
            panel.snapshot["settings"] = Settings(tunnel_id="tunnel_" + "1"*32, connect_at_start=True).model_dump()
            panel.changed.emit()
            press("connect")
            item("label").setProperty("text", client.label)
            window.resize(1150, 830)
            for theme in ("marvin", "covas"):
                panel.preference("assistant", theme)
                shot(theme + "-invite")
                press("discover")
                item("code").setProperty("text", "012345")
                shot(theme + "-code")
                press("join-code")
                assert not item("code").property("text")
                window.resize(470, 350)
                item("label").forceActiveFocus()
                shot(theme + "-code-minimum")
                window.resize(1150, 830)
            window.resize(1920, 1080)
            press("begin")
            panel.preference("assistant", "covas")
            shot("pair")
            item("address").setProperty("text", "192.168.1.25")
            app.clipboard().setText("abc"*400)
            # Windows delivers the clipboard change to QML via its event loop.
            wait(lambda: item("paste").isEnabled())
            press("paste")
            press("inspect")
            shot("verify")
            item("fingerprint").setProperty("text", "SHA256:"+"x"*43)
            press("confirm")
            panel.preference("assistant", "marvin")
            assert catalogue.connected_mode
            panel.snapshot.update(server_connected=True, server_state="connected",
                                  tunnel={"phase": "connecting", "channel": "connecting"})
            panel.changed.emit()
            window.resize(1330, 980)
            for theme in ("marvin", "covas"):
                panel.preference("assistant", theme)
                shot(theme + "-connected")
                assert item("portal").isVisible() and item("portal").isEnabled()
                panel.server_files = dict(enabled=True, peers=[
                    dict(id="1", kind="phone", label="Galaxy S25 Ultra", owner="Александр"),
                    dict(id="2", kind="tablet", label="Galaxy Tab S11", owner="Анна")])
                panel.serverFilesChanged.emit()
                QTest.qWait(180)
                with patch("marvin.ui.panel.QFileDialog.getOpenFileName", return_value=("Фото.jpg", "")) as chooser:
                    click(window, "fileTransfer")
                chooser.assert_called_once()
                shot(theme + "-file-send")
                click(window, "fileConfirm")
                panel.server_files = dict(enabled=True, incoming=dict(
                    id="a"*32, label="Galaxy S25 Ultra", owner="Александр", name="Фото.jpg", size=2345678))
                panel.serverFilesChanged.emit()
                shot(theme + "-file-receive")
                assert visual_item(window, "fileConfirm").property("text") == "Принять"
                click(window, "fileDecline")
                panel.server_files = {}
                panel.serverFilesChanged.emit()
                indicator = visual_item(window, "activeConnectionStatus")
                assert indicator.property("text") == "Подключён"
                for state, label in (("offline", "Нет связи"), ("reconnecting", "Повторная попытка"),
                                     ("degraded", "Ограничено"), ("connected", "Подключён")):
                    panel.snapshot["server_state"] = state
                    panel.changed.emit()
                    wait(lambda: indicator.property("text") == label)
                assert item("this-device").property("text") == "Это устройство"
                assert item("profile").property("displayText") == "Мои · Дом"
                item("profile").activated.emit(1)
                QTest.qWait(120)
                assert item("profile").property("displayText") == "Общие устройства"
                shot(theme + "-shared")
                item("profile").activated.emit(2)
                QTest.qWait(120)
                check_modes()
                window.resize(470, 350)
                QTest.qWait(240)
                click(window, "server-switch")
                ready()
                assert not catalogue.connected_mode
                check_modes()
                click(window, "server-switch")
                ready()
                assert catalogue.connected_mode
                shot(theme + "-minimum")
                check_modes()
                window.resize(1330, 980)
                QTest.qWait(240)
            panel.preference("assistant", "marvin")
            press("catalogue-" + client.device_id)
            shot("device-tools")
            press("catalogue-back")
            catalogue.update("offline", "network")
            panel.snapshot.update(server_generation=catalogue.generation, server_state="offline")
            panel.changed.emit()
            wait(lambda: item("state").property("text") == "Нет связи")
            press("switch")
            assert not catalogue.connected_mode
            panel.snapshot.update(server_connected=False, server_generation=catalogue.generation, server_state="connected")
            panel.changed.emit()
            for theme in ("marvin", "covas"):
                panel.preference("assistant", theme)
                shot(theme + "-backup")
                check_modes()
            press("switch")
            assert catalogue.connected_mode
            press("switch")
            assert not catalogue.connected_mode
            press("browse")
            shot("connected")
            assert visual_item(window, "activeConnectionStatus").property("text") == "Подключение…"
            assert item("state").property("text") == "Подключён"
            item("search").setProperty("text", "журналы")
            wait(paused.is_set)
            catalogue.update("offline", "network")
            catalogue.retry_delay = 8
            panel.snapshot["server_generation"] = catalogue.generation
            panel.changed.emit()
            release.set()
            wait(lambda: item("state").property("text") == "Нет связи")
            assert "8 с." in item("notice").property("text")
            shot("offline-search")
            item("search").setProperty("text", "")
            QTest.qWait(220)
            panel.preference("assistant", "covas")
            shot("offline")
            window.resize(470, 350)
            QTest.qWait(240)
            for theme in ("marvin", "covas"):
                panel.preference("assistant", theme)
                click(window, "server-search")
                QTest.qWait(150)
                assert item("search").width() <= window.width()
                shot(theme + "-narrow")
            window.resize(1400, 1080)
            QTest.qWait(240)
            press("settings-toggle")
            QTest.qWait(240)
            press("remove")
            shot("remove")
            press("forget")
            shot("forgot")
            assert item("connect").isEnabled()
        finally:
            release.set()
            panel.close()


if __name__ == "__main__":
    capture(Path(sys.argv[1]))
