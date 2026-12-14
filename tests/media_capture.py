"""Manual screenshot run. Only this process loads reference artwork and demo numbers."""

import base64
import os
import time
import sys
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")
from PySide6.QtCore import QEventLoop, QTimer, QObject, QUrl, Qt, QRect
from PySide6.QtGui import QImage, QPainter, QColor
from PySide6.QtQuick import QQuickView
from PySide6.QtWidgets import QApplication

from marvin.media.palette import decode
from marvin.mcp.access import LocalAccess
from marvin.ui.panel import RuntimePanel, QML

ROOT = Path(__file__).resolve().parents[1]
GALLERY = ROOT / "docs/design/media/approved"


def wait(ms):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def matrix(panel, view, theme, variants, folder):
    """Four rows of covers. Each column has toast, player and page."""
    sheet = QImage(3*600,4*770,QImage.Format_RGB32)
    sheet.fill(QColor("#191c20"))
    painter = QPainter(sheet)
    fixed = None
    adaptive = set()
    panel.preference("mediaOpacity",85)
    toast, player = panel.media.toast, panel.media.player
    for window in (toast,player):
        window.present(False)
    try:
        for i, data in enumerate(variants):
            panel.media.accept(data)
            panel.media.alert.stop()
            for mode in range(3):
                panel.preference("mediaPalette",mode)
                wait(170)
                for window,y,width in [(toast,4,368),(player,98,560),(view,341,574)]:
                    surface=window.findChild(QObject,"mediaSurface")
                    assert surface
                    accent=surface.property("ink").name()
                    for name in ("mediaSeek","mediaVolume"):
                        assert surface.findChild(QObject,name).property("accent").name()==accent
                    if mode:
                        fixed=fixed or accent
                        assert accent==fixed
                    else:
                        assert accent==data["tones"]["accent"]
                        adaptive.add(accent)
                    image=window.grabWindow().scaledToWidth(width,Qt.SmoothTransformation)
                    painter.drawImage(600*mode+(600-width)//2,770*i+y,image)
        assert len(adaptive)==4,adaptive
    finally:
        painter.end()
        toast.hide()
        player.hide()
        panel.preference("mediaOpacity",92)
    assert sheet.save(str(folder/f"{theme}-palette.jpg"),"JPEG",95)
    print(theme,"accents",sorted(adaptive),"theme",fixed)


def record(panel,variants,folder):
    """Sample actual Qt windows at wall-clock timestamps, encode separately."""
    toast,player=panel.media.toast,panel.media.player
    frames=[]
    panel.preference("mediaPalette",0)
    panel.preference("animations",True)
    panel.preference("mediaMotion",True)
    def change(n):
        panel.media.accept(variants[n])
        panel.media.alert.stop()
    def show(n):
        change(n)
        toast.present(False)
    def expand():
        toast.hide()
        player.present(False)
    actions={0:lambda:show(0),25:lambda:show(1),52:expand,80:lambda:change(0),
             110:lambda:change(1),114:lambda:change(2),118:lambda:change(3),
             147:player.dismiss,166:lambda:panel.preference("mediaMotion",False),
             170:expand,192:lambda:change(1),216:player.dismiss}
    start=time.monotonic()
    for i in range(228):
        wait(max(1,round(1000*(start+i/30-time.monotonic()))))
        if i in actions:
            actions[i]()
        QApplication.processEvents()
        frame=QImage(900,410,QImage.Format_RGB32)
        frame.fill(QColor("#181b21"))
        painter=QPainter(frame)
        for window in (toast,player):
            if window.isVisible():
                painter.drawImage(860-window.width(),30,window.grabWindow())
        painter.end()
        frames.append(frame)
    print("Qt capture seconds",round(time.monotonic()-start,2))
    (folder/"frames").mkdir(exist_ok=True)
    for i,image in enumerate(frames):
        assert image.save(str(folder/f"frames/{i:03}.png"))


def capture(folder, extra=False):
    app = QApplication.instance() or QApplication([])
    folder.mkdir(exist_ok=True,parents=True)
    images={}
    colors={}
    def request(profile,op,**args):
        assert op=="media" and args["action"]=="cover"
        return {"jpeg":images[args["digest"]]}
    with tempfile.TemporaryDirectory() as tmp, patch("marvin.core.ipc.request",side_effect=request):
        def art(index,x,y,size):
            src=QImage(str(GALLERY/f"{index:02}.png"))
            path=Path(tmp)/f"{index}-{x}-{y}.png"
            assert src.copy(x,y,size,size).save(str(path))
            key,jpeg,tones=decode(path.read_bytes())
            assert key
            images[key]=base64.b64encode(jpeg).decode()
            colors[key]=tones
            return key

        blue,jpeg,tones=decode((QML/"media/demo.jpg").read_bytes())
        images[blue]=base64.b64encode(jpeg).decode()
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
            volume=68,shuffle=True,repeat=0,tones=tones)
        variants=[]
        for title,x,y in (("Prism Heat",56,185),("Low Tide",801,185),
                          ("Concrete Echo",56,612),("One Point",801,612)):
            key=art(1,x,y,269)
            variants.append(session|dict(title=title,cover=key,tones=colors[key]))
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
            wait(550 if tab==0 else 300)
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
                wait(220)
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
            if extra:
                panel.window.setWidth(1440)
                panel.window.setHeight(1080)
                panel.window.setProperty("booting",False)
                panel.window.setProperty("firstExposure",False)
                panel.window.setProperty("page","media")
                panel.window.show()
                wait(550)
                assert panel.window.grabWindow().save(str(folder/f"{theme}-shell.png"))
                panel.window.hide()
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
                render(theme+"-wide",0,library)
                view.resize(470,1310)
                for tab in range(3):
                    render(f"{theme}-narrow-{tab}",tab,library)
                view.resize(1536,1024)
                render(theme+"-wide",0,library)
                matrix(panel,view,theme,variants,folder)
                panel.media.accept(session)
                panel.media.alert.stop()
        view.hide()
        if extra:
            panel.preference("assistant","marvin")
            record(panel,variants,folder)
        from shiboken6 import delete
        delete(view)
        panel.close()
        app.processEvents()


if __name__=="__main__":
    capture(Path(sys.argv[1]),True)
