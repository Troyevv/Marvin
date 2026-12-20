"""Production control center and Steam projections with synthetic, isolated inputs."""

import asyncio
import os
import sys
import tempfile
import time
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QFontMetrics,
    QImage,
    QLinearGradient,
    QPainter,
)
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from test_steam import SteamTests, activity, fx, news_item, store_item

from marvin.core.ipc import SteamRequest
from marvin.mcp.access import LocalAccess
from marvin.steam import sources, sync
from marvin.ui.panel import RuntimePanel


def wait(ms):
    end = time.monotonic() + ms / 1000
    while time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.005)


def art(url):
    image = QImage(640, 300, QImage.Format_RGB32)
    painter = QPainter(image)
    blue = "/620/" in url
    sky = QLinearGradient(0, 0, 640, 300)
    sky.setColorAt(0, QColor("#031326"))
    sky.setColorAt(1, QColor("#387c9c" if blue else "#874e48"))
    painter.fillRect(image.rect(), sky)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor("#97dbef" if blue else "#f9bf83"))
    painter.drawEllipse(388, 38, 220, 220)
    painter.setBrush(QColor("#102134"))
    painter.drawEllipse(355, 47, 240, 235)
    for i in range(85):
        painter.setBrush(QColor("#93b5cf"))
        painter.drawEllipse(i * 171 % 640, i * i * 71 % 300, 2, 2)
    painter.end()
    return image


def seed(case):
    now = case.now
    case.c = case.service.connection = case.c.model_copy(
        update={
            "profile": case.c.profile.model_copy(
                update={"fx": fx.Preferences(mode="auto")}
            )
        }
    )
    games = []
    for i, name in enumerate(
        [
            "Орбита Эхо",
            "Северный предел",
            "Глубина 17",
            "Край прилива",
            "Пепельный маяк",
            "Граница сумерек",
            "Очень длинное название с дополнительными главами и полным изданием",
        ]
    ):
        app = 620 + i
        games.append(
            dict(
                appid=app,
                name=name,
                playtime_forever=2541 - i * 300,
                rtime_last_played=now - i * 7200,
            )
        )
    case.apply(
        "library",
        {"response": {"game_count": len(games), "games": games}},
        delta=-10 * 86400,
    )
    case.apply(
        "wishlist",
        {"response": {"items": [{"appid": g["appid"]} for g in games[:5]]}},
        delta=-10 * 86400,
    )
    for g in games:
        app = g["appid"]
        for offset, pct in [(-8 * 86400, 0), (-1200, 20), (0, 20)]:
            if app == 624:
                if offset:
                    continue
                pct = 0
            raw = store_item(507200 if pct else 634000, pct)["620"]
            raw["data"].update(
                steam_appid=app,
                name=g["name"],
                genres=[dict(id="1", description="Приключения")],
                categories=[
                    dict(id=j + 1, description=label)
                    for j, label in enumerate([
                        "Для одного игрока", "Достижения Steam", "Контроллер",
                        "Кооператив", "Субтитры", "Облако Steam", "Субтитры", "#category_key"
                    ])
                ],
                header_image=f"https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/{app}/header.jpg",
            )
            case.apply("store", {str(app): raw}, app, offset)
    case.apply("library", {"response": {"game_count": len(games), "games": games}})
    case.apply(
        "wishlist", {"response": {"items": [{"appid": g["appid"]} for g in games[:5]]}}
    )
    case.apply("fx", (now - 86400, 1, "5.66"))
    case.apply(
        "schema",
        {
            "game": {
                "availableGameStats": {
                    "achievements": [
                        dict(
                            name=str(i),
                            displayName="Первая экспедиция"
                            if not i
                            else f"Новый маршрут {i}",
                        )
                        for i in range(20)
                    ]
                }
            }
        },
        620,
    )
    case.apply(
        "progress",
        {
            "playerstats": {
                "steamID": case.c.profile.steam_id,
                "success": True,
                "achievements": [
                    dict(apiname=str(i), achieved=int(i < 9), unlocktime=now - 220)
                    for i in range(20)
                ],
            }
        },
        620,
    )
    items = [
        news_item(str(200 + i), now - i * 200)
        | dict(
            title=t,
            contents="Новые маршруты, награды экспедиции и обновление навигации.",
        )
        for i, t in enumerate(
            ["Сезон «Полярная ночь»", "Обновление 1.6.2", "Открыт набор в экспедицию"]
        )
    ]
    case.apply("news", {"appnews": {"appid": 620, "count": 3, "newsitems": items}}, 620)
    for i in range(6, -1, -1):
        last = now - 86400 * i
        for j in range(1 + (i % 3 + 1) * 48):
            case.db.run(
                activity.sample,
                case.c,
                case.service.device,
                last - (i % 3 + 1) * 240 + j * 5,
                {620, 621},
                {620: [str(i)]},
                bool(j),
            )
        if i:
            case.db.run(
                activity.sample,
                case.c,
                case.service.device,
                last + 5,
                {620, 621},
                {},
                True,
            )


