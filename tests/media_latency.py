"""Measure the shipped Qt surfaces. Run each revision in its own process."""
import base64
import json
import math
import statistics
import sys
import tempfile
import time
from pathlib import Path
from threading import Event
from unittest.mock import Mock, patch

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

from marvin.mcp.access import LocalAccess
from marvin.media.palette import decode
from marvin.ui.panel import RuntimePanel, QML


def wait(ms):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def now():
    return time.perf_counter()*1000


def summary(values):
    data = sorted(values)
    return dict(n=len(data), median=round(statistics.median(data), 2),
                p95=round(data[math.ceil(.95*len(data))-1], 2), max=round(max(data), 2))


def measure(tmp):
    images, states, timings = {}, [], {}
    for i, name in enumerate(("demo", "moon", "flight", "tide")):
        path = QML / f"media/{name}.jpg"
        data = path.read_bytes()
        t = now()
        digest, jpeg, tones = decode(data)
        timings.setdefault("decode_palette", []).append(now()-t)
        images[digest] = base64.b64encode(jpeg).decode()
        states.append(dict(source="s"*32, token=str(i)*32, title=name, playing=True,
                           artist="Artist", album="Album", cover=digest, tones=tones,
                           volume=62, caps=["seek","pause","next","previous"], revision=i+1,
                           position=12000, duration=245000, sources=[dict(id="s"*32,label="Spotify")]))
    panel = RuntimePanel(Mock(),LocalAccess(),tmp,Event(),Event(),"a"*64)
    panel.timer.stop()
    panel.window.hide()
    panel.preference("animations",True)
    panel.preference("mediaMotion",True)
    media = panel.media
    window = media.player
    state = states[0]
    panel.media_dirty = Event()
    frames, hidden, hidden_frames, accept, closes = [], [], [], [], []
    visible_frames = []
    def swapped():
        stamp = now()
        frames.append(stamp)
        if window.property("exposure") > .01:
            visible_frames.append(stamp)
    window.frameSwapped.connect(swapped)
    toast_frames = []
    def toast_swapped():
        hidden_frames.append(now())
        if media.toast.property("exposure") > .01:
            toast_frames.append(hidden_frames[-1])
    media.toast.frameSwapped.connect(toast_swapped)
    media.changed.connect(lambda:accept.append(now()))
    window.visibleChanged.connect(lambda *_:closes.append(now()) if not window.isVisible() else None)

    def request(op, fields=None, callback=None, **kw):
        if op == "panel_events":
            media.sync(state["revision"])
        if op == "media" and fields["action"] == "view":
            callback(snapshot(state))
    panel.request = request
    def snapshot(data):
        seq = media.data.get("trackRevision",0) + (data["title"] != media.data.get("title"))
        return dict(data, revision=media.data.get("revision",0)+1, trackRevision=seq)
    def publish(data):
        media.accept(dict(snapshot(data), stamp=round(time.time()*1000), duration=data["duration"]+data["revision"]))
    publish(state)

    def sample(key, value):
        timings.setdefault(key, []).append(value)

    def cover(*_, digest, **kw):
        hidden.append(now())
        return {"jpeg":images[digest]}

    def intervals(start, end):
        for a,b in zip(frames[start:end],frames[start+1:end]):
            sample("frame_interval", b-a)

    try:
        with patch("marvin.core.ipc.request",side_effect=cover):
            wait(150)
            for i in range(8):
                idx = len(frames)
                shown = len(visible_frames)
                t = now()
                media.toggle()
                sample("open_call", now()-t)
                wait(440)
                sample("first_swap",frames[idx]-t)
                sample("first_visible",visible_frames[shown]-t)
                intervals(idx,len(frames))
                begin = len(frames)
                state = states[(i+1)%4]
                t = now()
                publish(state)
                sample("track_call",now()-t)
                wait(480)
                sample("track_first_swap",frames[begin]-t)
                intervals(begin,len(frames))
                t = now()
                media.toggle()
                wait(300)
                assert not window.isVisible()
                sample("closed",closes[-1]-t)
            # Separate pixel probe so grabWindow cannot bias frame pacing.
            media.toggle()
            wait(480)
            for i in range(4):
                previous = window.grabWindow()
                state = states[(i+1)%4]
                t = now()
                publish(state)
                for attempt in range(50):
                    wait(10)
                    image = window.grabWindow()
                    x,y = round(image.width()*.21), round(image.height()*.48)
                    if image.pixelColor(x,y) != previous.pixelColor(x,y):
                        sample("cover_first_pixel",now()-t)
                        break
                else:
                    raise AssertionError("cover did not change")
                wait(470)
            # Real panel timer, zero-latency transport to isolate the notification path.
            panel.timer.start()
            for i in range(8):
                wait(90+53*i)
                state = states[(i+1)%4]
                t = now()
                panel.media_dirty.set()
                before = len(accept)
                for _ in range(260):
                    wait(5)
                    if len(accept)>before:
                        break
                assert len(accept)>before
                sample("published_to_ui",accept[-1]-t)
            panel.timer.stop()
            media.toggle()
            wait(400)
            for i in range(4):
                state = states[(i+1)%4]
                t = now()
                shown = len(toast_frames)
                publish(state)
                for _ in range(90):
                    wait(10)
                    if len(toast_frames)>shown:
                        break
                assert media.toast.isVisible()
                sample("toast_visible", toast_frames[shown]-t)
                media.toast.hide()
                wait(60)
            initial = len(frames)+len(hidden_frames),len(hidden)
            panel.preference("mediaSeconds",0)
            for i in range(12):
                publish(states[i%4])
                wait(60)
            idle = [len(frames)+len(hidden_frames)-initial[0],len(hidden)-initial[1]]
            assert idle == [0,0],idle
            return dict(platform=panel.app.platformName(), source="baseline" if ".media-baseline" in str(QML) or "base773" in str(QML) else "candidate",
                        hidden_frames_and_cover_requests=idle,
                        ms={k:summary(v) for k,v in timings.items()})
    finally:
        panel.close()


if __name__=="__main__":
    app = QApplication([])
    with tempfile.TemporaryDirectory() as folder:
        report = measure(Path(folder))
    if Path(sys.argv[1]).name in {"773.json", "current.json"}:
        assert report["source"] == ("baseline" if Path(sys.argv[1]).stem == "773" else "candidate")
    result=json.dumps(report,indent=2)
    print(result)
    Path(sys.argv[1]).write_text(result,encoding="utf-8")
