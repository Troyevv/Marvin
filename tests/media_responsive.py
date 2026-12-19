"""PR Testing chrome and real QML popups, one process per Qt scale factor."""
import faulthandler
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import Qt, QSize
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from control_center_capture import visual_item
from marvin.mcp.access import LocalAccess
from marvin.pr_testing.isolation import MARKER
from marvin.ui.panel import RuntimePanel


def exercise(panel, output):
    w = panel.window
    panel.timer.stop()
    panel.preference("animations", False)
    panel.display_keys = {w.screen():"Odyssey G60SD · DISPLAY2"}
    monitors = ["Активный"]+list(panel.display_keys.values()) + ["Very long monitor name " * 4 + str(i) for i in range(10)]
    w.setProperty("firstExposure",False)
    w.setProperty("booting",False)
    w.showNormal()
    w.resize(1268,924)
    w.go("media","",0)
    wait = QTest.qWait

    def item(name):
        # Incubation is frame-driven, not a fixed 230 ms layout delay.
        return visual_item(w, name)

    def inside(name):
        obj = item(name)
        rect = obj.mapRectToScene(obj.boundingRect())
        assert (rect.width()>0 and rect.height()>0 and rect.left()>=-1 and rect.top()>=-1
                and rect.right()<=w.width()+1 and rect.bottom()<=w.height()+1), (name,rect,w.size())
        return obj

    def dismiss():
        QTest.keyClick(w,Qt.Key_Escape)
        wait(80)

    def bottom(name):
        scroll=item(name)
        # Repeater/Column geometry is finalized by queued polish, not by
        # receiving the profiles signal. Drain events before deriving the end.
        wait(0)
        scroll.setProperty("contentY",max(0,scroll.property("contentHeight")-scroll.height()))
        wait(65)

    def reveal(name):
        button=item(name)
        scroll=item("pageScroll")
        scroll.setProperty("contentY",max(0,min(scroll.property("contentHeight")-scroll.height(),
            button.mapToItem(scroll.property("contentItem"),0,0).y()-scroll.height()/2)))
        wait(70)
        return inside(name)

    def shot(name):
        path=output/f"{theme}-{dpi}-{state}-{name}.png"
        assert w.grabWindow().save(str(path))

    page=item("mediaPage")
    dpi=round(float(os.environ.get("QT_SCALE_FACTOR","1"))*100)
    sources=[dict(id=str(n).zfill(32),label=label,title="Спящая красавица · " * 4)
             for n,label in enumerate(["Spotify","MSEdge","Windows Media Player"]+["Local"]*7)]
    data=dict(source=sources[0]["id"],sources=sources,token="d"*32,title="Спящая красавица",
              artist="Очень длинное имя исполнителя с участием группы",album="Длинное название альбома",
              cover="demo",volume=61,caps=["play","seek"],position=13000,duration=210000)
    recent=[dict(name="Только не сейчас, мы ещё успеем услышать музыку",artist="Исполнитель и друзья")]*4
    for theme in ("marvin","covas"):
        panel.preference("assistant",theme)
        for state in ("window","small","max"):
            w.showNormal()
            if state=="max":
                w.showMaximized()
            elif state=="small":
                w.resize(510,410)
            else:
                w.resize(1268,924)
            wait(200)
            print("Media layout",theme,dpi,state,w.size(),w.devicePixelRatio(),flush=True)
            page.choose(0)
            panel.media.accept(data)
            panel.media.results.emit(dict(history=recent))
            wait(430)
            assert not item("mediaTrackTitle").property("truncated")
            recent_grid = item("mediaRecent")
            # The long-title layout supports up to three columns on a wide
            # desktop; validate its width breakpoint, not a 1920px host limit.
            assert recent_grid.property("longer")
            room = item("mediaSurface").property("room")
            expected_columns = max(1, min(len(recent), 3, int((room + recent_grid.property("spacing")) / 420)))
            assert recent_grid.property("columns") == expected_columns, (room, expected_columns)
            shot("title")
            bottom("pageScroll")
            shot("recent")
            item("pageScroll").setProperty("contentY",0)
            wait(65)
            item("mediaSource").clicked.emit()
            wait(100)
            inside("mediaSourcesFrame")
            shot("sources")
            if state=="window":
                w.resize(675,475)
                wait(160)
                inside("mediaSourcesFrame")
                w.resize(1268,924)
                wait(160)
            dismiss()
            panel.media.accept(data|dict(title="Название композиции " * 10,artist="Арт" * 70))
            item("openTrackInfo").showInfo()
            wait(80)
            inside("trackInfoFrame")
            shot("track-details")
            bottom("trackInfoScroll")
            dismiss()
            page.choose(2)
            wait(140)
            settings=item("mediaSettings")
            reveal("manageMediaKeys").clicked.emit()
            wait(90)
            inside("mediaKeysFrame")
            shot("keys")
            dismiss()
            item("mediaScreenButton").setProperty("labels",monitors)
            for field in ("mediaScreen","mediaToastAnchor","mediaToastSize","mediaSeconds"):
                button=reveal(field+"Button")
                button.clicked.emit()
                wait(90)
                inside(field+"MenuFrame")
                if field=="mediaScreen":
                    shot("monitors")
                dismiss()
            bottom("pageScroll")
            assert settings.mapRectToScene(settings.boundingRect()).bottom()<=w.height()+1
            shot("bottom")
            reveal("clearMusic").clicked.emit()
            wait(70)
            inside("clearMusicDialogFrame")
            dismiss()
            reveal("manageGames").clicked.emit()
            wait(80)
            inside("gamesDialogFrame")
            inside("browseGame")
            inside("addGame")
            shot("games")
            panel.media.profiles.emit({f"C:/Games/Very long local folder {i}/Game.exe":"My game "*6 for i in range(12)})
            wait(80)
            if state=="window":
                w.resize(590,440)
                wait(150)
                inside("gamesDialogFrame")
            bottom("gamesDialogScroll")
            shot("games-scrolled")
            inside("gamesDone").clicked.emit()
            wait(60)
            panel.media.profiles.emit({})
    print("Media layout OK",dpi,flush=True)
    faulthandler.dump_traceback_later(90,exit=True)
    # Hosted Win32 desktops may maximize to only 1028 logical pixels.
    # Also exercise a larger real client area, without changing the desktop DPI.
    original=w.minimumSize()
    rows=[dict(id=str(n).zfill(32),name="Иллюминатор "+str(n),artist="Joker James",
               count=2,ms=73000,cover="demo") for n in range(25)]
    report=dict(count=50,unique=25,history=rows[:5],ms=26000000,years=[2025,2024],
                tracks=rows[:3],artists=rows[:1],albums=rows[:1],rows=rows,size=25,
                weekdays=list(range(7)),hours=list(range(24)),months=list(range(12)),
                games=[dict(name="Elite Dangerous",ms=94000)],
                records=[dict(date="2025-01-02",ms=94000)]*2)

    def resize(width,height):
        w.showNormal()
        w.setMinimumSize(original)
        w.setMinimumSize(QSize(width,height))
        w.resize(width,height)
        wait(155)
        assert w.width()>=width and w.height()>=height,w.size()

    def fits(*names):
        scroll=item("pageScroll")
        for name in names:
            node=item(name)
            rect=node.mapRectToItem(page,node.boundingRect())
            assert rect.left()>=-1 and rect.right()<=page.width()+1,(name,rect,page.width())
            assert rect.bottom()<=page.implicitHeight()+1,(name,rect,page.implicitHeight())
            if w.width()>=1900:
                visible=node.mapRectToItem(scroll,node.boundingRect())
                assert visible.top()>=-1 and visible.bottom()<=scroll.height()+1,(name,visible,scroll.height())

    def statistics(mode,section,**kwargs):
        page.setProperty("mode",mode)
        page.setProperty("section",section)
        page.setProperty("caption","Очень длинное название альбома или исполнителя "*4)
        panel.media.results.emit(report|dict(section=section)|kwargs)
        wait(100)

    for theme in ("marvin","covas"):
        panel.preference("assistant",theme)
        page.choose(0)
        panel.media.accept(data|dict(title="Иллюминатор",artist="Joker James"))
        panel.media.results.emit(report|dict(section="history"))
        sizes=[(1268,924),(2048,1152)]
        if dpi==100:
            sizes.extend([(3440,1440),(1920,850)])
        sizes.extend([(510,410),(2048,1152)])
        for width,height in sizes:
            resize(width,height)
            state=f"client{width}"
            fits("mediaTab0","mediaTab2","mediaSource","mediaControls","mediaRecent")
            tab=item("mediaTab0")
            assert 32<=tab.mapRectToScene(tab.boundingRect()).height()<=42
            assert 13<=tab.property("px")<=16
            assert item("mediaArtwork").width()<=380
            assert item("mediaTransport2").width()<=70
            assert not item("mediaTrackTitle").property("truncated")
            if width>=1900:
                assert item("mediaRecent").property("columns")>=5
                inside("mediaRecent4")
            if width==2048 and height==1152:
                inside("mediaRecent9")
            if dpi==100 or width==2048:
                shot("density")
            print("Media client",theme,dpi,w.size(),page.implicitHeight(),flush=True)
        page.choose(2)
        wait(150)
        fits("manageGames","mediaPreview","mediaExample")
        shot("settings")
        inside("manageMediaKeys").clicked.emit()
        wait(90)
        inside("mediaMuteBind")
        shot("shortcuts")
        dismiss()
        page.choose(1)
        statistics("summary","tracks")
        fits("mediaPeriods","mediaRankLinks","mediaYearButton")
        # Simulate the queued tab restore landing after the new layout has
        # settled. A tall, stacked page can have a much larger saved offset.
        scroll=item("pageScroll")
        assert scroll.property("contentHeight")<=scroll.height()
        page.scrollTo(scroll.height()/2)
        wait(60)
        assert scroll.property("contentY")==0
        fits("mediaPeriods","mediaRankLinks","mediaYearButton")
        shot("summary")
        for name in ("artists","albums","tracks","history","games"):
            statistics("list",name)
            fits("mediaFilters","mediaRow0","mediaRow7")
            if name=="artists":
                shot("ranking")
        statistics("detail","albums")
        period=page.property("period")
        row=item("mediaRow1")
        for width,height in ((510,410),(1268,924),(2048,1152)):
            resize(width,height)
            assert page.property("period")==period and page.property("mode")=="detail"
            assert item("mediaRow1") is row
            fits("mediaFilters","mediaRow0","mediaRow1")
        shot("detail")
        statistics("rhythm","tracks")
        fits("mediaRecords")
        shot("rhythm")
        page.setProperty("anchor","2025-01-01")
        statistics("year","tracks")
        for chapter in range(4):
            page.setProperty("chapter",chapter)
            wait(100)
            fits("yearReturn","mediaYearFooter","mediaYearNext")
            if dpi==100:
                shot(f"year{chapter}")
        resize(510,410)
        fits("mediaYearFooter","mediaYearNext")
        bottom("pageScroll")
        inside("mediaYearNext")
        w.setMinimumSize(original)
        w.showMaximized()
        wait(140)
        fits("mediaYearFooter","mediaYearNext")
        assert page.property("chapter")==3
        w.showNormal()
        page.setProperty("mode","summary")
        page.setProperty("anchor","")
        page.setProperty("chapter",0)
        page.choose(0)
    print("Media density OK",dpi,flush=True)



if __name__=="__main__":
    faulthandler.dump_traceback_later(90,exit=True)
    app=QApplication([])
    folder=Path(sys.argv[1])
    folder.mkdir(exist_ok=True,parents=True)
    with (tempfile.TemporaryDirectory() as tmp, patch.object(RuntimePanel,"request"),
          # Layout fixtures must not register desktop-wide hotkeys or inherit
          # another application's warning banner. Native hotkeys have a suite.
          patch("marvin.ui.panel.EmergencyKey.install", return_value=""),
          patch("marvin.ui.media.Shortcut.set", side_effect=lambda value, field: value)):
        version=os.environ.get("GITHUB_RUN_NUMBER","773")
        (Path(tmp)/MARKER).write_text('{"pr":225,"version":"acceptance.'+version+'"}')
        panel=RuntimePanel(Mock(),LocalAccess(),Path(tmp),Mock(),Mock(),"a"*64)
        try:
            exercise(panel,folder)
        finally:
            panel.close()
    faulthandler.cancel_dump_traceback_later()
