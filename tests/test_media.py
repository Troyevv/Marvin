import asyncio
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from PySide6.QtGui import QImage
from pydantic import ValidationError

from marvin.core.ipc import MediaRequest
from marvin.core.storage import Store
from marvin.media import audio, games, history, palette
from marvin.media.service import Media


class Library(unittest.TestCase):
    def setUp(self):
        self.profile = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = Store(self.profile, "media")
        self.addCleanup(lambda: self.store.close())
        self.start = int(datetime(2025, 12, 31, 23, 59, 55).timestamp()*1000)
        self.track = dict(title="Трек 🎧", artist="А", album="Б", duration=60000)
        self.game = "Elite Dangerous", 210, 135

    def test_intervals(self):
        observer = history.Observer()
        def event(at, pos, playing=True, game=self.game):
            return observer.observe(self.store, self.track, playing, pos, self.start+at, game)
        self.assertFalse(event(0, 0))
        self.assertTrue(event(3000, 3000))
        self.assertFalse(event(3000, 3000))
        self.assertFalse(event(4000, 21000))
        self.assertTrue(event(6000, 23000))
        self.assertFalse(event(7000, 24000, False))
        self.assertFalse(event(9000, 24000))
        self.assertTrue(event(10000, 25000, game=None))
        self.assertFalse(event(30000, 45000))
        for period in ("day", "week", "month", "year", "all"):
            view = history.report(self.store, period, "2025-12-31")
            self.assertEqual(view["ms"], 6000 if period in {"all","week"} else 4000)
            self.assertEqual(view["count"], 1)
            for name in ("months", "weekdays", "hours"):
                self.assertEqual(sum(view[name]), view["ms"])
        self.assertEqual(history.report(self.store, "year","2026-01-01")["ms"], 2000)
        self.store.close()
        self.store = Store(self.profile, "media")
        view = history.report(self.store, "all")
        self.assertEqual(view["games"][0]["ms"], 5000)
        self.assertEqual(view["years"], [2026, 2025])
        self.assertEqual(view["records"][0]["ms"], 4000)
        self.assertEqual(view["records"][1]["ms"], 6000)

    def test_overlap_ranking_detail_and_deletion(self):
        for title, offset in (("Beta",0),("Alpha",1000)):
            observer = history.Observer()
            for pos in (0,3000):
                observer.observe(self.store,self.track | dict(title=title),True,pos,self.start+offset+pos)
        view = history.report(self.store,"all")
        self.assertEqual((view["ms"],view["count"],view["unique"]), (4000,2,2))
        self.assertEqual([x["name"] for x in view["tracks"]], ["Alpha","Beta"])
        for section in ("artists","albums","tracks"):
            first = view[section][0]
            detail = history.report(self.store,"all",filters={section:first["id"]})
            self.assertEqual(detail["ms"], first["ms"])
        self.store.run(history.clear)
        self.assertFalse(history.report(self.store,"all")["years"])

    def test_repeat_and_disabled(self):
        observer = history.Observer()
        for i, pos in enumerate((56000,58000,0,2000)):
            observer.observe(self.store,self.track,True,pos,self.start+i*2000,repeat=True)
        self.assertEqual(history.report(self.store,"all")["count"],2)
        self.store.run(lambda db: db.execute("UPDATE settings SET collecting=0"))
        self.assertFalse(observer.observe(self.store,self.track,True,4000,self.start+8000))
        self.assertEqual(history.report(self.store,"all")["ms"],4000)

    def test_game_profiles(self):
        path, title = games.profile(r"C:\Games\Local.exe","Игра")
        self.assertEqual(games.match(path.upper(),{path:title}), title)
        self.assertIsNone(games.match(r"D:\Local.exe",{path:title}))
        self.assertEqual(games.match("ForzaHorizon5.exe",{}), "Forza Horizon 5")
        with self.assertRaises(ValueError):
            games.profile(r"\\other\files\game.exe", "network")

    def test_no_network_and_panel_auth(self):
        with self.assertRaises(ValidationError):
            MediaRequest(op="media",action="delete")
        with patch("socket.create_connection",side_effect=AssertionError):
            result = asyncio.run(Media(self.store).handle(MediaRequest(op="media", action="report", panel_token="a"*64)))
        self.assertFalse(result["rows"])

    def test_ambiguous_mixer(self):
        with patch.object(audio,"candidates",return_value=[(1,"a",1),(2,"b",2)]), patch.object(audio,"invoke") as call:
            self.assertIsNone(audio.mixer("Spotify.exe","mute",1,"a"))
            call.assert_not_called()

    def test_palette(self):
        image = QImage(48,48,QImage.Format_RGB32)
        image.fill(0xffffffff)
        self.assertEqual(palette.tones(image)["accent"], "#c9c9c9")
        for i in range(5):
            for j in range(48):
                image.setPixel(i,j,0xffff0000)
        self.assertNotEqual(palette.tones(image)["accent"], "#c9c9c9")
        path = self.profile / "local.png"
        image.save(str(path))
        data = path.read_bytes()
        self.assertEqual(palette.decode(data), palette.decode(data))
        self.assertTrue(palette.decode(data)[1])
        self.assertEqual(palette.decode(b"invalid"), ("",b"",{}))