def settle(panel):
    def pending():
        return any(key.startswith("steam-") for key in panel.pending)

    wait(170)
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        if pending():
            wait(30)
            continue
        # Qt can start a refresh during the final frame wait. Recheck within
        # the original budget, including requests chained by the first reply.
        wait(100)
        if not pending():
            return
    raise AssertionError(f"Steam panel did not settle: {list(panel.pending)}")


def capture(folder, theme):
    case = SteamTests()
    try:
        capture_pages(folder, theme, case)
    finally:
        # asyncSetUp registers service.stop, both stores and the temp directory.
        # Keep the cleanup runner out of the Qt lifecycle, even on failure.
        case._setupAsyncioRunner()
        try:
            cleaned = case.doCleanups()
            assert cleaned
        finally:
            case._tearDownAsyncioRunner()


def capture_pages(folder, theme, case):
    app = QApplication.instance() or QApplication([])
    print("platform", app.platformName(), flush=True)
    # The offscreen plugin does not enumerate Windows system fonts.
    if sys.platform == "win32" and app.platformName() == "offscreen":
        fonts = Path(os.environ["WINDIR"]) / "Fonts"
        for name in ("segoeui", "seguisb", "segoeuib", "seguisym"):
            path = fonts / f"{name}.ttf"
            font_id = QFontDatabase.addApplicationFont(str(path))
            assert font_id >= 0, name
        app.setFont(QFont("Segoe UI", 9))
    family = "Segoe UI" if sys.platform == "win32" else "Liberation Sans"
    metrics = QFontMetrics(QFont(family, 9))
    for char in "Библиотека Steam 123":
        assert metrics.inFontUcs4(ord(char)), (family, char)
    folder.mkdir(exist_ok=True, parents=True)
    asyncio.run(case.asyncSetUp())
    seed(case)
    mutations = []
    batch_checks = []
    kind = "deal"

    def request(profile, op, **args):
        if op == "dot_panel" and args.get("action") == "findings":
            return {
                "items": [
                    dict(
                        id="sample",
                        source="steam",
                        kind=kind,
                        state="new",
                        observed_at=case.now,
                        title="Орбита Эхо подешевела",
                        summary="В игре появились новые маршруты. Витрина Казахстана показывает скидку.",
                        app_id=620,
                        report_message_id="sample",
                    )
                ]
            }
        if op != "steam":
            return {}
        cmd = SteamRequest(op=op, **args)
        if cmd.action == "detect":
            return {"steam_id": None}
        if cmd.action in ("connect", "disconnect", "sync", "key", "clear", "fx"):
            mutations.append(cmd.action)
        if cmd.action == "sync":
            if cmd.options.get("foreground") is True:
                return {"state": "succeeded"}
            if cmd.target == "populate":
                batch_checks.clear()
                return {"job_id": "populate"}
            return {"job_id": "synthetic"}
        if cmd.action == "job":
            if cmd.target == "populate":
                batch_checks.append(True)
                running = len(batch_checks) == 1
                report = dict(processed=4 if running else 6, total=6, remaining=2 if running else 0,
                              failed=1, deferred=0, issues={"store": 1})
                return dict(job_id="populate", state="running" if running else "succeeded", population=report)
            assert cmd.target == "synthetic"
            return {"state": "succeeded"}
        return asyncio.run(case.service.command(cmd))

    with ExitStack() as stack:
        tmp = stack.enter_context(tempfile.TemporaryDirectory())
        panel_calls = stack.enter_context(
            patch("marvin.core.ipc.request", side_effect=request)
        )
        stack.enter_context(patch("marvin.ui.steam.cover_image", side_effect=art))
        stack.enter_context(patch.object(RuntimePanel, "tick"))

        async def configure(new, clear=False):
            case.service.connection = new

        stack.enter_context(
            patch.object(case.service, "configure", side_effect=configure)
        )
        access = LocalAccess()
        access.module("steam", True)
        panel = RuntimePanel(Mock(), access, Path(tmp), Mock(), Mock(), "a" * 64)
        from control_center_capture import close_panel, loaded_page
        stack.callback(close_panel, panel)
        panel.timer.stop()
        panel.request = Mock()
        panel.preference("animations", False)
        panel.preference("assistant", theme)
        assert panel.prefs.assistant == theme, "Requested theme was not applied"
        panel.snapshot = {
            "pid": 1,
            "modules": [
                {"name": "steam", "title": "Steam", "state": "running"},
                {"name": "dot", "title": "Dot", "state": "running"},
            ],
        }
        panel.dot_data = {
            "initiative": {
                "policy": {"sources": ["steam"]},
                "subscription": {"subscribed": True},
            }
        }
        panel.changed.emit()
        panel.dotChanged.emit()
        window = panel.window
        window.resize(1300, 940)
        window.show()
        wait(280)
        start = time.monotonic()
        cpu = time.process_time()
        window.go("modules", "steam", 0)

        def find(name):
            def visit(item):
                if item.objectName() == name and item.isVisible():
                    return item
                for child in item.childItems():
                    result = visit(child)
                    if result is not None:
                        return result

            item = visit(window.contentItem())
            assert item is not None, name
            return item

        page = loaded_page(window, "SteamPage.qml", "steamPage")

        def press(name):
            button = find(name)
            assert button.isEnabled(), name
            button.forceActiveFocus()
            QTest.keyClick(window, Qt.Key_Space)
            wait(100)

        def snap(name):
            settle(panel)
            shot = window.grabWindow()
            if large:
                assert window.width() == w and window.height() == h
                assert (shot.width(), shot.height()) == (1920, 1080)
            assert not shot.isNull()
            if "--capture" in sys.argv:
                assert shot.save(str(folder / f"{theme}-{name}.png"))
            assert page.width() <= w and not page.property("warning"), (
                name,
                page.property("notice"),
            )
            print(
                name,
                shot.width(),
                shot.height(),
                round(page.width()),
                round(page.height()),
                page.property("notice"),
                flush=True,
            )

        large = "--large" in sys.argv
        sizes = (
            [("large-", 1920, 1080)]
            if large
            else [("", 1920, 1080), ("compact-", 470, 350)]
        )
        if large and window.devicePixelRatio() > 1:
            scale = window.devicePixelRatio()
            sizes = [(f"dpi{round(scale * 100)}-", round(1920 / scale), round(1080 / scale))]
        for label, w, h in sizes:
            window.resize(w, h)
            wait(180)
            for i, name in enumerate(
                [
                    "Overview",
                    "Library",
                    "Wishlist",
                    "Sessions",
                    "News",
                    "Findings",
                    "Settings",
                ]
            ):
                page.go(i)
                snap(label + name)
                find("steam" + name)
                if i == 0:
                    assert page.property("connected")
                    if w == 470:
                        find("steamStoreSync").forceActiveFocus()
                        wait(90)
                        viewport = find("pageScroll")
                        action = window.activeFocusItem()
                        y = action.mapToItem(viewport, 0, 0).y()
                        assert 0 <= y <= viewport.height() - action.height() + 1
                        snap(label + "OverviewPriceAction")
                        page.scrollTop(0)
                if i == 1:
                    query = find("steamSearch")
                    if w == 470:
                        viewport = find("pageScroll")
                        query.forceActiveFocus()
                        for _ in range(6):
                            QTest.keyClick(window, Qt.Key_Tab)
                            wait(60)
                            focus = window.activeFocusItem()
                            y = focus.mapToItem(viewport, 0, 0).y()
                            assert -1 <= y <= viewport.height() - focus.height() + 1, (
                                focus.objectName(),
                                y,
                            )
                        assert viewport.property("contentY") > 0
                    query.forceActiveFocus()
                    QTest.keyClick(window, Qt.Key_1)
                    QTest.keyClick(window, Qt.Key_Return)
                    settle(panel)
                    assert find("steamGames").property("count") == 1
                    QTest.keyClick(window, Qt.Key_Backspace)
                    QTest.keyClick(window, Qt.Key_Return)
                    settle(panel)
                    assert find("steamGames").property("count") == 7
                    games = find("steamGames")
                    assert games.property("cellWidth") * games.property("columns") <= games.width() + 1
                    games.positionViewAtEnd()
                    wait(90)
                    visible_apps = page.visibleApps()
                    if hasattr(visible_apps, "toVariant"):
                        visible_apps = visible_apps.toVariant()
                    assert 626 in visible_apps, visible_apps
                    if w == 470:
                        assert 620 not in visible_apps, visible_apps
                        snap(label + "CollectionEnd")
                    games.positionViewAtBeginning()
                    page.openGame("steam:620")
                    snap(label + "Game")
                    game = find("steamGame")
                    assert len(game.property("categories").toVariant()) == 6
                    press("steamCategories")
                    assert game.property("allCategories")
                    assert "₽" in find("steamGameEstimate").property("text")
                    press("steamCategories")
                    page.scrollTop(0)
                    page.setProperty("showAchievements", True)
                    snap(label + "Achievements")
                    columns = find("steamAchievements").property("columns")
                    assert columns == max(1, min(4, int(page.width() / 360)))
                    page.gamePage(True)
                    settle(panel)
                    assert len(page.property("game")["achievements"]["items"]) == 20
                    assert page.property("game")["achievements"]["next_cursor"] is None
                    before = sum(
                        call.kwargs.get("target") == "steam_list_library"
                        for call in panel_calls.call_args_list
                    )
                    page.sync("achievements", 620)
                    wait(900)
                    settle(panel)
                    assert (
                        sum(
                            call.kwargs.get("target") == "steam_list_library"
                            for call in panel_calls.call_args_list
                        )
                        > before
                    )
                    partial = {"playerstats": {"steamID": case.c.profile.steam_id, "success": True,
                               "achievements": [dict(apiname="0", achieved=1, unlocktime=case.now - 220)]}}
                    case.apply("progress", partial, 620)
                    page.gamePage(False)
                    settle(panel)
                    assert page.property("game")["achievements"]["unlocked"]["value"] is None
                    snap(label + "PartialAchievements")
                    partial["playerstats"]["achievements"] = [
                        dict(apiname=str(j), achieved=int(j < 9), unlocktime=case.now - 220)
                        for j in range(20)
                    ]
                    case.apply("progress", partial, 620)
                    page.back()
                    original_connection = case.service.connection
                    case.service.connection = original_connection.model_copy(update={
                        "profile": original_connection.profile.model_copy(update={"store": False})
                    })
                    page.settings()
                    settle(panel)
                    page.openGame("steam:620")
                    settle(panel)
                    with patch("marvin.ui.steam.QDesktopServices.openUrl", return_value=True) as opening:
                        press("steamOpenClient")
                        assert opening.call_args.args[0].toString() == "steam://store/620"
                    page.tell("", False)
                    snap(label + "StoreDisabled")
                    case.service.connection = original_connection
                    page.settings()
                    settle(panel)
                    page.back()
                if i == 2:
                    offers = find("steamOffers")
                    assert offers.height() % offers.property("rowHeight") == 0
                    assert offers.property("contentHeight") > offers.height()
                    offers.positionViewAtEnd()
                    snap(label + "WishlistScroll")
                    assert offers.property("atYEnd")
                    offers.revealSelection()
                    wait(90)
                    assert offers.property("atYBeginning")
                    plot = find("steamPricePlot")
                    plot.forceActiveFocus()
                    QTest.keyClick(window, Qt.Key_Right)
                    wait(90)
                    assert plot.property("cursor") == 1
                    snap(label + "PricePoint")
                    page.scrollTop(0)
                    estimate = find("steamEstimate")
                    assert "₽" in estimate.property("text")
                    assert "₽" in find("steamHistoryEstimate").property("text")
                    assert "Свежая цена" in find("steamWishPriceFreshness").property("text")
                    case.db.run(lambda db: db.execute("UPDATE sync SET due=0 WHERE source='store' AND app=620"))
                    page.wishes("refresh")
                    settle(panel)
                    assert "устарела" in find("steamWishPriceFreshness").property("text")
                    snap(label + "StalePrice")
                    case.db.run(sync.record, case.c, "store", 620, time.time(), sources.Unavailable("offline", "network_error"))
                    page.wishes("refresh")
                    settle(panel)
                    assert "устарела" in find("steamWishPriceFreshness").property("text")
                    snap(label + "OfflinePrice")
                    case.db.run(lambda db: db.execute("UPDATE sync SET state='fresh',due=? WHERE source='store' AND app=620", (time.time() + 7200,)))
                    with patch("marvin.ui.steam.QDesktopServices.openUrl", return_value=False) as opening:
                        page.openSteam(620)
                        wait(30)
                        assert opening.call_args.args[0].toString() == "steam://store/620"
                        assert page.property("warning") and "Не удалось передать" in page.property("notice")
                        press("steamBrowserFallback")
                        assert opening.call_args.args[0].toString() == "https://store.steampowered.com/app/620/"
                    with patch("marvin.ui.steam.QDesktopServices.openUrl", return_value=True):
                        page.openSteam(620)
                        snap(label + "SteamHandoff")
                    page.selectWish("steam:624")
                    settle(panel)
                    assert not plot.isVisible()
                    assert "Одно наблюдение" in find("steamFirstObservation").property("text")
                    assert "₽" in find("steamHistoryEstimate").property("text")
                    snap(label + "OneCheck")
                    page.selectWish("steam:620")
                    settle(panel)
                    estimate = find("steamEstimate")
                    # Bindings update synchronously. Pumping events with a synthetic
                    # clock lets SteamPage's five-second refresh restore Date.now().
                    expired = time.time() * 1000 + 365 * 86400000
                    page.setProperty("clock", expired)
                    assert page.property("clock") == expired
                    assert not estimate.isVisible()
                    assert not estimate.property("text")
                    assert "истёк" in find("steamRateNote").property("text")
                    page.setProperty("clock", time.time() * 1000)
                    assert estimate.isVisible() and "₽" in estimate.property("text")
                    wait(30)
                    assert "₽" in find("steamEstimate").property("text")
                    press("steamWishSync")
                    wait(850)
                    settle(panel)
                    assert mutations[-1] == "sync" and not page.property("busy")
                    assert "Состав желаемого" in page.property("notice")
                    before = len(mutations)
                    press("steamPopulate")
                    assert page.property("confirmLoad") and len(mutations) == before
                    press("steamPopulate")
                    settle(panel)
                    assert page.property("loadingGames")
                    press("steamStoreSync")
                    settle(panel)
                    assert "Цена проверена" in page.property("notice")
                    assert page.property("loadingGames")
                    for _ in range(60):
                        wait(100)
                        if "4 из 6" in find("steamBatchStatus").property("text"):
                            break
                    assert "Осталось · 2" in find("steamBatchStatus").property("text")
                    for _ in range(60):
                        wait(100)
                        if not page.property("busy"):
                            break
                    assert not page.property("busy") and page.property("warning")
                    assert "частично" in page.property("notice")
                    assert "6 из 6" in page.property("notice")
                    page.tell("", False)
                if i == 4:
                    assert "Часть игр" in find("steamSourceDetail").property("text")
                if i == 5:
                    # Unknown legacy input must not leak the JS value "undefined".
                    for kind, expected in (
                        ("news", "Находка Dot"),
                        ("interesting_update", "Обновление"),
                        ("deal", "Скидки и цены"),
                    ):
                        page.discoveries(False)
                        settle(panel)
                        label_text = find("steamFindingType").property("text")
                        assert expected in label_text and "undefined" not in label_text
                if i == 6:
                    press("steamAccess")
                    find("grant-steam_library_read")
                if i in (1, 2, 3, 6):
                    page.scrollTop(10000)
                    snap(label + name + "End")
            page.setProperty("detail", "setup")
            snap(label + "Setup")
            setup = find("steamSetup")
            for i in range(1, 4):
                setup.setProperty("step", i)
                snap(label + "Setup" + str(i))
            page.setProperty("detail", "")
            page.go(1)
            page.setProperty("search", "XYZ")
            page.library(False)
            snap(label + "Empty")
            page.setProperty("search", "")
            for state, reason in [
                ("privacy_limited", "access_denied"),
                ("offline", "timeout"),
                ("invalid_credentials", "key_rejected"),
            ]:
                case.db.run(
                    sync.record,
                    case.c,
                    "library",
                    0,
                    time.time(),
                    sources.Unavailable(state, reason),
                )
                page.refresh()
                snap(label + state)
            case.db.run(sync.record, case.c, "library", 0, time.time())
            page.go(6)
            settle(panel)
            press("steamDisconnect")
            press("steamConfirm")
            snap(label + "Disconnected")
            assert not page.property("connected")
            press("steamStart")
            setup = find("steamSetup")
            find("steamStoreOption").setProperty("checked", True)
            press("steamNext")
            assert setup.property("step") == 1
            assert not find("steamNext").isEnabled()
            find("steamAccount").setProperty("text", case.c.profile.steam_id)
            press("steamNext")
            press("steamNext")
            assert mutations[-1] == "disconnect"
            press("steamNext")
            snap(label + "Connected")
            assert mutations[-1] == "connect" and page.property("connected")
            assert case.service.connection.profile.country == "KZ"
            assert case.service.connection.profile.fx.mode == "auto"
            case.service.connection = case.c
            page.settings()
            settle(panel)
        if not large:
            w = 1300
            window.resize(w, 940)
            panel.preference("animations", True)
            wait(280)
            page.go(0)
            snap("Reference")
            page.go(1)
            snap("ReferenceLibrary")
            window.hide()
            wait(100)
            assert not page.property("onScreen")
        print(
            "elapsed",
            round(time.monotonic() - start, 2),
            "cpu",
            round(time.process_time() - cpu, 2),
        )


if __name__ == "__main__":
    capture(Path(sys.argv[1]), sys.argv[2])
