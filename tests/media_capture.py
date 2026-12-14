"""Manual screenshot run. Only this process loads reference artwork and demo numbers."""

import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")
from PySide6.QtCore import QUrl, Qt, QRect
from PySide6.QtGui import QImage, QPainter, QColor
from PySide6.QtQuick import QQuickView
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from marvin.mcp.access import LocalAccess
from marvin.ui.panel import RuntimePanel, QML

ROOT = Path(__file__).resolve().parents[1]
GALLERY = ROOT / "docs/design/media/approved"


def capture(folder, extra=False):
    app = QApplication.instance() or QApplication([])
    folder.mkdir(exist_ok=True,parents=True)
    with tempfile.TemporaryDirectory() as tmp:
        def art(index,x,y,size):
            src=QImage(str(GALLERY/f"{index:02}.png"))
            path=Path(tmp)/f"{index}-{x}-{y}.png"
            assert src.copy(x,y,size,size).save(str(path))
            return path.as_uri()

        blue="demo"
        mountain=art(10,243,852,117)
        dune=art(10,395,854,118)
        covers=[art(8,x,756,151) for x in (88,439,787,1139)]
        tracks=[dict(name=t,artist="Sable North",cover=c) for t,c in
                zip(["Low Tide","Salt Atlas","Dusk"],[blue,mountain,dune])]
        recent=[dict(name=t,artist=a,cover=c) for t,a,c in zip(
            ["Amber Drift","Silent Forms","Paper Skies","Coral Signal"],
            ["Kyren Vale","Noraline","Iriom","Vellmar"],covers)]
        library=dict(history=recent,tracks=tracks,artists=[tracks[0]|dict(name="Sable North")],
            albums=[tracks[1]],ms=152280000,count=312,unique=186,weekdays=[30,50,33,42,58,72,37],
            months=[2,5,3,4,6,5,7,9,13,4,6,3],years=[2025],
            records=[dict(date="2025-01-02",ms=3300000),dict(date="2025-09-01",ms=67320000)],
            games=[dict(name="Elite Dangerous",ms=31320000,cover=art(10,884,603,81)),
                   dict(name="Forza Horizon 5",ms=18960000,cover=art(10,884,704,81))])
        session=dict(title="Low Tide",artist="Sable North",album="Salt Atlas",collecting=True,playing=True,
            position=102000,duration=268000,source="fixture",cover=blue,
            sources=[dict(id="fixture",label="Spotify")],caps=["pause","previous","next","seek","shuffle","repeat"],
            volume=68,shuffle=True,repeat=0,tones=dict(base="#08212b",light="#ff844c",glow="#1778a1",accent="#8bdcff"))
        panel=RuntimePanel(Mock(),LocalAccess(),Path(tmp),Mock(),Mock(),"a"*64)
        panel.timer.stop()
        panel.request=Mock()
        panel.window.hide()
        panel.preference("animations",False)
        panel.media.accept(session)
        panel.media.alert.stop()
        view=QQuickView(panel.engine,None)
        view.setColor(QColor("#06121a"))
        view.setResizeMode(QQuickView.SizeRootObjectToView)
        view.setInitialProperties(dict(testing=True))
        view.setSource(QUrl.fromLocalFile(str(QML/"MediaPage.qml")))
        view.resize(1536,1024)
        view.show()
        page=view.rootObject()
        def render(name,tab,info,mode="summary",chapter=0):
            page.setProperty("anchor","2025-01-01" if mode=="year" else "")
            page.setProperty("library",info)
            page.setProperty("mode",mode)
            page.setProperty("chapter",chapter)
            page.setProperty("tab",tab)
            QTest.qWait(240)
            shot=view.grabWindow()
            assert shot.save(str(folder/f"{name}.png"))
        for index,theme in enumerate(("marvin","covas")):
            panel.preference("assistant",theme)
            panel.preference("mediaPalette",2 if index else 0)
            for large in (False,True):
                number=(6 if large else 3)+index
                window=panel.media.player if large else panel.media.toast
                width,height=(820,346) if large else (368,90)
                window.resize(width,height)
                window.present(False)
                QTest.qWait(220)
                shot=window.grabWindow()
                window.hide()
                assert shot.save(str(folder/f"overlay-{number}.png"))
                # The supplied sheet has no clean plate. Mask the complete old HUD region first.
                board=QImage(str(GALLERY/f"{number:02}.png"))
                painter=QPainter(board)
                area=QRect(1010,199,844,386) if large else QRect(1465,198,380,112)
                painter.fillRect(area,QColor("#06090b"))
                painter.drawImage(area.x()+6,area.y()+10,shot)
                painter.end()
                assert board.save(str(folder/f"{number:02}.png"))
            render(f"{8+index:02}",0,library)
            render(str(10+index),1,library|dict(history=tracks))
            yearly=library|dict(ms=1126080000,games=[library["games"][0]|dict(ms=274320000)])
            render(str(12+index),1,yearly,"year")
            for n in (1,2,3):
                render(f"{theme}-chapter-{n}",1,yearly,"year",n)
            panel.preference("mediaPalette",0)
            render(str(15+index),2,library)
            if extra:
                panel.media.accept({})
                render(theme+"-empty",0,{})
                render(theme+"-empty-year",1,{},"year")
                panel.media.accept(session)
                panel.media.alert.stop()
                render(theme+"-rank",1,library|dict(rows=[dict(r,ms=60000,count=2) for r in tracks],
                    section="tracks",offset=0,size=3),"list")
        view.hide()
        from shiboken6 import delete
        delete(view)
        panel.close()
        app.processEvents()


if __name__=="__main__":
    capture(Path(sys.argv[1]),True)
