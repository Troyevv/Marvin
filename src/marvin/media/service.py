"""One event-driven Windows MTA. Only immutable snapshots cross to the runtime."""

import asyncio
import base64
import os
import time
from contextlib import ExitStack
from uuid import uuid4

from . import audio, games, history, palette


def clean(text):
    return " ".join((text or "").split())[:220]


def source_label(app):
    # An unpackaged window ID can contain paths and profile names.
    package, _, component = app.partition("!")
    if component:
        label = package.split("_", 1)[0].split(".")[-1] if component.lower() == "app" else component.split(".")[-1]
    else:
        label = app[:-4] if app.casefold().endswith(".exe") else app.split(".", 1)[0]
    return clean(label)[:60] if label and not any(ch in label for ch in ":/\\") else "Плеер"


def timeline_state(source):
    try:
        timeline = source.get_timeline_properties()
        stamp = round(timeline.last_updated_time.timestamp()*1000)
        duration = round((timeline.end_time-timeline.start_time).total_seconds()*1000)
        position = round((timeline.position-timeline.start_time).total_seconds()*1000)
        return stamp, duration if duration > 0 else None, position
    except (AttributeError, TypeError, ValueError, OverflowError, OSError):
        # Live streams may expose commands and metadata without a timeline.
        return 0, None, None


def capabilities(info, duration):
    c = info.controls
    result = [name for name in ("play", "pause", "previous", "next", "repeat", "shuffle")
              if getattr(c, f"is_{name}_enabled")]
    if c.is_playback_position_enabled and duration:
        result.append("seek")
    if info.auto_repeat_mode is None and "repeat" in result:
        result.remove("repeat")
    if info.is_shuffle_active is None and "shuffle" in result:
        result.remove("shuffle")
    if c.is_play_pause_toggle_enabled:
        result.append("toggle")
    return result


async def artwork(ref):
    if not ref:
        return "", b"", {}
    from winrt.windows.storage.streams import DataReader
    try:
        stream = await ref.open_read_async()
        try:
            if not 0 < stream.size <= 8 * 1024**2:
                return "", b"", {}
            reader = DataReader(stream)
            data = bytearray(await reader.load_async(stream.size))
            reader.read_bytes(data)
            return palette.decode(bytes(data))
        finally:
            stream.close()
    except Exception:
        return "", b"", {}


def unsubscribe(remove, token):
    try:
        remove(token)
    except OSError:
        pass


