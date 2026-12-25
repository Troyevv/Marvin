"""Offscreen interaction with the shipped scene, no Windows transport required."""

import os
import base64
import threading
import time
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QObject, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from marvin.mcp.access import LocalAccess
from marvin.ui.panel import RuntimePanel
from marvin.ui.preferences import Preferences


from control_center_capture import close_panel, loaded_page


class MediaUI(unittest.TestCase):
    def test_wave_seek_and_system_volume(self):
        if __name__ != "__main__":
            subprocess.run([sys.executable, __file__, "MediaUI.test_wave_seek_and_system_volume"],
                           check=True, env=dict(os.environ,QT_QPA_PLATFORM="offscreen",QT_QUICK_BACKEND="software"))
            return
        import ctypes as c
        from marvin.ui.volume import EndpointCallback, VolumeNotification, OutputMonitor
        from control_center_capture import visual_item

        app = QApplication.instance() or QApplication([])
        profile = Path(self.enterContext(tempfile.TemporaryDirectory()))
        request = self.enterContext(patch.object(RuntimePanel,"request"))
        self.enterContext(patch.object(OutputMonitor,"enable"))
        panel = RuntimePanel(Mock(),LocalAccess(),profile,Mock(),Mock(),"a"*64)
        self.addCleanup(close_panel, panel)
        panel.timer.stop()
        panel.preference("animations", True)
        panel.preference("mediaMotion", True)
        panel.preference("mediaSeconds", 0)
        host = panel.media
        w = panel.window
        w.setProperty("firstExposure", False)
        w.setProperty("booting", False)
        w.showNormal()
        w.resize(1268, 924)
        self.assertTrue(QTest.qWaitForWindowExposed(w))

        def update(playing=False, title="Low Tide", position=37000, **kw):
            host.accept(dict(source="player", title=title, token=title, artist="Artist", playing=playing,
                             status="PLAYING" if playing else "PAUSED", revision=host.revision+1,
                             stamp=round(time.time()*1000), position=position, duration=100000,
                             caps=["play","pause","seek"], cover="demo", volume=46, muted=False) | kw)

        update()
        w.go("media","",0)
        loaded_page(w, "MediaPage.qml", "mediaPage")
        for window in (w, host.player):
            if window is host.player:
                w.hide()
                host.show(True,False)
                self.assertTrue(QTest.qWaitForWindowExposed(window))
            QTest.qWait(450)
            wave = visual_item(window,"mediaWave")
            seek = visual_item(window,"mediaSeek")
            clock = visual_item(window,"mediaClock")
            self.assertEqual(clock.property("text"),"0:37")
            self.assertEqual(visual_item(window,"mediaDuration").property("text"),"1:40")
            self.assertAlmostEqual(wave.property("progress"),.37)
            def point(fraction):
                return seek.mapToScene(QPointF(seek.width()*fraction,seek.height()/2)).toPoint()
            request.reset_mock()
            QTest.mousePress(window,Qt.LeftButton,Qt.NoModifier,point(.2))
            QTest.mouseMove(window,point(.74),20)
            QTest.qWait(50)
            self.assertTrue(seek.property("dragging"))
            self.assertAlmostEqual(wave.property("progress"),.74,delta=.01)
            self.assertIn(clock.property("text"),("1:13","1:14"))
            QTest.mouseRelease(window,Qt.LeftButton,Qt.NoModifier,point(.74))
            calls = [c.args[1] for c in request.call_args_list if c.args and c.args[0]=="media" and c.args[1]["action"]=="seek"]
            self.assertEqual(len(calls),1)
            self.assertAlmostEqual(calls[0]["value"],74,delta=1)
            update(position=74000)
            self.assertFalse(seek.property("preview"))
            QTest.keyClick(window,Qt.Key_Right)
            self.assertAlmostEqual(seek.property("shown"),.765,delta=.005)
            update(position=76500)
            QTest.mousePress(window,Qt.LeftButton,Qt.NoModifier,point(.6))
            update(True,"Second",0)
            request.reset_mock()
            QTest.mouseRelease(window,Qt.LeftButton,Qt.NoModifier,point(.9))
            self.assertFalse(any(c.args and c.args[0]=="media" and c.args[1]["action"]=="seek"
                                 for c in request.call_args_list))
            update(False,"Second",12000)
            QTest.qWait(550)
            surface = visual_item(window,"mediaSurface")
            self.assertFalse(surface.property("moving"))
            update(True,"Second",12000)
            self.assertAlmostEqual(wave.property("progress"),.12,delta=.01)
            if not host.reduced:
                self.assertIsNotNone(surface.property("wake"))
            update(False, caps=[])
            self.assertTrue(seek.property("reason"))
            update(position=None)
            self.assertFalse(seek.isVisible())
            self.assertEqual(clock.property("text"),"—")
            update()
            # Drive the actual volume control in both interactive surfaces.
            volume = visual_item(window, "mediaVolume")
            point = volume.mapToScene(QPointF(volume.width()*.8,volume.height()/2)).toPoint()
            request.reset_mock()
            QTest.mouseClick(window,Qt.LeftButton,Qt.NoModifier,point)
            replies = [c.args for c in request.call_args_list if c.args and c.args[0]=="media"
                       and c.args[1]["action"]=="volume"]
            self.assertEqual(len(replies),1)
            self.assertFalse(host.osd.isVisible())
            replies[0][2]({"volume":73,"muted":False})
            self.assertTrue(host.osd.isVisible())
            self.assertEqual(host.osd.property("level"),73)
            self.assertFalse(host.osd.property("system"))
            host.osd.hide()
        host.restore()
        osd = host.osd
        self.assertTrue(osd.flags() & Qt.WindowDoesNotAcceptFocus)
        self.assertTrue(osd.flags() & Qt.WindowTransparentForInput)
        frames, shows = [], []
        osd.frameSwapped.connect(lambda:frames.append(1))
        osd.visibleChanged.connect(lambda *_:shows.append(osd.isVisible()))
        token = host.output.stop = threading.Event()
        callback = EndpointCallback(lambda level, mute: host.output.received.emit(token,level,mute,False))
        def external(value, mute=False):
            data = VolumeNotification(level=value,muted=mute)
            self.assertEqual(callback.methods[3](callback.pointer,c.pointer(data)),0)
        external(.32)
        self.assertFalse(osd.isVisible())
        self.assertEqual(shows,[])
        host.send("volume",{"value":83})
        pending = request.call_args.args[2]
        host.send("mute",{"value":1})
        request.call_args.args[2]({"volume":74,"muted":True})
        self.assertTrue(QTest.qWaitForWindowExposed(osd))
        self.assertEqual(visual_item(osd,"volumeContext").property("text"),"Медиа · Без звука")
        pending({"volume":83,"muted":False})
        self.assertEqual(osd.property("level"),74)
        self.assertTrue(osd.property("muted"))
        external(.33)
        self.assertFalse(osd.isVisible())  # yield to the native Windows indicator
        for bad in ({"error":"stale"},{"volume":None},{"volume":55},{"volume":101,"muted":False}):
            host.send("volume_up",{})
            request.call_args.args[2](bad)
            self.assertFalse(osd.isVisible())
        host.send("volume_up",{})
        pending=request.call_args.args[2]
        update(title="Different")
        pending({"volume":94,"muted":True})
        self.assertFalse(osd.isVisible())
        panel.preference("mediaSystemVolumeOSD",True)
        shows.clear()
        external(.35)
        self.assertFalse(osd.isVisible())  # unclaimed hardware input belongs to Windows

        def level(value, mute=False):
            host.output.confirmed.emit(round(value*100),mute)
        level(.36)
        self.assertTrue(QTest.qWaitForWindowExposed(osd))
        self.assertTrue(osd.property("system"))
        self.assertEqual(visual_item(osd,"volumeContext").property("text"),"Система")
        QTest.qWait(350)
        face = visual_item(osd,"volumeFace")
        self.assertIsNotNone(face)
        self.assertEqual(osd.property("level"),36)
        area=panel.work_rect(osd.screen())
        self.assertAlmostEqual(osd.geometry().center().x(),area.center().x(),delta=1)
        self.assertTrue(area.contains(osd.geometry()))
        host.send("volume_down",{})
        request.call_args.args[2]({"volume":36,"muted":False})
        self.assertFalse(osd.property("system"))
        self.assertIs(visual_item(osd,"volumeFace"),face)
        self.assertEqual(visual_item(osd,"volumeContext").property("text"),"Медиа")
        level(.52)
        self.assertTrue(osd.property("system"))
        level(.45)
        level(.45,True)
        self.assertEqual(visual_item(osd,"volumeContext").property("text"),"Система · Без звука")
        self.assertTrue(osd.property("muted"))
        self.assertEqual(osd.property("level"),45)
        self.assertEqual(osd.property("exposure"),1)
        QTest.qWait(1250)
        level(.45,True)  # duplicates must not extend the deadline
        self.assertIs(visual_item(osd,"volumeFace"),face)
        self.assertEqual(shows,[True])
        QTest.qWait(650)
        self.assertFalse(osd.isVisible())
        self.assertIsNone(osd.findChild(QObject,"volumeFace"))
        count = len(frames)
        QTest.qWait(300)
        self.assertEqual(count,len(frames))
        level(.45)
        self.assertTrue(osd.isVisible())
        panel.preference("mediaSystemVolumeOSD",False)
        self.assertFalse(osd.isVisible())
        level(.92)
        self.assertFalse(osd.isVisible())
        panel.preference("mediaSystemVolumeOSD",True)
        host.output.stop = None
        external(.12)  # stale endpoint callback
        host.output.received.emit(token,.12,False,True)
        self.assertFalse(osd.isVisible())

    def test_rapid_tracks_replace_live_notification(self):
        if __name__ != "__main__":
            subprocess.run([sys.executable, __file__, "MediaUI.test_rapid_tracks_replace_live_notification"],
                           check=True, env=dict(os.environ,QT_QPA_PLATFORM="offscreen",QT_QUICK_BACKEND="software"))
            return
        from control_center_capture import visual_item
        from PySide6.QtGui import QImage

        app = QApplication.instance() or QApplication([])
        profile = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(RuntimePanel, "request"))
        panel = RuntimePanel(Mock(),LocalAccess(),profile,Mock(),Mock(),"a"*64)
        self.addCleanup(close_panel, panel)
        panel.timer.stop()
        panel.window.hide()
        panel.preference("animations",True)
        panel.preference("mediaMotion",True)
        panel.preference("mediaSeconds",3)
        host = panel.media
        toast = host.toast
        visible = []
        toast.visibleChanged.connect(lambda *_: visible.append(toast.isVisible()))
        show = self.enterContext(patch.object(host,"show",wraps=host.show))
        schedule = self.enterContext(patch.object(panel,"schedule"))
        stamp = round(time.time()*1000)
        def track(title, revision, position=0, **extra):
            host.accept(dict(source="Spotify", title=title, artist="Band", token=title,
                             trackRevision=ord(title)-ord("A")+1,
                             playing=True, status="PLAYING", duration=180000, position=position,
                             stamp=stamp+revision, revision=revision, cover=title.lower()*64) | extra)

        # Even if the animation coalesces C before its first frame, simulate
        # an outstanding decode from another Media surface.
        host.prepareCover("c"*64)
        track("A",1,179800)
        track("B",2)
        self.assertTrue(QTest.qWaitForWindowExposed(toast))
        surface = visual_item(toast,"mediaSurface")
        QTest.qWait(90)
        track("C",3)
        QTest.qWait(65)
        toast.dismiss()
        track("D",4)
        self.assertFalse(toast.property("closing"))
        self.assertEqual(show.call_count,3)
        track("D",5,album="late")
        host.accept({"error":"transient"})
        track("B",2)
        track("C",3)
        self.assertEqual(host.card["title"],"D")
        track("D",6,album="late")
        QTest.qWait(400)
        self.assertEqual(visible,[True])
        self.assertEqual(host.card["title"],"D")
        self.assertEqual(visual_item(toast,"mediaTrackTitle").property("text"),"D")
        self.assertIs(visual_item(toast,"mediaSurface"),surface)
        self.assertEqual(surface.property("current").property("content")["title"],"D")
        # Complete decoded artwork in reverse order after D has taken over.
        callbacks = {c.args[0]:c.args[2] for c in schedule.call_args_list if c.args[0].startswith("media-cover-")}
        for key in ("d","c","b"):
            image = QImage(32,32,QImage.Format_RGB32)
            image.fill(0xff00ff00 if key=="d" else 0xffff0000)
            callbacks["media-cover-"+key*64](image)
        QTest.qWait(250)
        art = visual_item(toast,"mediaArtwork")
        self.assertEqual(art.property("current"),"d"*64)
        front = next(item for item in art.childItems() if item.property("key")=="d"*64)
        self.assertEqual(front.property("paintedKey"),"d"*64)
        self.assertEqual(show.call_count,3)
        self.assertEqual(visible,[True])

    def test_spotify_burst_through_coalesced_views(self):
        if __name__ != "__main__":
            subprocess.run([sys.executable, __file__, "MediaUI.test_spotify_burst_through_coalesced_views"],
                           check=True, env=dict(os.environ,QT_QPA_PLATFORM="offscreen",QT_QUICK_BACKEND="software"))
            return
        from control_center_capture import visual_item

        app = QApplication.instance() or QApplication([])
        profile = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(RuntimePanel,"request"))
        panel = RuntimePanel(Mock(),LocalAccess(),profile,Mock(),Mock(),"a"*64)
        self.addCleanup(close_panel,panel)
        panel.timer.stop()
        panel.window.hide()
        panel.preference("mediaSeconds",3)
        host = panel.media
        show = self.enterContext(patch.object(host,"show",wraps=host.show))
        stamp = round(time.time()*1000)
        def view(rev,seq,title,pos,duration,**fields):
            return dict(revision=rev,source="Spotify",token=title,title=title,artist="Band",
                        trackRevision=seq,position=pos,duration=duration,stamp=stamp,
                        status="PLAYING",playing=True) | fields

        # Windows Spotify trace, three skips at 204/407/610 ms. The panel
        # can receive a different subset of the intermediate revisions.
        host.accept(view(1,1,"A",226667,233812))
        host.accept(view(2,1,"A",0,215979))
        host.accept(view(5,1,"A",214545,215979))
        self.assertFalse(host.toast.isVisible())
        # Two MediaPropertiesChanged at 657 ms, duration unavailable until 3829 ms.
        host.accept(view(9,2,"D",0,None))
        self.assertTrue(host.toast.isVisible())
        host.accept(view(10,2,"D",0,None))
        host.accept(view(19,2,"D",1994,245680))
        host.accept(view(20,2,"D",2101,245680,artist="Corrected",token="mixer"))
        self.assertEqual(show.call_count,1)
        self.assertEqual(host.card["artist"],"Corrected")
        # A transient playback status must not freeze the old open card.
        host.accept(view(21,3,"E",None,None,status="CHANGING",playing=False))
        self.assertEqual(host.card["title"],"E")
        self.assertEqual(show.call_count,1)
        host.accept(view(22,3,"E",None,None))
        self.assertEqual(show.call_count,2)

        # The panel learns about revisions 24 and 25 during an in-flight read.
        # The response for 23 must not overwrite E, nor lose the request for 25.
        callbacks = []
        def request(op,fields,callback,key,**kwargs):
            if key not in panel.pending:
                panel.pending[key] = callback
                callbacks.append(callback)
        panel.request = request
        host.sync(23)
        host.sync(24)
        host.sync(25)
        self.assertEqual(len(callbacks),1)
        panel.pending.pop("media-view")(view(23,4,"F",0,None))
        self.assertEqual(host.card["title"],"E")
        self.assertEqual(len(callbacks),2)
        host.toast.dismiss()
        panel.pending.pop("media-view")(view(25,6,"E",0,None))
        self.assertFalse(host.toast.property("closing"))
        self.assertEqual(show.call_count,3)  # E -> F -> ... -> E between reads
        host.accept(view(24,5,"G",0,None))
        host.accept(view(26,6,"E",0,None,cover="demo"))
        QTest.qWait(450)
        self.assertEqual(visual_item(host.toast,"mediaTrackTitle").property("text"),"E")
        self.assertEqual(show.call_count,3)

    def test_external_track_event_order(self):
        # The same notification must result from title-first, timeline-first,
        # missing/invalid timing and a remote start part way through a song.
        from marvin.ui.media import MediaHost
        from types import SimpleNamespace
        def snapshot(seq,position,duration=210000,**extra):
            return dict(trackRevision=seq,source="Spotify",title=str(seq),artist="Band",
                        playing=True,position=position,duration=duration) | extra
        end = snapshot(1,209700)
        new = snapshot(2,0,230000)
        for observations in (
            [end,snapshot(1,0,230000),new],
            [end,snapshot(2,209700),new],
            [end,new],
            [end,snapshot(1,0),snapshot(2,0)],
            [end,snapshot(1,0,230000),snapshot(1,320,230000),snapshot(2,320,230000)],
            [end,snapshot(2,45000,220000)],
            [end,snapshot(2,None,None),new],
        ):
            host = SimpleNamespace(confirmed=None,skip=None)
            events = [MediaHost._notification(host,s,"PLAYING")[0] for s in observations]
            changes = [i for i,event in enumerate(events) if event]
            self.assertEqual(changes,[[s["trackRevision"] for s in observations].index(2)])
            self.assertEqual(events[changes[0]],"track")
            for patch_data in ({},{"cover":"late"},{"volume":22},{"token":"device"},
                               {"album":"remaster"},{"artist":"Band (edited)"},{"title":"Correction"}):
                result = MediaHost._notification(host,observations[-1] | patch_data,"PLAYING")
                self.assertEqual(result,("",0))

    def test_settings_upgrade(self):
        prefs = Preferences.model_validate({"version":1,"assistant":"covas","screen":"Second"})
        from marvin.ui.flight_hotkey import parse_hotkey
        self.assertEqual(prefs.mediaHotkey, "Ctrl+Alt+P")
        self.assertTrue(prefs.mediaPlayerVolumeOSD)
        self.assertFalse(prefs.mediaSystemVolumeOSD)
        for old in (True,False):
            upgraded = Preferences.model_validate({"version":1,"mediaVolumeOSD":old,"assistant":"covas","screen":"Second"})
            self.assertEqual(upgraded,prefs)
            upgraded.mediaSystemVolumeOSD = True
            upgraded.mediaPlayerVolumeOSD = False
            self.assertEqual(Preferences.model_validate_json(upgraded.model_dump_json()),upgraded)
        self.assertEqual(parse_hotkey(prefs.mediaHotkey)[:2], (3,ord("P")))
        self.assertNotIn(prefs.mediaHotkey, (prefs.gameplayHotkey,prefs.hotkey,"Ctrl+Alt+F12"))
        for chord in ("Ctrl+Alt+M","Alt+Shift+M"):
            saved = Preferences.model_validate({"version":1,"mediaHotkey":chord})
            self.assertEqual(Preferences.model_validate_json(saved.model_dump_json()).mediaHotkey,chord)
        self.assertEqual(Preferences.model_validate_json(prefs.model_dump_json()),prefs)

    def test_track_notifications_after_external_pause(self):
        if __name__ != "__main__":
            subprocess.run([sys.executable, __file__, "MediaUI.test_track_notifications_after_external_pause"],
                           check=True, env=dict(os.environ,QT_QPA_PLATFORM="offscreen",QT_QUICK_BACKEND="software"))
            return
        app = QApplication.instance() or QApplication([])
        profile = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(RuntimePanel,"request"))
        panel = RuntimePanel(Mock(),LocalAccess(),profile,Mock(),Mock(),"a"*64)
        self.addCleanup(close_panel, panel)
        panel.timer.stop()
        host = panel.media
        panel.preference("animations", True)
        panel.preference("mediaMotion", True)
        panel.preference("mediaSeconds", 10)
        panel.window.hide()
        toast = host.toast
        events, visibility, frames = [], [], []
        toast.visibleChanged.connect(lambda *_: visibility.append(toast.isVisible()))
        toast.frameSwapped.connect(lambda: frames.append(time.monotonic()))
        self.enterContext(patch.object(host, "show", wraps=host.show))

        def update(playing, title="A", position=37000, **kw):
            old = host.confirmed or {}
            seq = old.get("trackRevision",0) + (title != old.get("title"))
            host.accept(dict(source="player", title=title, token=title, artist="Artist", playing=playing,
                             trackRevision=seq,
                             status="PLAYING" if playing else "PAUSED", revision=host.revision+1,
                             stamp=round(time.time()*1000), position=position, duration=100000) | kw)
            if host.show.call_count > len(events):
                events.append(host.card["reason"])

        update(True)  # attaching to an existing session
        self.assertFalse(toast.isVisible())
        # Automatic Spotify transition, with two separate notifications.
        # The second packet retains the timestamp of the position reset.
        stamp = round(time.time()*1000)
        update(True,position=0,duration=110000,stamp=stamp)
        self.assertFalse(toast.isVisible())
        update(True,"B",0,duration=110000,stamp=stamp)
        self.assertTrue(QTest.qWaitForWindowExposed(toast))
        self.assertEqual(events,["track"])
        update(True,"B",20,duration=110000,stamp=stamp,cover="demo")
        self.assertEqual(events,["track"])
        update(True,"A",37000,duration=100000,stamp=stamp)
        self.assertEqual(events,["track","track"])
        self.assertEqual(visibility,[True])
        host.show.reset_mock()
        events.clear()
        update(False)
        self.assertTrue(QTest.qWaitForWindowExposed(toast))
        card = toast.findChild(QObject, "mediaSurface")
        self.assertEqual(card.property("fraction"), .37)
        QTest.qWait(550)
        before = len(frames)
        self.assertFalse(card.property("moving"))
        QTest.qWait(2050)
        self.assertEqual(len(frames), before)
        for pos in (0, 1000, 37000, 98000, 100000):
            update(False, position=pos)
            self.assertEqual(card.property("fraction"), pos/100000)
        for fields in (dict(stamp=1), dict(duration=None), dict(position=None)):
            update(False, **fields)
            self.assertEqual(card.property("fraction"), -1)
        update(False)
        update(True)
        QTest.qWait(150)
        if not host.reduced:
            self.assertGreater(card.property("flare").toVariant()["strength"], .7)
        update(False)
        self.assertEqual(card.property("fraction"), .37)
        QTest.qWait(45)
        update(True)
        for _ in range(3):
            host.accept(host.data)
            update(True, token="device", volume=32)
        update(False, status="CHANGING")
        host.accept(dict(error="transient", revision=host.revision+1))
        update(True, "A edited", cover="demo", trackRevision=host.confirmed["trackRevision"])
        self.assertEqual(host.card["title"],"A edited")
        self.assertEqual(events, ["pause", "resume", "pause", "resume"])
        toast.dismiss()
        QTest.qWait(80)
        if not host.reduced:
            self.assertTrue(0 < toast.property("exposure") < 1)
        host.send("next", {})
        update(True, "B", 0)
        self.assertEqual(host.card["direction"], 1)
        self.assertFalse(toast.property("closing"))
        QTest.qWait(60)
        host.send("previous", {})
        update(True, "A edited", 0)
        self.assertEqual(host.card["direction"], -1)
        QTest.qWait(20)
        host.send("next", {})
        update(True, "C", 0)
        QTest.qWait(450)
        self.assertEqual(visibility, [True])
        self.assertEqual(card.property("current").property("content")["title"], "C")
        self.assertEqual(events[-3:], ["track"]*3)
        for rate in (.5, 1, 1.5):
            update(True, "C", 87000, rate=rate)
            at = host.card["at"]
            self.assertAlmostEqual(card.positionAt(at+1000), host.card["point"]+1000*rate, delta=.01)
            # Real desktop Spotify publishes playing samples about 4.5 s apart.
            self.assertAlmostEqual(card.positionAt(at+4550),host.card["point"]+4550*rate,delta=.01)
            self.assertEqual(card.positionAt(at+6100), -1)
        ignored = host.revision-1
        update(False, revision=ignored)
        self.assertTrue(host.data["playing"])
        update(True, "C", 87000)
        update(True, "D", 120)
        self.assertEqual(host.card["direction"], 0)
        self.assertEqual(events[-1], "track")
        update(False, "D", 120)
        self.assertEqual(card.property("fraction"), .0012)
        panel.preference("mediaMotion", False)
        update(True, "D", 120)
        self.assertEqual(card.property("blend"), 1)
        self.assertIsNone(card.property("wake"))
        panel.preference("dnd", True)
        self.assertFalse(toast.isVisible())
        panel.preference("mediaMotion", True)
        QTest.qWait(100)
        self.assertIsNone(toast.findChild(QObject, "mediaSurface"))
        before = len(frames)
        with patch.object(host, "prepareCover", wraps=host.prepareCover) as covers:
            for i in range(12):
                update(bool(i%2), cover=str(i%10)*64)
            host.coverReady.emit("a"*64)
            QTest.qWait(750)
            covers.assert_not_called()
        self.assertEqual(len(frames), before)
        panel.preference("dnd", False)
        panel.preference("mediaSeconds", 0)
        update(False)
        self.assertFalse(toast.isVisible())
        panel.preference("mediaSeconds", 3)
        host.accept(dict(sources=[], revision=host.revision+1))
        update(True)
        self.assertEqual(events[-1], "start")
        host.accept(dict(sources=[], revision=host.revision+1))
        QTest.qWait(400)
        self.assertFalse(toast.isVisible())

    def test_shortcuts_hidden(self):
        if __name__ != "__main__":
            subprocess.run([sys.executable, __file__, "MediaUI.test_shortcuts_hidden"], check=True,
                           env=dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software"))
            return
        from marvin.ui.flight_hotkey import parse_hotkey
        from PySide6.QtWidgets import QWidget
        app = QApplication.instance() or QApplication([])
        profile = Path(self.enterContext(tempfile.TemporaryDirectory()))
        request = self.enterContext(patch.object(RuntimePanel, "request"))
        panel = RuntimePanel(Mock(), LocalAccess(), profile, Mock(), Mock(), "a"*64)
        self.addCleanup(close_panel, panel)
        panel.timer.stop()
        panel.window.hide()
        host = panel.media
        native = app.platformName() == "windows" and os.environ.get("GITHUB_ACTIONS") == "true"
        self.assertFalse(host.errors)
        host.assign("mediaMute", "Ctrl+Alt+M")
        host.assign("mediaNext", "Ctrl+Alt+Left")
        self.assertIn("mediaNext", host.errors)
        self.assertEqual(panel.prefs.mediaNext, "Ctrl+Alt+Right")
        for value in (panel.prefs.gameplayHotkey, panel.prefs.hotkey, "Q"):
            host.assign("mediaNext", value)
            self.assertIn("mediaNext", host.errors)
        if native:
            from cockpit_windows import NativeKeys
            keys = NativeKeys()
            self.addCleanup(keys.release)
            fixture = QWidget()
            fixture.setWindowTitle("Media shortcut test")
            fixture.show()
            fixture.activateWindow()
            self.addCleanup(fixture.close)
            QTest.qWait(250)
            self.assertTrue(keys.api.RegisterHotKey(None, 0x3900, 3, ord("Z")))
            try:
                host.assign("mediaNext", "Ctrl+Alt+Z")
                self.assertIn("Windows", host.errors["mediaNext"])
                self.assertEqual(panel.prefs.mediaNext, "Ctrl+Alt+Right")
            finally:
                keys.api.UnregisterHotKey(None, 0x3900)

        def press(field):
            chord = getattr(panel.prefs, field)
            self.assertEqual(host.key.active[field][1], chord)
            request.reset_mock()
            if native:
                self.assertEqual(keys.api.GetForegroundWindow(), int(fixture.winId()))
                keys.chord(0x11, 0x12, parse_hotkey(chord)[1])
                QTest.qWait(160)
            else:
                host.invoke(field, chord)
            self.assertFalse(panel.window.isVisible())
            return [call.args[1] for call in request.call_args_list if call.args[0] == "media"]

        self.assertEqual(press("mediaNext"), [])
        selected = dict(source="a"*32, token="b"*32)
        host.data = selected
        self.assertEqual(press("mediaPrevious"), [])
        host.data = dict(selected, volume=50, caps=["toggle", "previous", "next"])
        target = dict(source=selected["source"], track=selected["token"])
        for field, action in (("mediaNext", "next"), ("mediaPrevious", "previous"), ("mediaToggle", "toggle"),
                              ("mediaLouder", "volume_up"), ("mediaQuieter", "volume_down"), ("mediaMute", "toggle_mute")):
            self.assertEqual(press(field), [dict(target, action=action)])
            if field in ("mediaLouder","mediaQuieter","mediaMute"):
                level = 54 if field == "mediaLouder" else 48
                muted = field == "mediaMute"
                request.call_args.args[2]({"volume":level,"muted":muted})
                self.assertTrue(QTest.qWaitForWindowExposed(host.osd))
                self.assertFalse(host.osd.property("system"))
                self.assertEqual(host.osd.property("level"),level)
                self.assertEqual(host.osd.property("muted"),muted)
                if native:
                    self.assertEqual(keys.api.GetForegroundWindow(), int(fixture.winId()))
        panel.preference("mediaPlayerVolumeOSD",False)
        self.assertFalse(host.osd.isVisible())
        press("mediaLouder")
        panel.preference("mediaPlayerVolumeOSD",True)
        request.call_args.args[2]({"volume":70,"muted":False})
        self.assertFalse(host.osd.isVisible())
        if native:
            # Exercise the actual user32 registrations and WM_HOTKEY path.
            # Only the output device is simulated on the hosted Windows desktop.
            from PySide6.QtCore import QEventLoop, QTimer
            from marvin.ui.volume import UP, DOWN, MUTE
            observed = []
            def endpoint(stop, publish, ready, commands):
                ready()
                while not stop.is_set():
                    key = commands.get()
                    if stop.is_set():
                        return
                    observed.append(key)
                    publish(.59 if key == UP else .55, key == MUTE, True)

            output = host.output
            with patch("marvin.ui.volume.listen",side_effect=endpoint):
                panel.preference("mediaSystemVolumeOSD",True)
                for _ in range(100):
                    if output.registered or host.output_status:
                        break
                    QTest.qWait(20)
                self.assertEqual(set(output.registered.values()),{UP, DOWN, MUTE},host.output_status)
                # Wait for the worker -> Qt readback, not merely for the
                # native message to enter the worker queue.
                loop = QEventLoop()
                deadline = QTimer()
                deadline.setSingleShot(True)
                deadline.timeout.connect(loop.quit)
                confirmations = []
                def confirmed(level, muted):
                    confirmations.append((level, muted))
                    loop.quit()
                output.confirmed.connect(confirmed)
                for index,key in enumerate((UP, DOWN, MUTE),1):
                    keys.chord(key)
                    if len(confirmations) < index:
                        deadline.start(200)
                        loop.exec()
                        deadline.stop()
                    self.assertEqual(confirmations,[(59,False),(55,False),(55,True)][:index])
                    self.assertEqual(observed,[UP, DOWN, MUTE][:index])
                    self.assertTrue(host.osd.isVisible())
                    self.assertTrue(host.osd.property("system"))
                    self.assertEqual(host.osd.property("level"),59 if key == UP else 55)
                    self.assertEqual(host.osd.property("muted"),key == MUTE)
                    self.assertEqual(keys.api.GetForegroundWindow(),int(fixture.winId()))
                panel.preference("mediaSystemVolumeOSD",False)
                self.assertFalse(output.registered)
                self.assertFalse(host.osd.isVisible())
                for key in (UP, DOWN, MUTE):
                    self.assertTrue(keys.api.RegisterHotKey(None,0x3900,0,key))
                    self.assertTrue(keys.api.UnregisterHotKey(None,0x3900))
                print("Volume keys: native WM_HOTKEY, focus and release OK",flush=True)
        host.assign("mediaNext", "Ctrl+Alt+Z")
        self.assertEqual(press("mediaNext"), [dict(target, action="next")])
        host.assign("mediaPrevious", "")
        self.assertNotIn("mediaPrevious", host.key.active)
        close_panel(panel)
        self.assertFalse(host.key.active)
        restarted = RuntimePanel(Mock(), LocalAccess(), profile, Mock(), Mock(), "c"*64)
        self.addCleanup(close_panel, restarted)
        self.assertFalse(restarted.media.errors)
        self.assertEqual(restarted.media.key.active["mediaNext"][1], "Ctrl+Alt+Z")
        self.assertNotIn("mediaPrevious", restarted.media.key.active)

    def test_first_media_frame(self):
        # Keep the native routing suite's first window and Qt caches pristine.
        # Direct Windows CI runs must retain the windows platform plugin.
        case = "MediaUI.test_first_media_frame"
        if __name__ != "__main__" or case not in sys.argv:
            env = os.environ.copy()
            if __name__ != "__main__":
                env.update(QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software")
            subprocess.run([sys.executable, __file__, case], check=True, env=env)
            return
        from PySide6.QtGui import QImage
        from PySide6.QtTest import QSignalSpy
        from control_center_capture import visual_item

        app = QApplication.instance() or QApplication([])
        profile = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(RuntimePanel, "request"))
        panel = RuntimePanel(Mock(), LocalAccess(), profile, Mock(), Mock(), "a"*64)
        self.addCleanup(close_panel, panel)
        panel.timer.stop()
        panel.preference("animations", False)
        w = panel.window
        w.setProperty("firstExposure", False)
        w.setProperty("booting", False)
        w.showNormal()
        w.resize(1268, 924)
        self.assertTrue(QTest.qWaitForWindowExposed(w))
        host = panel.media
        first, late = "a"*64, "b"*64
        image = QImage(128, 128, QImage.Format_RGB32)
        image.fill(0xffff00fa)
        host.covers.images[first] = image
        tones = dict.fromkeys(("base", "glow", "light", "accent"), "#00ff00")

        def track(title, cover):
            host.accept(dict(source="Spotify", title=title, artist="Test", playing=True,
                             status="PLAYING", revision=host.revision+1, cover=cover, tones=tones))

        def frame(expected):
            art = visual_item(w, "mediaArtwork")
            surface = art.parentItem()
            if expected != placeholder:
                front = next(i for i in art.childItems() if i.objectName()=="mediaPicture" and i.property("key"))
                if front.property("paintedKey") != front.property("key"):
                    QSignalSpy(front.paintedKeyChanged).wait(3000)
            swapped = QSignalSpy(w.frameSwapped)
            w.update()
            self.assertTrue(swapped.wait(3000))
            shot = w.grabWindow()

            def pixel(item, x, y):
                point = item.mapToScene(QPointF(item.width()*x, item.height()*y))
                return shot.pixelColor((point*(shot.width()/w.width())).toPoint())

            # Sample inside the contour, clear of the header and controls.
            field = pixel(surface, .02, .38)
            cover = pixel(art, .5, .5)
            self.assertGreater(field.green(), max(field.red(), field.blue())+40, field.name())
            self.assertEqual(cover.name(), expected)
            return shot

        for theme, placeholder in (("covas", "#432b1a"), ("marvin", "#133044")):
            panel.preference("assistant", theme)
            visual_item(w, "systemOverview")
            track("First", first)
            host.toast.present(False)
            self.assertTrue(QTest.qWaitForWindowExposed(host.toast))
            host.toast.hide()
            w.go("media", "", 0)
            loaded_page(w, "MediaPage.qml", "mediaPage")
            frame("#ff00fa")
            w.showMinimized()
            QTest.qWait(0)
            w.showNormal()
            self.assertTrue(QTest.qWaitForWindowExposed(w))
            frame("#ff00fa")
            w.resize(1120, 810)
            frame("#ff00fa")
            track("Second", "")
            frame(placeholder)
            # Complete the real provider callback after the URL has changed.
            with patch.object(panel, "schedule") as schedule:
                track("Second", late)
                frame(placeholder)
                blue = QImage(128, 128, QImage.Format_RGB32)
                blue.fill(0xff00aaff)
                requests = [c for c in schedule.call_args_list if c.args[0]=="media-cover-"+late]
                self.assertEqual(len(requests), 1)
                requests[0].args[2](blue)
            frame("#00aaff")
            page = visual_item(w, "mediaPage")
            page.choose(1)
            page.choose(0)
            frame("#00aaff")
            w.go("overview", "", 0)
            w.resize(1268, 924)
            host.covers.images.pop(late)

    def test_routing(self):
        # Other suites may own a QCoreApplication in the shared test runner.
        if __name__ != "__main__":
            subprocess.run([sys.executable, __file__, "MediaUI.test_routing"], check=True,
                           env=dict(os.environ,QT_QPA_PLATFORM="offscreen",QT_QUICK_BACKEND="software"))
            return
        def find(item,name):
            if item.objectName()==name:
                return item
            for child in item.childItems():
                result=find(child,name)
                if result:
                    return result
        app = QApplication.instance() or QApplication([])
        profile = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with patch.object(RuntimePanel,"request") as request:
            panel = RuntimePanel(Mock(),LocalAccess(),profile,Mock(),Mock(),"a"*64)
            try:
                panel.timer.stop()
                w = panel.window
                w.setProperty("firstExposure",False)
                w.setProperty("booting",False)
                w.setWidth(1280)
                for route in ["overview","modules","tasks","history","settings","media"]:
                    button=find(w.contentItem(),"nav-"+route)
                    self.assertIsNotNone(button,route)
                    button.clicked.emit()
                    QTest.qWait(20)
                    self.assertEqual(w.property("page"),route)
                def media_page():
                    # Wait for publication and the actual entrance animation,
                    # not an assumed incubation/frame duration. Row coordinates
                    # must not be sampled while pageOffset is still moving.
                    import time
                    from PySide6.QtQml import QQmlExpression, qmlContext
                    page = loaded_page(w, "MediaPage.qml", "mediaPage")
                    settled = QQmlExpression(qmlContext(w), w, "!pageEnter.running")
                    deadline = time.monotonic() + 5
                    while not settled.evaluate()[0] and time.monotonic() < deadline:
                        QTest.qWait(10)
                    self.assertFalse(settled.hasError(), settled.error().toString())
                    self.assertTrue(settled.evaluate()[0])
                    QTest.qWait(0)
                    return page
                page = media_page()
                page.choose(1)
                page.setProperty("period",1)
                page.setProperty("offset",25)
                page.go("list","artists","Исполнители",{})
                page.setProperty("offset",25)
                rows = [{"id":f"{n:032x}","name":f"Артист {n}","ms":65000,"count":1} for n in range(25)]
                ranking = dict(rows=rows,section="artists",size=50,offset=25,count=50,unique=50,ms=3250000)
                panel.media.results.emit(ranking)
                QTest.qWait(320)
                scroll = w.findChild(QObject,"pageScroll")
                scroll.setProperty("contentY",320)
                row=find(w.contentItem(),"mediaRow7")
                self.assertIsNotNone(row)
                row_y = row.mapToScene(row.boundingRect().center()).y()
                for repeat in range(3):
                    updated = [dict(item,ms=65000+1000*repeat) for item in rows]
                    panel.media.results.emit(dict(ranking,rows=updated))
                    QTest.qWait(40)
                    self.assertIs(find(w.contentItem(),"mediaRow7"),row)
                    self.assertAlmostEqual(row.mapToScene(row.boundingRect().center()).y(),row_y,places=1)
                    self.assertEqual(scroll.property("contentY"),320)
                page.go("detail","albums","Артист 1",{"artists":rows[1]["id"]})
                panel.media.results.emit(dict(count=1,ms=65000,rows=[]))
                self.assertEqual(scroll.property("contentY"),0)
                page.choose(2)
                page.choose(1)
                QTest.qWait(40)
                self.assertEqual(page.property("mode"),"detail")
                self.assertEqual(page.property("caption"),"Артист 1")
                self.assertEqual(page.property("period"),1)
                page.back()
                panel.media.results.emit(ranking)
                QTest.qWait(90)
                self.assertEqual(scroll.property("contentY"),320)
                self.assertEqual(page.property("section"),"artists")
                page.choose(0)
                page.choose(1)
                panel.media.results.emit(ranking)
                QTest.qWait(60)
                self.assertEqual(scroll.property("contentY"),320)
                w.go("tasks","",0)
                QTest.qWait(50)
                w.go("media","",0)
                page=media_page()
                self.assertEqual(page.property("tab"),1)
                self.assertEqual(page.property("period"),1)
                self.assertEqual(page.property("mode"),"list")
                self.assertEqual(page.property("offset"),25)
                self.assertEqual(scroll.property("contentY"),320)
                page.periodAt(3,"")
                panel.media.results.emit(dict(ranking,rows=rows[:2],offset=0,size=2))
                QTest.qWait(90)
                self.assertEqual(scroll.property("contentY"),320)
                self.assertEqual(page.property("period"),3)
                page.back()
                self.assertEqual(page.property("period"),1)
                self.assertEqual(page.property("offset"),25)
                page.choose(2)
                find(w.contentItem(),"clearMusic").clicked.emit()
                QTest.qWait(80)
                notice = find(w.contentItem(),"mediaDeletionNotice")
                self.assertIsNotNone(notice)
                self.assertEqual(notice.property("text"),"Вся история прослушиваний текущего профиля, включая статистику, рейтинги и итоги года, будет удалена. Ранее созданные резервные копии не будут изменены.")
                QTest.keyClick(w,Qt.Key_Escape)
                QTest.qWait(80)
                original = panel.prefs.mediaHotkey
                with patch.object(panel.media.key,"set",side_effect=ValueError("Сочетание занято")):
                    panel.media.hotkey("Ctrl+Alt+Z")
                self.assertEqual(panel.prefs.mediaHotkey,original)
                self.assertEqual(page.property("notice"),"Сочетание занято")
                for profile in ("marvin","covas"):
                    panel.preference("assistant",profile)
                    panel.media.show(False,True)
                    QTest.qWait(40)
                    self.assertTrue(panel.media.toast.flags() & Qt.WindowTransparentForInput)
                    self.assertTrue(panel.media.toast.flags() & Qt.WindowDoesNotAcceptFocus)
                    panel.media.show(True,True)
                    QTest.qWait(50)
                    self.assertTrue(panel.media.player.isVisible())
                    self.assertFalse(panel.media.toast.isVisible())
                    volume = find(panel.media.player.contentItem(),"mediaVolume")
                    updates = []
                    volume.setValue.connect(updates.append)
                    initial = volume.property("value")
                    step = 1 if initial < .8 else -1
                    for _ in range(4):
                        volume.adjust(step)
                    self.assertAlmostEqual(volume.property("shown"),initial+.1*step)
                    QTest.qWait(120)
                    self.assertEqual(len(updates),1)
                    self.assertAlmostEqual(updates[0],initial+.1*step)
                    volume.adjust(step)
                    volume.setProperty("bindingKey","different/device")
                    QTest.qWait(100)
                    self.assertEqual(len(updates),1)
                    self.assertEqual(volume.property("pending"),-1)
                    panel.media.restore()
                page.choose(0)
                QTest.qWait(80)
                sources = [dict(id=str(n)*32,label=name) for n,name in enumerate(("Spotify","MSEdge","LocalPlayer"))]
                player = panel.media.player
                for n, source in enumerate(sources):
                    panel.media.accept(dict(source=source["id"],sources=sources,automatic=n==0,token="d"*32,
                                            title="Song",volume=20+n,caps=["play"],revision=n))
                    if not n:
                        panel.media.show(True,False)
                    QTest.qWait(120)
                    button=find(player.contentItem(),"mediaSource")
                    self.assertEqual(button.property("name"),source["label"])
                    main_button = find(w.contentItem(),"mediaSource")
                    self.assertEqual(main_button.property("name"),source["label"])
                    self.assertEqual(main_button.property("automatic"),n==0)
                    button.clicked.emit()
                    QTest.qWait(120)
                    switch = sources[(n+1)%3]["id"]
                    self.assertEqual(button.property("automatic"),n==0)
                    selected = find(player.contentItem(),"mediaChoice"+str(0 if n==0 else n+1))
                    self.assertTrue(selected.property("chosen"))
                    choice=find(player.contentItem(),"mediaChoice"+str(1+(n+1)%3))
                    self.assertIsNotNone(choice)
                    choice.clicked.emit()
                    self.assertEqual(request.call_args.args[1],dict(action="select",source=switch))
                    QTest.qWait(80)
                button.clicked.emit()
                QTest.qWait(120)
                find(player.contentItem(),"mediaChoice0").clicked.emit()
                self.assertEqual(request.call_args.args[1],dict(action="select",source=""))
                # Hold one IPC read while changing tracks. Loading the old
                # cover must never block the UI or repaint it over the new one.
                from marvin.ui.panel import QML
                release=threading.Event()
                started=threading.Event()
                old,new="a"*64,"b"*64
                jpeg=base64.b64encode((QML/"media/demo.jpg").read_bytes()).decode()
                calls=[]
                def fetch(*args,digest,**kwargs):
                    calls.append((digest,threading.get_ident()))
                    if digest==old:
                        started.set()
                        release.wait(5)
                    return {"jpeg":jpeg}
                with patch("marvin.core.ipc.request",side_effect=fetch):
                    try:
                        panel.media.accept(dict(panel.media.data,cover=old))
                        self.assertTrue(started.wait(2))
                        panel.media.accept(dict(panel.media.data,cover=new))
                        self.assertFalse(panel.media.prepareCover(new))
                        # Even a backlog of covers must leave room for the next view.
                        delivered = []
                        panel.schedule("media-view",lambda: "next",delivered.append,
                                       operation="media",action="view")
                        for _ in range(100):
                            QTest.qWait(10)
                            if delivered:
                                break
                        self.assertEqual(delivered,["next"])
                        self.assertEqual(len(calls),1)
                        self.assertNotEqual(calls[0][1],threading.get_ident())
                        art=find(player.contentItem(),"mediaArtwork")
                        self.assertEqual(art.property("current"),new)
                    finally:
                        release.set()
                    for _ in range(100):
                        QTest.qWait(20)
                        if new in panel.media.covers.images:
                            break
                    self.assertTrue(panel.media.prepareCover(new))
                    self.assertEqual([digest for digest,_ in calls],[old,new])
                    self.assertEqual(art.property("current"),new)
                panel.media.restore()
                panel.media.accept(dict(panel.media.data,playing=True))
                self.assertTrue(panel.media.toast.isVisible())
                panel.media.accept(dict(panel.media.data,source=sources[0]["id"],playing=False))
                self.assertEqual(panel.media.card["source"],sources[0]["id"])
                self.assertFalse(panel.media.toast.property("closing"))
                panel.media.accept(dict(sources=[],revision=panel.media.revision+1))
                QTest.qWait(350)
                self.assertFalse(panel.media.toast.isVisible())
                self.assertFalse(any(c.args and c.args[0]=="media" and c.args[1]["action"] in
                                     {"collect","play","volume","delete"} for c in request.call_args_list))
            finally:
                close_panel(panel)
                app.processEvents()


if __name__ == "__main__":
    unittest.main()
