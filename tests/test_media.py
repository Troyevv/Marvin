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


class VolumeKeys(unittest.TestCase):
    def test_only_three_keys_and_atomic_release(self):
        from queue import SimpleQueue
        from unittest.mock import Mock, call
        from marvin.ui import volume as v
        api = Mock()
        monitor = v.OutputMonitor(None)
        monitor.commands = SimpleQueue()
        token = monitor.stop = object()
        messages = []
        monitor.status.connect(messages.append)
        with patch.object(v.c, "windll", create=True) as win:
            win.user32 = api
            monitor.register(token,True)
            api.RegisterHotKey.assert_not_called()
            monitor.capture = True
            api.RegisterHotKey.side_effect = [True,True,False]
            monitor.register(token,True)
            base = monitor.base
            self.assertEqual(api.RegisterHotKey.call_args_list, [
                call(None,base,0x4000,0xAD),call(None,base+1,0,0xAE),call(None,base+2,0,0xAF)])
            self.assertEqual(api.UnregisterHotKey.call_args_list,[call(None,base),call(None,base+1)])
            self.assertFalse(monitor.registered)
            self.assertTrue(messages[-1])
            api.RegisterHotKey.side_effect = None
            monitor.register(token,True)
            self.assertFalse(messages[-1])
            self.assertFalse(monitor.hotkey(base,0xAD<<16))
            self.assertFalse(monitor.hotkey(monitor.base,0xAD<<16 | 2))
            self.assertFalse(monitor.hotkey(monitor.base,0xB0<<16))
            for identifier, key in monitor.registered.items():
                self.assertTrue(monitor.hotkey(identifier,key<<16))
                self.assertEqual(monitor.commands.get_nowait(),key)
            monitor.register(object(),False)
            self.assertEqual(len(monitor.registered),3)
            monitor.register(token,False)
            self.assertFalse(monitor.registered)
            self.assertFalse(monitor.hotkey(monitor.base,0xAD<<16))
            self.assertTrue(monitor.commands.empty())
            self.assertEqual(api.UnregisterHotKey.call_count,5)
            api.SetWindowsHookExW.assert_not_called()

    def test_endpoint_step_mute_and_no_callback_echo(self):
        from marvin.ui import volume as v
        from unittest.mock import Mock
        device = object()
        external = Mock()
        callback = v.EndpointCallback(external)
        writes = []
        def change(obj,slot,*args):
            self.assertIs(obj,device)
            writes.append(slot)
            self.assertEqual(bytes(args[-1].contents),bytes(v.CONTEXT))
            if slot == 14:
                self.assertEqual(args[0].value,0)
        with patch.object(v,"invoke",side_effect=change), patch.object(v,"out") as get:
            get.side_effect = [v.UInt(1),v.Float(.61),v.UInt(0)]*3
            for key in (v.UP,v.DOWN,v.MUTE):
                level, mute = v.adjust(device,key)
                self.assertAlmostEqual(level,.61)
                self.assertFalse(mute)
            self.assertEqual(writes,[17,14,18,14,14])
            with self.assertRaises(ValueError):
                v.adjust(device,0xB3)
        data = v.VolumeNotification(context=v.CONTEXT,level=.61,muted=False)
        callback.notify(None,v.c.pointer(data))
        external.assert_not_called()
        data = v.VolumeNotification(level=.42,muted=True)
        callback.notify(None,v.c.pointer(data))
        callback.notify(None,v.c.pointer(data))
        external.assert_called_once()