class Session:
    def __init__(self, source, service):
        self.source = source
        self.id = uuid4().hex
        self.token = uuid4().hex
        self.app = source.source_app_user_model_id or ""
        self.label = source_label(self.app)
        self.observer = history.Observer()
        self.track = {}
        self.track_revision = 0
        self.check_properties = False
        self.dirty = True
        self.generation = 0
        self.events = ExitStack()
        self.device = None
        self.sound = None
        self.volume_reason = ""
        self.checked = 0
        self.service = service
        for event in ("media_properties", "playback_info", "timeline_properties"):
            callback = lambda *_, name=event: service.loop.call_soon_threadsafe(self.change, name)
            try:
                token = getattr(source, f"add_{event}_changed")(callback)
            except OSError:
                self.events.close()
                raise
            self.events.callback(unsubscribe, getattr(source, f"remove_{event}_changed"), token)

        self.metadata = self.cover_task = None
        self.events.callback(self.invalidate)

    def invalidate(self):
        self.generation += 1
        self.dirty = True
        # Release the sampler even if a WinRT operation finishes after cancellation.
        for pending in (self.metadata, self.cover_task):
            if pending is not None:
                pending.cancel()
        self.metadata = self.cover_task = None

    def change(self, event):
        if event == "media_properties":
            self.invalidate()
        else:
            # Playback/timeline events can follow a stale properties response.
            # Coalesce them without cancelling an in-flight metadata read.
            self.check_properties = True
        self.service.wake.set()

    async def load_cover(self, thumbnail, track, version):
        try:
            async with asyncio.timeout(1):
                cover, jpeg, tones = await artwork(thumbnail)
        except (OSError, TimeoutError):
            return
        if version != self.generation or self.track is not track or not cover:
            return
        self.track = dict(track, cover=cover, jpeg=jpeg, tones=tones)
        self.service.wake.set()

    async def read_properties(self, with_art):
        self.check_properties = False
        version = self.generation
        request = asyncio.ensure_future(self.source.try_get_media_properties_async())
        # Release the sampler without waiting for the provider's cancellation
        # handshake. A cancelled provider must not cancel the monitor itself.
        waiter = self.metadata = asyncio.shield(request)
        try:
            props = await waiter
        except asyncio.CancelledError:
            if asyncio.current_task().cancelling():
                raise
            return False
        except Exception:
            if version != self.generation:
                return False
            raise
        finally:
            self.metadata = None
            if not request.done():
                request.cancel()
        if version != self.generation:
            return False

        title = clean(props.title) if props else ""
        if not title and self.track.get("title"):
            # Never commit the transient blank between two real titles.
            return False
        track = dict(title=title, artist=clean(props.artist), album=clean(props.album_title),
                     cover="", tones={}, jpeg=b"") if props else {}
        changed = any(track.get(k) != self.track.get(k) for k in ("title", "artist", "album"))
        if not self.dirty and not changed:
            return True  # no artwork work for ordinary position/status updates
        if changed:
            self.token = uuid4().hex
        # GSMTC has no persistent song ID. Count transitions at the source,
        # independently of timeline validity, mixer tokens and IPC batching.
        if title and title.casefold() != self.track.get("title", "").casefold():
            self.track_revision += 1
        if self.cover_task is not None:
            self.cover_task.cancel()
            self.cover_task = None
        if props and with_art:
            try:
                thumbnail = props.thumbnail
            except OSError:
                thumbnail = None
            if thumbnail:
                if not changed and self.track.get("cover"):
                    track.update({k: self.track[k] for k in ("cover", "jpeg", "tones")})
                self.cover_task = asyncio.create_task(self.load_cover(thumbnail, track, version))
        self.track, self.dirty = track, False
        return True

    async def read(self, service, selected, game, info):
        if self.dirty or (selected and self.check_properties):
            if not await self.read_properties(selected or service.collecting):
                return None
        stamp, duration, position = timeline_state(self.source)
        now = round(time.time()*1000)
        if stamp <= 0 or position is None or position < 0 or stamp > now+1000 or (duration and position > duration):
            position = None
        running = info.playback_status.name == "PLAYING"
        if not running and info.playback_status.name != "PAUSED":
            position = None
        self.track["duration"] = duration
        if service.collecting and self.track.get("title") and info.playback_type not in (2, 3):
            fresh = abs(now-stamp) < 4000 and stamp >= service.record_from
            if self.observer.observe(service.store, self.track, running and fresh, position, stamp,
                                     game, info.playback_rate or 1, info.auto_repeat_mode == 1):
                service.library += 1
        else:
            self.observer = history.Observer()
        if not selected:
            return {}
        caps = capabilities(info, duration)
        if position is None and "seek" in caps:
            caps.remove("seek")
        previous_device = self.device
        duplicate = sum(s.app.casefold() == self.app.casefold() for s in service.sessions) > 1
        if duplicate:
            self.sound = self.device = None
            self.checked = 0
            self.volume_reason = "У приложения несколько медиасессий. Закройте лишние сессии."
        elif not self.checked or (service.mixing_until > time.monotonic() and time.monotonic() - self.checked > 1.5):
            reasons = []
            self.sound = audio.mixer(self.app, reasons=reasons)
            self.volume_reason = next(iter(reasons), "")
            self.device = self.sound[0] if self.sound else None
            self.checked = time.monotonic()
        if self.device != previous_device:
            self.token = uuid4().hex
        return dict({k: v for k, v in self.track.items() if k != "jpeg"},
                    source=self.id, token=self.token, trackRevision=self.track_revision,
                    playing=running, status=info.playback_status.name,
                    position=position, stamp=stamp, rate=info.playback_rate or 1, caps=caps,
                    shuffle=info.is_shuffle_active, repeat=info.auto_repeat_mode,
                    volumeReason=self.volume_reason, volume=self.sound[1] if self.sound else None, muted=self.sound[2] if self.sound else None)

    async def control(self, cmd):
        source = self.source
        info = source.get_playback_info()
        action = cmd.action
        if action in audio.MIXER_ACTIONS:
            self.checked = 0
            if (not self.device or sum(s.source_app_user_model_id.casefold() == self.app.casefold()
                                       for s in self.service.manager.get_sessions()) != 1):
                return False
            changed = audio.mixer(self.app, action, cmd.value, self.device)
            if not changed:
                return False
            self.sound = changed
            self.checked = time.monotonic()
            return True
        if action not in capabilities(info, self.track.get("duration")):
            return False
        if action == "seek":
            timeline = source.get_timeline_properties()
            seconds = timeline.start_time.total_seconds()+self.track["duration"]*cmd.value/100000
            if not timeline.min_seek_time.total_seconds() <= seconds <= timeline.max_seek_time.total_seconds():
                return False
            self.observer.last = None
            return await source.try_change_playback_position_async(round(seconds * 10_000_000))
        if action == "shuffle":
            return await source.try_change_shuffle_active_async(not info.is_shuffle_active)
        if action == "repeat":
            from winrt.windows.media import MediaPlaybackAutoRepeatMode
            return await source.try_change_auto_repeat_mode_async(MediaPlaybackAutoRepeatMode((info.auto_repeat_mode+1)%3))
        method = {"toggle": "toggle_play_pause", "next": "skip_next", "previous": "skip_previous"}.get(action, action)
        return await getattr(source, f"try_{method}_async")()


