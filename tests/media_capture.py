"""Screenshot run. Only this process loads reference artwork and demo numbers."""

import base64
import faulthandler
import os
import time
import sys
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")
from PySide6.QtCore import QEventLoop, QTimer, QObject, QUrl, Qt, QRect, QSize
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


def lum(color):
    def linear(channel):
        v=channel/255
        return v/12.92 if v<=.04045 else ((v+.055)/1.055)**2.4
    return sum(k*linear(c) for k,c in zip((.2126,.7152,.0722),color))+.05
def bright(shot,x,y):
    r,g,b,a=shot.pixelColor(x,y).getRgb()
    return lum([round((c*a+(255-a)*255)/255) for c in [r,g,b]])
def measure(shot,x,y,w,h,foreground):
    lightest=max(bright(shot,x0,y0) for x0 in range(x,x+w,3) for y0 in range(y,y+h,3))
    return lum(QColor(foreground).getRgb())/lightest
def visual_child(root,name):
    # Repeater delegates belong to the visual, not the QObject parent tree.
    if root.objectName()==name:
        return root
    for child in root.childItems():
        if match:=visual_child(child,name):
            return match


def audit(panel,view,variants):
    """Sample the background under labels and controls over pure white at 85%."""
    view.rootObject().setProperty("tab",0)
    panel.preference('mediaOpacity',85)
    panel.preference("mediaSeconds",10)
    toast,player=panel.media.toast,panel.media.player
    for window in (toast,player):
        window.present(False)
    wait(250)
    surfaces=[w.findChild(QObject,'mediaSurface') for w in (toast,player,view)]
    for surface in surfaces:
        for item in surface.childItems():
            if item.metaObject().indexOfProperty('signature')<0:
                item.setVisible(False)
    results=[]
    for theme in ('marvin','covas'):
        panel.preference("assistant",theme)
        fg='#fff0db' if theme=='covas' else '#f6f7fa'
        for mode in range(3):
            panel.preference("mediaPalette",mode)
            toast.resize(368,90)
            player.resize(820,346)
            for data in variants:
                panel.media.accept(dict(data,stamp=round(time.time()*1000)))
                wait(130)
                for surface,window in zip(surfaces,(toast,player,view)):
                    shot=window.grabWindow()
                    ink=surface.property('ink').name()
                    width=shot.width()
                    assert width in (368,820,1536),width
                    def test(name,x,y,w,h,color):
                        ratio=measure(shot,x,y,w,h,color)
                        results.append((round(ratio,4),name,width,theme,data['title'],mode))
                    if window is toast:
                        test("text",110,15,160,40,fg)
                        test("seek",110,64,200,6,ink)
                        test("bars",327,45,19,29,ink)
                        # Include the lighter COVAS filaments between the
                        # coarse grid points used for the larger controls.
                        background=max(bright(shot,x,y) for x in range(315,358) for y in range(20,34))
                        for state in ("mediaPlayingLabel","mediaPausedLabel"):
                            label=surface.findChild(QObject,state)
                            assert not label.property("truncated")
                            contrast=lum(label.property("color").getRgb())/background
                            assert contrast>=4.5, (theme,mode,data["title"],state,contrast)
                    else:
                        # The page now reflows independently of the overlay.
                        # Probe actual logical bounds, including the movable transport.
                        def bounds(name):
                            item=visual_child(surface,name)
                            return item.mapRectToScene(item.boundingRect()).toAlignedRect()
                        title=bounds("mediaTrackTitle")
                        album=bounds("mediaAlbum")
                        clock=bounds("mediaClock")
                        play=bounds("mediaTransport2")
                        assert title.width()>0 and album.width()>0 and clock.width()>0
                        test("text",title.left(),title.top(),title.width(),album.top()-title.top(),fg)
                        test("album",album.left(),album.top(),album.width(),album.height(),ink)
                        test("clock",clock.left(),clock.top(),clock.width(),clock.height(),fg)
                        for name,control in [("seek","mediaSeek"),("volume","mediaVolume")]:
                            rect=bounds(control)
                            test(name,rect.left(),rect.center().y()-2,rect.width(),4,ink)
                        test("play",play.left(),play.top(),play.width(),play.height(),ink)

    for name in sorted({v[1] for v in results}):
        print(name,min(r for r in results if r[1]==name))
    assert len(results)==360
    for ratio,kind,*context in results:
        assert ratio >= (4.5 if kind in {"text","album","clock"} else 3), (ratio,kind,context)
    for window in [toast,player]:
        window.hide()
    wait(100)
    counts=[0,0]
    for i,window in enumerate((toast,player)):
        window.frameSwapped.connect(lambda i=i:counts.__setitem__(i,counts[i]+1))
    panel.preference('animations',True)
    for v in variants*3:
        panel.media.accept(v)
        wait(180)
    print("hidden frames",counts)
    assert counts==[0,0]
    assert not any(w.findChild(QObject,"mediaSurface") for w in (toast,player))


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
            panel.media.accept(dict(data,stamp=round(time.time()*1000)))
            for mode in range(3):
                panel.preference("mediaPalette",mode)
                toast.resize(368,90)
                player.resize(820,346)
                wait(170)
                for window,y,width in [(toast,4,368),(player,98,560),(view,341,574)]:
                    surface=window.findChild(QObject,"mediaSurface")
                    assert surface
                    accent=surface.property("ink").name()
                    for name in (("mediaWave",) if window is toast else ("mediaSeek","mediaVolume")):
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
        current = panel.media.data
        seq = current.get("trackRevision",0) + (variants[n]["title"] != current.get("title"))
        panel.media.accept(dict(variants[n],trackRevision=seq,stamp=round(time.time()*1000),duration=268000+1000*n))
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
            position=102000,duration=268000,stamp=round(time.time()*1000),source="fixture",cover=blue,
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
        view=QQuickView(panel.engine,None)
        view.setColor(QColor("#06121a"))
        view.setResizeMode(QQuickView.SizeRootObjectToView)
        view.setInitialProperties(dict(testing=True))
        view.setSource(QUrl.fromLocalFile(str(QML/"MediaPage.qml")))
        if not extra:
            # Win32 otherwise clamps the initial client area to the CI desktop.
            view.setFlags(Qt.Window | Qt.FramelessWindowHint)
            view.setMinimumSize(QSize(1536,1024))
        view.resize(1536,1024)
        view.show()
        page=view.rootObject()
        def render(name,tab,info,mode="summary",chapter=0):
            print("Media page",name,flush=True)
            page.setProperty("anchor","2025-01-01" if mode=="year" else "")
            page.setProperty("library",info)
            page.setProperty("mode",mode)
            page.setProperty("chapter",chapter)
            page.setProperty("tab",tab)
            wait(550 if tab==0 else 300)
            def missing(node):
                if node.objectName()=="mediaPicture" and node.isVisible() and node.property("key"):
                    if node.property("paintedKey")!=node.property("key"):
                        return True
                return any(missing(child) for child in node.childItems())
            deadline=time.monotonic()+3
            while missing(page):
                assert time.monotonic()<deadline, f"Unpainted cover on {name}"
                wait(20)
            shot=view.grabWindow()
            assert shot.size()==view.size()
            assert shot.save(str(folder/f"{name}.png"))
        for index,theme in enumerate(("marvin","covas")):
            panel.preference("assistant",theme)
            panel.preference("mediaPalette",2 if index else 0)
            for large in (False,True):
                number=(6 if large else 3)+index
                window=panel.media.player if large else panel.media.toast
                width,height=(820,346) if large else (368,90)
                window.resize(width,height)
                print("Media window",number,flush=True)
                panel.media.accept(dict(session,stamp=round(time.time()*1000)))
                window.present(False)
                wait(220)
                shot=window.grabWindow()
                window.hide()
                assert (shot.width(),shot.height())==(width,height)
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
                render(theme+"-rank",1,library|dict(rows=[dict(r,ms=60000,count=2) for r in tracks],
                    section="tracks",offset=0,size=3),"list")
                view.resize(470,1310)
                for tab in range(3):
                    render(f"{theme}-narrow-{tab}",tab,library)
                view.resize(1536,1024)
                render(theme+"-wide",0,library)
                # This colour sheet deliberately shows both windows together.
                # Production dismisses the passive surface when a player opens.
                with patch.object(panel.media, "suppress"):
                    matrix(panel,view,theme,variants,folder)
                panel.media.accept(session)
        view.hide()
        if extra:
            panel.preference("assistant","marvin")
            record(panel,variants,folder)
            panel.preference("animations",False)
            view.show()
            with patch.object(panel.media, "suppress"):
                audit(panel,view,variants)
            view.hide()
        from shiboken6 import delete
        print("Disposing Media view",flush=True)
        delete(view)
        panel.close()
        app.processEvents()


if __name__=="__main__":
    if "--surfaces" in sys.argv:
        faulthandler.dump_traceback_later(120,exit=True)
    capture(Path(sys.argv[1]), extra="--surfaces" not in sys.argv[2:])
    faulthandler.cancel_dump_traceback_later()
    print("Media capture complete",flush=True)
