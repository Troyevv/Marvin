"""PR Testing chrome and real QML popups, one process per Qt scale factor."""
import faulthandler
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from marvin.mcp.access import LocalAccess
from marvin.pr_testing.isolation import MARKER
from marvin.ui.panel import RuntimePanel


def find(root, name):
    if root.objectName() == name and root.isVisible():
        return root
    for child in root.childItems():
        if result := find(child, name):
            return result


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
    wait(230)

    def item(name):
        found = find(w.contentItem(),name)
        assert found, name
        return found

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
            assert item("mediaRecent").property("columns")<=2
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


if __name__=="__main__":
    faulthandler.dump_traceback_later(90,exit=True)
    app=QApplication([])
    folder=Path(sys.argv[1])
    folder.mkdir(exist_ok=True,parents=True)
    with tempfile.TemporaryDirectory() as tmp, patch.object(RuntimePanel,"request"):
        (Path(tmp)/MARKER).write_text('{"pr":225,"version":"acceptance.773"}')
        panel=RuntimePanel(Mock(),LocalAccess(),Path(tmp),Mock(),Mock(),"a"*64)
        try:
            exercise(panel,folder)
        finally:
            panel.close()
    faulthandler.cancel_dump_traceback_later()