class Media:
    loop = None
    mixing_until = 0.0
    library = 0
    selected = ""
    stopping = False
    task = None
    manager = None
    collecting = False
    record_from = 0

    def __init__(self, store, dirty=None, local_game=None):
        self.local_game = local_game
        self.dirty = dirty
        self.store = store
        self.sessions = []
        self.playing = set()
        self.automatic = ""
        self.pinned = ""
        self.games = {}
        self._snapshot = ({}, 0)

    @property
    def view(self):
        return self._snapshot[0]

    @property
    def revision(self):
        return self._snapshot[1]

    def current_game(self):
        return (self.local_game and self.local_game()) or games.foreground(self.games)

    def start(self):
        self.task = asyncio.create_task(asyncio.to_thread(self.worker))

    async def close(self):
        self.stopping = True
        if self.loop and self.loop.is_running():
            self.loop.call_soon_threadsafe(self.wake.set)
        if self.task:
            await self.task

    def worker(self):
        try:
            self.collecting = bool(self.store.run(lambda db: db.execute("SELECT collecting FROM settings").fetchone()[0]))
            self.games = self.store.run(lambda db: dict(db.execute("SELECT executable,title FROM games")))
            if os.name == "nt":
                from winrt.runtime import ApartmentType, init_apartment, uninit_apartment
                init_apartment(ApartmentType.MULTI_THREADED)
                try:
                    asyncio.run(self.monitor())
                finally:
                    uninit_apartment()
            else:
                self.publish({"error": "Медиасессии доступны в Windows."})
        except Exception:
            self.publish({"error": "Не удалось подключиться к медиасессиям Windows."})

    def publish(self, view):
        current = dict(view, collecting=self.collecting, library=self.library)
        if current != self.view:
            # A runtime IPC reader must never pair an old view with a new revision.
            self._snapshot = current, self.revision + 1
            if self.dirty is not None:
                self.dirty.set()

    async def monitor(self):
        self.wake, self.lock = asyncio.Event(), asyncio.Lock()
        self.loop = asyncio.get_running_loop()
        with ExitStack() as stack:
            try:
                from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as Manager
                try:
                    async with asyncio.timeout(6):
                        self.manager = await Manager.request_async()
                except Exception:
                    self.manager = None
                if self.manager:
                    token = self.manager.add_sessions_changed(lambda *_: self.loop.call_soon_threadsafe(self.wake.set))
                    stack.callback(unsubscribe, self.manager.remove_sessions_changed, token)
                while not self.stopping:
                    self.wake.clear()
                    try:
                        async with self.lock:
                            await self.sample()
                    except Exception:
                        self.publish({"error": "Источник музыки временно недоступен."})
                    if not self.stopping:
                        try:
                            await asyncio.wait_for(self.wake.wait(), 3 if self.sessions else None)
                        except TimeoutError:
                            pass
            finally:
                for s in self.sessions:
                    s.events.close()
                self.sessions.clear()
                self.manager = None

    def select(self, target):
        if self.selected == target:
            return
        self.selected = target
        for session in self.sessions:
            if session.id == target:
                # A delayed slider event must also fail after A -> B -> A.
                session.token = uuid4().hex
                session.checked = 0
                if not self.collecting:
                    # In this mode background reads omit the thumbnail.
                    session.dirty = True
                break

    def playback(self):
        # Decide before awaiting artwork. Keep following real starts in the
        # background even while the user has pinned a different session.
        info = {}
        playing = set()
        uncertain = set()
        for session in self.sessions:
            try:
                state = session.source.get_playback_info()
                status = state.playback_status.name if state else None
                info[session.id] = state
            except OSError:
                status = None
                info[session.id] = None
            if status == "PLAYING":
                # A paused player may not have had a render stream when selected.
                if session.id not in self.playing and session.device is None:
                    session.checked = 0
                playing.add(session.id)
            elif status in (None, "CHANGING") and session.id in self.playing:
                # A transient read failure must not look like a new start
                # on recovery or override another confirmed playing source.
                uncertain.add(session.id)

        started = playing - self.playing
        self.playing = playing | uncertain
        previous = self.automatic or self.selected
        candidates = started or playing or info.keys()
        if not started and previous in candidates:
            self.automatic = previous
        elif candidates:
            options = [s for s in self.sessions if s.id in candidates]
            try:
                default = self.manager.get_current_session() if len(options) > 1 else None
            except OSError:
                default = None
            self.automatic = next((s.id for s in options if s.source == default), options[0].id)
        else:
            self.automatic = ""
        if self.pinned not in info:
            self.pinned = ""
        self.select(self.pinned or self.automatic)
        return info

    async def sample(self):
        if not self.manager:
            self.publish({"error": "Windows не предоставила доступ к медиасессиям."})
            return
        live = list(self.manager.get_sessions())
        for s in self.sessions[:]:
            if s.source not in live:
                s.events.close()
                self.sessions.remove(s)
        for src in live:
            if not any(s.source == src for s in self.sessions):
                try:
                    self.sessions.append(Session(src, self))
                except OSError:
                    # An app may exit between enumeration and subscription.
                    continue
        info = self.playback()
        view = {}
        game = self.current_game() if self.sessions else None
        selected = next((s for s in self.sessions if s.id == self.selected), None)
        version = selected.generation if selected else None

        def publish_selection():
            # A newer event already scheduled a fresh sample, including when
            # this pass was awaiting metadata from another player.
            if view is None or (selected and selected.generation != version):
                return
            sources = [dict(id=s.id, label=s.label, title=s.track.get("title",""))
                       for s in self.sessions]
            self.publish(dict(view, sources=sources, automatic=not self.pinned, game=game[0] if game else ""))

        for s in sorted(self.sessions, key=lambda x: x.id != self.selected):
            try:
                if info[s.id] is None:
                    raise OSError("Session unavailable")
                async with asyncio.timeout(3):
                    data = await s.read(self, self.selected == s.id, game, info[s.id])
                if data is None:
                    # Keep the last published selection while the provider
                    # changes songs. Still observe the other players.
                    if s.id == self.selected:
                        view = None
                    continue
                if s.id == self.selected:
                    view = data
            except Exception:
                s.observer.last = None
                if s.id == self.selected:
                    view = {"selected": s.id, "error": "Плеер не передал данные сессии."}
            # A background player can take the entire metadata timeout.
            # Publish the selected track before reading the other players.
            if s.id == self.selected and len(self.sessions) > 1:
                publish_selection()
        publish_selection()

    async def handle(self, cmd):
        if cmd.action == "view":
            view, revision = self._snapshot
            return dict(view, revision=revision)
        if cmd.action == "report":
            return await asyncio.to_thread(history.report, self.store, cmd.period, cmd.anchor,
                                           cmd.section, cmd.filters, cmd.offset)
        if cmd.action == "cover":
            def fetch():
                for session in self.sessions:
                    track = session.track
                    if cmd.digest and track.get("cover") == cmd.digest:
                        return track["jpeg"]
                row = self.store.run(lambda db: db.execute("SELECT jpeg FROM artwork WHERE digest=?", (cmd.digest,)).fetchone())
                return row[0] if row else b""
            return {"jpeg": base64.b64encode(await asyncio.to_thread(fetch)).decode()}
        if cmd.action == "games":
            return {"games": self.games}
        if not self.loop or not self.loop.is_running():
            return {"error": "Медиасессии Windows недоступны."}
        future = asyncio.run_coroutine_threadsafe(self.command(cmd), self.loop)
        return await asyncio.wrap_future(future)

    async def command(self, cmd):
        async with self.lock:
            self.wake.set()
            if cmd.action == "refresh":
                for session in self.sessions:
                    if session.id == self.selected:
                        session.checked = 0
                return {}
            if cmd.action in {"collect", "delete"}:
                if cmd.action == "delete":
                    self.store.run(history.clear)
                else:
                    self.store.run(lambda db: db.execute("UPDATE settings SET collecting=?", (bool(cmd.value),)))
                    self.collecting = bool(cmd.value)
                    if self.collecting:
                        for session in self.sessions:
                            session.dirty = True
                self.record_from = round(time.time()*1000)
                for session in self.sessions:
                    session.observer = history.Observer()
                self.library += 1
                return {"collecting": self.collecting}
            if cmd.action in {"add_game","remove_game"}:
                path, title = games.profile(cmd.executable, cmd.title)
                if cmd.action == "add_game":
                    self.store.run(lambda db: db.execute("INSERT OR REPLACE INTO games VALUES (?,?)", (path,title)))
                else:
                    self.store.run(lambda db: db.execute("DELETE FROM games WHERE executable=?", (path,)))
                self.games = self.store.run(lambda db: dict(db.execute("SELECT executable,title FROM games")))
                return {"games": self.games}
            if cmd.action == "select" and not cmd.source:
                self.pinned = ""
                self.select(self.automatic)
                return {}
            session = next((s for s in self.sessions if s.id == cmd.source), None)
            if session and session.source in self.manager.get_sessions():
                if cmd.action == "select":
                    self.pinned = session.id
                    self.select(session.id)
                    return {}
                if (cmd.source == self.selected and cmd.track == session.token
                        and not session.dirty):
                    async with asyncio.timeout(3):
                        if await session.control(cmd):
                            if cmd.action in audio.MIXER_ACTIONS:
                                # mixer() read back both fields from this exact
                                # application session after the write, under lock.
                                _, level, muted = session.sound
                                return {"volume": level, "muted": muted}
                            return {}
            return {"error": "Источник изменился или отклонил действие."}