class Library(unittest.TestCase):
    def setUp(self):
        self.profile = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = Store(self.profile, "media")
        self.addCleanup(lambda: self.store.close())
        self.start = int(datetime(2025, 12, 31, 23, 59, 55).timestamp()*1000)
        self.track = dict(title="Трек 🎧", artist="А", album="Б", duration=60000)
        self.game = "Elite Dangerous", 210, 135

    def test_continuous_playback_steam_switch_and_manual_fallback(self):
        from unittest.mock import Mock
        first, second = ("One", 10, "a"), ("Two", 20, "b")
        games_seen = [None, first, first, second, second, None, None, first, ("One", 10, "new")]
        steam = Mock(side_effect=games_seen)
        media = Media(self.store, local_game=steam)
        observer = history.Observer()
        with patch.object(games, "foreground", side_effect=[None, ("Two", 42, 17), ("Two", 42, 17)]) as manual:
            for index in range(len(games_seen)):
                t = index * 3000
                observer.observe(self.store, self.track, True, t, self.start + t, media.current_game())
        self.assertEqual(manual.call_count, 3)
        report = history.report(self.store, "all")
        self.assertEqual((report["ms"], report["count"]), (24000, 1))
        self.assertEqual({row["name"]: row["ms"] for row in report["games"]}, {"One": 3000, "Two": 6000})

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

    def test_wire_round_trip_with_defaults(self):
        from marvin.core.ipc import Request
        for action in ("view","report","collect","delete","select","games","play","volume"):
            request = Request(version=1,nonce="1"*32,id="2"*32,proof="a"*64,
                              command=dict(op="media",action=action,panel_token="b"*64))
            self.assertEqual(Request.model_validate_json(request.model_dump_json()),request)

    def test_restart_unknown_and_replayed_progress(self):
        for start in (0, 100000):
            obs = history.Observer()
            for at in (0, 4000, 4000, 2000, 5000):
                obs.observe(self.store,self.track,True,at,self.start+start+at)
            obs.observe(self.store,self.track,True,None,self.start+start+6000)
            obs.observe(self.store,self.track,True,7500,self.start+start+7500)
        data = history.report(self.store,"all")
        self.assertEqual((data["count"],data["ms"]),(2,10000))

    def test_selected_identity_and_stale_command(self):
        from unittest.mock import AsyncMock, Mock
        service = Media(self.store)
        service.wake, service.lock = asyncio.Event(), asyncio.Lock()
        first, second = Mock(), Mock()
        service.sessions = [first, second]
        service.manager = Mock()
        service.manager.get_sessions.return_value = [first.source,second.source]
        for i, item in enumerate(service.sessions):
            item.id = str(i)*32
            item.token = "f"*32
            item.dirty = False
            item.control = AsyncMock(return_value=True)
        service.selected = first.id
        def run(action, target=first, track=first.token, **fields):
            return asyncio.run(service.command(MediaRequest(op="media",action=action,source=target.id,
                track=track,panel_token="b"*64,**fields)))
        self.assertIn("error",run("next",second))
        self.assertIn("error",run("next",track="e"*32))
        self.assertEqual(run("next"),{})
        self.assertEqual(run("select",second),{})
        self.assertIn("error",run("play"))
        second.dirty=False
        service.manager.get_sessions.return_value=[first.source]
        self.assertIn("error",run("mute",second,value=1))
        first.control.assert_awaited_once()
        second.control.assert_not_awaited()
        self.assertTrue(run("collect",value=1)["collecting"])
        self.assertIn("games",run("add_game",executable="C:/Games/Test.exe",title="Test"))
        self.assertFalse(run("collect",value=0)["collecting"])
        self.assertFalse(run("delete")["collecting"])
        self.assertEqual(len(service.games),1)

    def test_local_session_offline(self):
        from datetime import UTC, timedelta
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, Mock
        from marvin.media.service import Session

        media = Media(self.store)
        media.collecting = True
        source = Mock(source_app_user_model_id="Spotify.exe")
        source.try_get_media_properties_async = AsyncMock(return_value=SimpleNamespace(
            title="Океан 🎧", artist="Ирина", album_title="Берег", thumbnail=None))
        info = source.get_playback_info.return_value
        info.playback_type = 1
        info.playback_rate = 1.
        info.playback_status.name = "PLAYING"
        info.auto_repeat_mode = None
        info.is_shuffle_active = None
        session = Session(source, media)
        self.addCleanup(session.events.close)
        media.sessions = [session]
        args = source.get_timeline_properties.return_value
        args.start_time, args.end_time = timedelta(), timedelta(minutes=3)
        media.selected = session.id
        media.manager = Mock()
        media.manager.get_sessions.return_value = [source]
        # On Windows the event loop creates a loopback socket pair at setup.
        # Deny every connect during sampling, including accidental local requests.
        loop = self.enterContext(asyncio.Runner())
        with (patch("socket.socket.connect",side_effect=AssertionError) as connect,
              patch.object(audio,"mixer",return_value=None) as mixer,
              patch.object(games,"foreground",return_value=None)):
            for second in (0,2,2,5):
                args.last_updated_time = datetime.fromtimestamp(self.start/1000+second,UTC)
                args.position = timedelta(seconds=second)
                with patch("marvin.media.service.time.time",return_value=self.start/1000+second):
                    loop.run(media.sample())
            self.assertEqual(media.view["title"],"Океан 🎧")
            self.assertIsNone(media.view["volume"])
            self.assertNotIn("shuffle",media.view["caps"])
            self.assertNotIn("repeat",media.view["caps"])
            self.assertEqual(media.view["position"],5000)
            self.assertEqual(history.report(self.store,"all")["ms"],5000)
            mixer.assert_called_once()
            source.try_get_media_properties_async.assert_awaited_once()
            media.manager.get_sessions.return_value=[]
            loop.run(media.sample())
            self.assertNotIn("source",media.view)
            self.assertNotIn("volume",media.view)
            connect.assert_not_called()

    def test_page_boundary_and_game_attribution(self):
        for i in range(27):
            observer = history.Observer()
            for at in (0,2000):
                observer.observe(self.store,self.track | dict(title=f"Song {i:02}"),True,at,
                                 self.start+i*3000+at,(self.game[0],i,at if i else 0))
        data = history.report(self.store,"all",offset=25)
        self.assertEqual([x["name"] for x in data["rows"]],["Song 25","Song 26"])
        self.assertEqual(data["games"][0]["ms"],2000)
        self.assertEqual(data["unique"],27)
        self.assertEqual(data["size"],27)

    def test_core_audio_shared_success_is_not_a_failure_or_unique_pid(self):
        import ctypes
        from unittest.mock import Mock
        # A foreign multi-process session after Spotify used to discard
        # the whole scan. Verify signed HRESULT handling at the vtable.
        table = (audio.Ptr * 15)()
        target = ctypes.pointer(ctypes.cast(table, ctypes.POINTER(audio.Ptr)))
        for result, expected in ((0, 42), (audio.AUDCLNT_S_NO_SINGLE_PROCESS, None), (-1, OSError)):
            def get_pid(_obj, value):
                value.contents.value = 42
                return result
            call = Mock(return_value=get_pid)
            with patch.object(ctypes, "WINFUNCTYPE", return_value=call, create=True):
                if expected is OSError:
                    with self.assertRaises(OSError):
                        audio.session_pid(target)
                else:
                    self.assertEqual(audio.session_pid(target), expected)
                    if expected is None:
                        with patch.object(audio,"matches",return_value=False):
                            self.assertIsNone(audio.session_pid(target,"unrelated.exe"))
                        with patch.object(audio,"matches",return_value=True):
                            with self.assertRaises(audio.SharedAudio):
                                audio.session_pid(target,"player.exe")
        reasons = []
        with patch.object(audio,"candidates",side_effect=audio.SharedAudio):
            self.assertIsNone(audio.mixer("player.exe","mute",1,reasons=reasons))
        self.assertIn("Общий поток",reasons[0])

    def test_device_process_and_ambiguous_audio_changes(self):
        from unittest.mock import Mock
        volume = object()
        token = ("device-A/session-1", 42, 17)
        active = (volume,token,42)
        reasons = []
        process = Mock()
        process.create_time.return_value = 17
        with (patch.object(audio,"candidates",return_value=[active]) as sessions,
              patch.object(audio,"matches",return_value=True),
              patch.object(audio.psutil,"Process",return_value=process),
              patch.object(audio,"invoke") as writes, patch.object(audio,"out",return_value=audio.Float(.67))):
            for expected, live in ((token,[]),(token,[active,active]),
                                   (("device-B/session-1",42,17),[active])):
                sessions.return_value = live
                self.assertIsNone(audio.mixer("Spotify.exe","mute",1,expected,reasons=reasons))
            self.assertEqual(len(set(reasons)),3)
            process.create_time.return_value = 18
            self.assertIsNone(audio.mixer("Spotify.exe","volume",47,token))
            writes.assert_not_called()
            process.create_time.return_value = 17
            self.assertEqual(audio.mixer("Spotify.exe","volume",67,token)[1],67)
            obj, method, value, _ = writes.call_args.args
            self.assertIs(obj,volume)
            self.assertEqual(method,3)
            self.assertAlmostEqual(value.value,.67,places=5)
            audio.mixer("Spotify.exe","mute",1,token)
            self.assertEqual(writes.call_args.args[:2],(volume,5))
            for action, expected in (("volume_up", .695), ("volume_down", .645), ("toggle_mute", 0)):
                audio.mixer("Spotify.exe", action, expected=token)
                self.assertAlmostEqual(writes.call_args.args[2].value, expected, places=5)

    def test_revision_notification_only_on_change(self):
        from threading import Event
        dirty = Event()
        service = Media(self.store,dirty)
        service.publish({"source":"A"})
        self.assertTrue(dirty.is_set())
        dirty.clear()
        service.publish({"source":"A"})
        self.assertFalse(dirty.is_set())
        service.publish({"source":"B"})
        self.assertTrue(dirty.is_set())

    def test_selected_track_published_before_background_artwork(self):
        from unittest.mock import AsyncMock, Mock
        service = Media(self.store)
        first, second = Mock(id="a", track={}), Mock(id="b", track={})
        service.sessions = [second, first]
        service.selected = first.id
        service.manager = Mock()
        service.manager.get_sessions.return_value = [second.source, first.source]
        first.read = AsyncMock(return_value={"source":"a", "title":"A"})
        observed = []
        async def slow_read(*args):
            observed.append(service.view.get("title"))
            second.track = {"title":"B"}
            return {}
        second.read = slow_read
        with patch.object(games,"foreground",return_value=None):
            asyncio.run(service.sample())
        self.assertEqual(observed,["A"])
        self.assertEqual(service.view["sources"][0]["title"],"B")

    def test_application_identity_uses_exact_executable_package_or_window(self):
        from unittest.mock import Mock
        process = Mock()
        process.name.return_value = "engine.exe"
        with (patch.object(audio.psutil,"Process",return_value=process),
              patch.object(audio,"process_app_id",return_value="") as package,
              patch.object(audio,"window_app_ids",return_value={"engine.profile.one"}) as windows):
            self.assertTrue(audio.matches("ENGINE.EXE",22))
            self.assertFalse(audio.matches("Other.exe",22))
            self.assertTrue(audio.matches("Engine.Profile.One",22))
            self.assertFalse(audio.matches("Engine.Profile.Two",22))
            windows.return_value.add("engine.profile.two")
            self.assertFalse(audio.matches("Engine.Profile.One",22))
            package.return_value = "Vendor.Player_123!App"
            self.assertTrue(audio.matches("Vendor.Player_123!App",22))
            self.assertFalse(audio.matches("Vendor.Player_123!Other",22))
            self.assertFalse(audio.matches("",22))

    def three_players(self):
        from datetime import UTC, timedelta
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, Mock
        apps = ["Spotify.exe","MSEdge._/C:/profile/index.html.Browser.Default","LocalPlayer.exe"]
        live = []
        for i, app in enumerate(apps):
            source = Mock(source_app_user_model_id=app)
            source.try_get_media_properties_async = AsyncMock(return_value=SimpleNamespace(
                title=f"Track {i}",artist=f"Artist {i}",album_title=f"Album {i}",thumbnail=i+1))
            source.try_pause_async = AsyncMock(return_value=True)
            source.try_skip_next_async = AsyncMock(return_value=True)
            info = source.get_playback_info.return_value
            info.playback_type, info.playback_rate, info.playback_status.name = 1, 1., "PLAYING"
            info.auto_repeat_mode, info.is_shuffle_active = None, None
            info.controls = Mock(is_next_enabled=i==0,is_playback_position_enabled=i!=1,
                                 is_pause_enabled=True,is_play_pause_toggle_enabled=False)
            args = source.get_timeline_properties.return_value
            args.start_time, args.end_time = timedelta(), timedelta(minutes=3)
            live.append(source)

        service = Media(self.store)
        service.collecting = True
        service.manager = Mock()
        service.wake, service.lock = asyncio.Event(), asyncio.Lock()
        service.manager.get_sessions.return_value = live
        service.manager.get_current_session.return_value = live[0]
        loop = self.enterContext(asyncio.Runner())
        levels = dict(zip(apps,[18,45,82]))
        def mix(app, action="", value=0, expected=None, **kw):
            identity = ("endpoint", apps.index(app), 1)
            if action:
                self.assertEqual(expected,identity)
                levels[app] = value
            return identity, levels[app], False
        async def artwork(number):
            return str(number)*64,bytes([number]),{"accent":str(number)}
        def sample(second,position=None):
            stamp = self.start+second*1000
            for src in live:
                timeline = src.get_timeline_properties.return_value
                timeline.last_updated_time = datetime.fromtimestamp(stamp/1000,UTC)
                timeline.position = timedelta(seconds=second if position is None else position)
            with patch("marvin.media.service.time.time",return_value=stamp/1000):
                loop.run(service.sample())
        def send(action,target,token="",value=0):
            return loop.run(service.command(MediaRequest(op="media",action=action,source=target,
                            track=token,panel_token="b"*64,value=value)))
        self.enterContext(patch.object(audio,"mixer",side_effect=mix))
        self.enterContext(patch.object(games,"foreground",return_value=None))
        self.enterContext(patch("marvin.media.service.artwork",side_effect=artwork))
        return service, live, sample, send, apps, levels

    def test_latest_track_survives_late_metadata_and_cover(self):
        from types import SimpleNamespace
        service, live, sample, *_ = self.three_players()
        service.collecting = False
        del live[1:]
        source = live[0]
        source.try_get_media_properties_async.return_value.title = "A"
        sample(0)
        session = service.sessions[0]

        async def exercise():
            started = {key: asyncio.Event() for key in ("B","C","D")}
            release = asyncio.Event()
            late = []
            async def hold(key):
                late.append(asyncio.current_task())
                started[key].set()
                try:
                    await release.wait()
                except asyncio.CancelledError:
                    # Model a provider completing despite cancellation.
                    await release.wait()

            async def properties():
                title = current
                if title == "C":
                    await hold(title)
                return SimpleNamespace(title=title, artist="Band", album_title="", thumbnail=title)

            async def cover(title):
                if title == "B":
                    await hold(title)
                else:
                    started[title].set()
                return title.lower()*64, title.encode(), {"accent":title}

            source.try_get_media_properties_async.side_effect = properties
            with patch("marvin.media.service.artwork",new=cover):
                try:
                    current = "B"
                    session.change("media_properties")
                    first = asyncio.create_task(service.sample())
                    await started["B"].wait()
                    self.assertEqual(service.view["title"],"B")
                    self.assertFalse(service.view["cover"])
                    await first
                    current = "C"
                    session.change("media_properties")
                    obsolete = asyncio.create_task(service.sample())
                    await started["C"].wait()
                    current = "D"
                    session.change("media_properties")
                    await obsolete
                    self.assertTrue(service.wake.is_set())
                    service.wake.clear()
                    await service.sample()
                    self.assertEqual(service.view["title"],"D")
                    await started["D"].wait()
                    self.assertTrue(service.wake.is_set())
                    service.wake.clear()
                    await service.sample()
                    latest = await service.handle(SimpleNamespace(action="view"))
                    self.assertEqual((latest["title"],latest["cover"],latest["tones"]),
                                     ("D","d"*64,{"accent":"D"}))
                finally:
                    release.set()
                    await asyncio.gather(*late)
                self.assertFalse(service.wake.is_set())
                await service.sample()
                self.assertEqual(await service.handle(SimpleNamespace(action="view")),latest)
                self.assertEqual(session.track["jpeg"],b"D")
                self.assertFalse(session.dirty)

        asyncio.run(asyncio.wait_for(exercise(),3))

    def test_spotify_missing_duration_across_all_ipc_batches(self):
        from datetime import timedelta
        from types import SimpleNamespace
        from marvin.ui.media import MediaHost

        service, live, sample, *_ = self.three_players()
        del live[1:]
        src = live[0]
        timeline = src.get_timeline_properties.return_value
        props = src.try_get_media_properties_async.return_value
        props.thumbnail = None
        # The observed order matters. Position jumps forward after the first
        # reset, then duration disappears across the duplicate title events.
        rows = [(0,"initial","A",226667,233812),
                (219,"timeline_properties","A",0,215979),
                (407,"timeline_properties","A",214545,215979),
                (657,"timeline_properties","A",0,0),
                (657,"media_properties","D",0,0),
                (657,"media_properties","D",0,0),
                (3829,"timeline_properties","D",1994,245680)]
        views = []
        for ms,event,title,position,length in rows:
            if views:
                service.sessions[0].change(event)
            props.title = title
            timeline.end_time = timedelta(milliseconds=length)
            sample(ms/1000,position/1000)
            views.append(service.view)
        self.assertEqual(views[4]["title"],"D")
        self.assertIsNone(views[4]["duration"])
        for mask in range(16):
            host = SimpleNamespace(confirmed=None,skip=None)
            # Any subset of the four intermediate views can be coalesced.
            batch = [views[0]] + [v for i,v in enumerate(views[1:5]) if mask & (1<<i)] + views[5:]
            events = [MediaHost._notification(host,v,v["status"])[0] for v in batch]
            self.assertEqual(events.count("track"),1)
            first_d = next(i for i,v in enumerate(batch) if v["title"]=="D")
            self.assertEqual(events[first_d],"track")
            self.assertIsNone(batch[first_d]["duration"])

    def test_event_order_and_coalesced_track_revisions(self):
        service, live, sample, *_ = self.three_players()
        del live[1:]
        src = live[0]
        props = src.try_get_media_properties_async.return_value
        props.title = "A"
        sample(0)
        session = service.sessions[0]
        initial = service.view.get("trackRevision")
        # The provider may still return A when Windows first signals new metadata.
        session.change("media_properties")
        sample(1)
        props.title = "B"
        session.change("playback_info")
        sample(2)
        self.assertEqual(service.view["title"],"B")
        self.assertEqual(service.view["trackRevision"],initial+1)
        props.title = "C"
        session.change("timeline_properties")
        sample(3)
        self.assertEqual(service.view["title"],"C")
        self.assertEqual(service.view["trackRevision"],initial+2)
        for title in ("", "D", "D", "A"):
            props.title = title
            session.change("media_properties")
            sample(4)
        self.assertEqual(service.view["trackRevision"],initial+4)
        self.assertEqual(service.view["title"],"A")
        props.artist = "Corrected"
        props.album_title = "Updated"
        session.change("media_properties")
        sample(5)
        self.assertEqual(service.view["artist"],"Corrected")
        with patch("marvin.media.service.artwork") as artwork:
            for event in ("timeline_properties","playback_info","timeline_properties"):
                session.change(event)
            calls = src.try_get_media_properties_async.await_count
            sample(6)
            sample(7)
            self.assertEqual(src.try_get_media_properties_async.await_count,calls+1)
            artwork.assert_not_awaited()
        self.assertEqual(service.view["trackRevision"],initial+4)

    def test_cancelled_provider_does_not_stop_media(self):
        service, live, sample, *_ = self.three_players()
        del live[1:]
        sample(0)
        session = service.sessions[0]
        src = live[0]
        src.try_get_media_properties_async.side_effect = asyncio.CancelledError
        session.change("media_properties")
        sample(1)
        src.try_get_media_properties_async.side_effect = None
        src.try_get_media_properties_async.return_value.title = "Final"
        session.change("media_properties")
        sample(2)
        self.assertEqual(service.view["title"],"Final")

    def test_cover_timeout_keeps_current_transport(self):
        service, live, sample, *_ = self.three_players()
        del live[1:]
        with patch("marvin.media.service.artwork",side_effect=TimeoutError):
            sample(0)
        self.assertEqual(service.view["title"],"Track 0")
        self.assertFalse(service.view["cover"])
        self.assertIn("next",service.view["caps"])

    def test_mixer_confirmation_is_from_post_write_readback(self):
        media, live, sample, send, apps, levels = self.three_players()
        sample(0)
        session = media.sessions[0]
        self.assertEqual(media.selected, session.id)
        # A Windows mixer can clamp or round an absolute request. Return only
        # the values observed after the write, never the requested percentage.
        for action in ("volume", "volume_up", "volume_down", "mute", "toggle_mute"):
            with self.subTest(action=action), patch.object(audio, "mixer") as mixer:
                mixer.return_value = (session.device, 37, True)
                reply = send(action, session.id, session.token, 95)
                self.assertEqual(reply, {"volume":37, "muted":True})
                mixer.assert_called_once_with(session.app, action, 95, session.device)
                mixer.return_value = None
                rejected = send(action, session.id, session.token, 95)
                self.assertIn("error", rejected)
                self.assertNotIn("volume", rejected)

    def test_hidden_mixer_recovers_when_playback_starts(self):
        media, live, sample, _, apps, levels = self.three_players()
        for source in live:
            source.get_playback_info.return_value.playback_status.name = "PAUSED"
        with patch.object(audio, "mixer", return_value=None) as muted:
            sample(0)
            sample(1)
            muted.assert_called_once()
        self.assertIsNone(media.view["volume"])
        live[0].get_playback_info.return_value.playback_status.name = "PLAYING"
        sample(2)
        self.assertEqual(media.view["volume"], levels[apps[0]])
        sample(3)
        audio.mixer.assert_called_once()

    def test_automatic_playback_edges_pin_and_background_history(self):
        service, live, sample, send, apps, levels = self.three_players()
        desktop, browser, local = live
        def status(source, state):
            source.get_playback_info.return_value.playback_status.name = state
        status(browser,"PAUSED")
        status(local,"PAUSED")
        service.manager.get_current_session.return_value = browser
        sample(0)
        a,b,c = [s.id for s in service.sessions]
        self.assertEqual(service.view["source"],a)
        self.assertTrue(service.view["automatic"])
        old = service.view["token"]
        service.manager.get_current_session.return_value = desktop
        status(browser,"PLAYING")
        sample(1)
        self.assertEqual(service.view["source"],b)
        self.assertEqual(service.view["tones"],{"accent":"2"})
        self.assertEqual(service.view["volume"],45)
        self.assertNotIn("next",service.view["caps"])
        self.assertIn("error",send("volume",a,old,4))
        self.assertEqual(levels[apps[0]],18)
        live.reverse()
        service.sessions[0].change("media_properties")
        sample(2)
        self.assertEqual(service.view["source"],b)
        desktop.get_playback_info.side_effect = OSError()
        sample(3)
        desktop.get_playback_info.side_effect = None
        sample(4)
        self.assertEqual(service.view["source"],b)
        status(browser,"PAUSED")
        sample(5)
        self.assertEqual(service.view["source"],a)
        self.assertIn("error",send("volume",a,old,4))
        self.assertEqual(send("select",b),{})
        status(local,"PLAYING")
        sample(6)
        self.assertFalse(service.view["automatic"])
        self.assertEqual(service.view["source"],b)
        self.assertFalse(service.view["playing"])
        sample(7)
        self.assertEqual(send("select",""),{})
        sample(8)
        self.assertTrue(service.view["automatic"])
        self.assertEqual(service.view["source"],c)
        self.assertEqual(service.view["volume"],82)
        self.assertEqual(send("select",b),{})
        sample(9)
        live.remove(browser)
        sample(10)
        self.assertTrue(service.view["automatic"])
        self.assertEqual(service.view["source"],c)
        self.assertIn("error",send("select",b))
        report = history.report(self.store,"all")
        self.assertEqual((report["count"],report["ms"]),(3,10000))
        self.assertEqual(sorted(row["ms"] for row in report["tracks"]),[3000,4000,8000])

    def test_automatic_while_history_disabled_and_simultaneous_start(self):
        service, live, sample, send, apps, levels = self.three_players()
        service.collecting = False
        for src in live[1:]:
            src.get_playback_info.return_value.playback_status.name = "PAUSED"
        sample(0)
        for src in live[1:]:
            src.get_playback_info.return_value.playback_status.name = "PLAYING"
        service.manager.get_current_session.return_value = live[2]
        service.wake.clear()
        sample(1)
        self.assertEqual(service.view["source"],service.sessions[2].id)
        self.assertTrue(service.wake.is_set())  # thumbnail completion wakes monitor()
        service.wake.clear()
        sample(1)
        self.assertEqual(service.view["cover"],"3"*64)
        service.manager.get_current_session.return_value = live[1]
        sample(2)
        self.assertEqual(service.view["source"],service.sessions[2].id)
        self.assertEqual(history.report(self.store,"all")["count"],0)
        for src in live:
            src.get_playback_info.return_value.playback_status.name = "PAUSED"
        sample(3)
        self.assertEqual(service.view["source"],service.sessions[2].id)
        for src in live:
            src.get_playback_info.return_value.playback_status.name = "PLAYING"
        sample(4)
        self.assertEqual(service.view["source"],service.sessions[1].id)

    def test_three_simultaneous_sources_switch_controls_covers_history_and_loss(self):
        service, live, sample, send, apps, levels = self.three_players()
        with self.subTest("manual controls"):
            sample(0)
            choices = service.view["sources"]
            self.assertEqual([x["label"] for x in choices],["Spotify","MSEdge","LocalPlayer"])
            ids = [row["id"] for row in choices]
            self.assertEqual(len(set(ids)),3)
            for second,i in enumerate((0,1,2,0),1):
                old = service.view
                self.assertEqual(send("select",ids[i]),{})
                sample(second)
                view = service.view
                self.assertEqual(view["source"],ids[i])
                self.assertEqual(view["title"],f"Track {i}")
                self.assertEqual(view["artist"],f"Artist {i}")
                self.assertEqual(view["album"],f"Album {i}")
                self.assertEqual(view["cover"],str(i+1)*64)
                self.assertEqual(view["tones"],{"accent":str(i+1)})
                self.assertEqual("next" in view["caps"],i==0)
                self.assertEqual("seek" in view["caps"],i!=1)
                self.assertEqual(view["volume"],levels[apps[i]])
                previous = levels.copy()
                if old["source"]!=ids[i]:
                    self.assertIn("error",send("volume",old["source"],old["token"],5))
                self.assertEqual(send("volume",ids[i],view["token"],30+second),
                                 {"volume":30+second, "muted":False})
                self.assertEqual(levels,previous|{apps[i]:30+second})
                self.assertEqual(send("pause",ids[i],view["token"]),{})
                if i:
                    self.assertIn("error",send("next",ids[i],view["token"]))
                    live[i].try_skip_next_async.assert_not_awaited()
            self.assertEqual([src.try_pause_async.await_count for src in live],[2,1,1])
            report = history.report(self.store,"all")
            self.assertEqual((report["count"],report["unique"],report["ms"]),(3,3,4000))
            self.assertEqual([item["ms"] for item in report["tracks"]],[4000]*3)
            live.pop(0)
            service.manager.get_current_session.return_value = live[1]
            self.assertIn("error",send("mute",ids[0],view["token"],1))
            live[1].get_timeline_properties.side_effect=OSError()
            live[1].try_get_media_properties_async.return_value.thumbnail=None
            service.sessions[2].change("media_properties")
            sample(5)
            self.assertEqual(service.view["source"],ids[2])
            self.assertIsNone(service.view["position"])
            self.assertNotIn("seek",service.view["caps"])
            self.assertEqual(service.view["cover"],"")
            self.assertIn("pause",service.view["caps"])
            live.clear()
            sample(6)
            self.assertEqual(service.view["sources"],[])
            self.assertNotIn("source",service.view)

    def test_discovery_does_not_truncate_or_lose_the_other_players_on_exit(self):
        from unittest.mock import AsyncMock, Mock
        service = Media(self.store)
        service.manager = Mock()
        active = [Mock(source_app_user_model_id=f"Player{i}.exe") for i in range(34)]
        vanished = Mock(source_app_user_model_id="Closed.exe")
        vanished.add_playback_info_changed.side_effect = OSError()
        service.manager.get_sessions.return_value = [vanished, *active]
        service.manager.get_current_session.return_value = active[-1]
        with (patch("marvin.media.service.Session.read",new=AsyncMock(return_value={})),
              patch.object(games,"foreground",return_value=None)):
            asyncio.run(service.sample())
        self.assertEqual(len(service.view["sources"]),34)
        self.assertEqual(service.view["sources"][-1]["id"],service.selected)
        vanished.remove_media_properties_changed.assert_called_once()
        for item in service.sessions:
            item.events.close()
