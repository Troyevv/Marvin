"""Collector lifecycle and source preferences owned by EDGPT."""
import asyncio
import os
import time
from datetime import datetime
from pathlib import Path

import psutil
import pysqlite3

from marvin.core.modules import Module
from marvin.core.models import now
from .descriptor import DESCRIPTOR
from .source import journal_directory
from .game import GameData
from .projections import advance, advance_page
from .queries import Queries

class EDGPT(Module):
    def assistant_context(self, process, pid, question):
        from .live import assistant_context
        return assistant_context(self, pid, question)

    def register_tools(self, gateway):
        from marvin.mcp.operation_tools import register_edgpt
        from .tools import register
        register_edgpt(gateway, self)
        register(gateway, self)

    def __init__(self, store, bus, source, interval=1, jobs=None, probe=None):
        super().__init__(
            DESCRIPTOR, {"interval": interval}
        )
        self.store, self.bus, self.source = store, bus, Path(source) / "Status.json"
        self.game = GameData(store, lambda: {"state": self.state, "game_running": self.game_running,
                                           "source_available": self.available, "error": self.error},
                             live_status=self.live_status)
        from .engineering.plans import EngineeringPlans
        self.engineering = EngineeringPlans(self.game)
        self.queries = Queries(self.game)
        from .galaxy import GalaxySearch
        self.galaxy = GalaxySearch(self)
        self.jobs = jobs
        self.reports = None
        self.task = self.collector = self.watcher = None
        self.available = self.last_observation = self.revision = None
        self.game_process = None
        self.game_running = None
        self.game_checked = 0
        self.metrics = {}
        self.reported = False
        self.last_report = 0
        self.flight_feed = self.last_field = None
        self.next_scan = 0
        self.probe = probe
        from .session_events import SessionEvents
        self.session_events = SessionEvents(store, self.session_authority) if store else None
        from .initiative import FlightEvents
        self.flight_events = FlightEvents()
        self.session_delivery = {"counts": {}, "error": None}

    def read_sources(self):
        # The collector publishes a new immutable metrics snapshot after each completed read.
        return {"stats": self.metrics, "revision": self.metrics.get("revision")}

    def read_notebook(self, text, archived, cursor):
        from .knowledge import Notebook
        if self.store is None or self.state == "stopped":
            raise ValueError("source_unavailable")
        return Notebook(self.store).search({"text": text or None}, archived, cursor, 20)

    def flight_scope(self, subject):
        from .live import current_session
        with self.game.read() as (db, c):
            _, session = current_session(self, db, c)
            if (not session or session["closed"] or self.game_running is not True
                    or not self.game.session_live(self.game.scope_context(db, c, session["scope"], session["id"]),
                                                  {"game_running": True})
                    or not db.execute("""SELECT 1 FROM session_event_streams s JOIN observations o
                        ON s.generation=o.generation WHERE o.seq=? AND s.subject=? AND s.closed=0""",
                                      (session["last_seq"], subject)).fetchone()):
                raise ValueError("permission_denied")
            return session["scope"]

    def authorize_observation(self, kind, subject):
        self.probe.check("edgpt_game")
        self.flight_scope(subject)

    def session_authority(self):
        if self.probe is None:
            raise ValueError("permission_denied")
        self.probe.check("edgpt_game")
        return self.probe.access.grant_identity("edgpt_game")

    def live_status(self, db, session):
        from .status_watch import confirmed_status

        process = self.game_process
        if (process is not None and self.game.session_live(session, {"game_running": self.game_running})
                and process.is_running()):
            return confirmed_status(self.collector, db, session)

    def observe_game(self, force=False):
        if os.name == "nt" and (force or time.monotonic() - self.game_checked > 30):
            previous = self.game_process
            self.game_checked = time.monotonic()
            try:
                games = [p for p in psutil.process_iter(["name"])
                         if (p.info["name"] or "").casefold() in {"elitedangerous64.exe", "elitedangerous.exe"}]
                self.game.game_started = min((p.create_time() for p in games), default=None)
                self.game_running = bool(games)
                self.game_process = games[0] if len(games) == 1 else None
            except psutil.Error:
                self.game_process = self.game.game_started = self.game_running = None
            if self.collector and previous != self.game_process:
                self.collector.continuous_seq = None

    def observe(self):
        self.observe_game()
        if self.last_field and self.game_process is not None and not self.game_process.is_running():
            self.observe_game(force=True)
        if self.collector is None:
            from marvin.edgpt.collector import Collector
            self.collector = Collector(self.store, self.source.parent)
            if self.flight_feed is not None:
                from .terminal import position_observed
                self.collector.on_status = lambda db, seq: position_observed(self, db, seq)
            self.next_scan = 0
        c = self.collector
        watch_since = c.watch_since
        more = False
        if c.iteration is not None or time.monotonic() >= self.next_scan:
            more = c.tick(self.settings["interval"])
            if not more:
                self.next_scan = time.monotonic() + self.settings["interval"]
        projecting = self.store.run(advance)
        if self.flight_feed is not None:
            from .terminal import publish
            publish(self, reset=bool(projecting))
        staged = self.session_events.stage(watch_since=watch_since)
        if staged["fresh_login"]:
            # Local game freshness cannot depend on external Dot permissions.
            # A valid new login bypasses the cached negative even when its
            # notification is terminally denied by the source grant.
            self.observe_game(force=True)
        if not staged["more"]:
            self.session_events.drain(
                self.publish_observation, source=c.source, game_running=self.game_running,
                game_started=self.game.game_started, force=bool(staged["queued"]),
            )
        self.session_delivery = self.session_events.health()
        if (not more and not projecting) or time.monotonic() - self.last_report >= 0.5:
            metrics = self.store.run(c.metrics)
            metrics["projection_revision"] = self.store.run(lambda db: db.execute(
                "SELECT revision FROM projection_control").fetchone()[0])
            if self.jobs and not self.reported:
                state = (
                    "failed"
                    if metrics["error"]
                    else "succeeded"
                    if c.complete
                    else "running"
                )
                state = self.jobs.import_progress(
                    c.import_id, c.source, c.done, c.total, state, metrics["error"]
                )
                self.reported = state == "succeeded"
            self.available, self.revision, self.last_observation = c.status_health
            self.metrics = metrics
            self.last_report = time.monotonic()
        if not (more or projecting or staged["more"]) and self.publish_observation and self.game_running:
            if self.store.run(lambda db: self.flight_events.observe(self, db, datetime.fromisoformat(now()))):
                self.session_events.drain(self.publish_observation, source=c.source, game_running=self.game_running,
                                          game_started=self.game.game_started, force=True)
        else:
            if not self.game_running:
                self.flight_events.context = None
        return more or projecting or staged["more"]

    def follow_field(self):
        """Wait off the event loop, on the same serialized writer as observe().

        A Status change must not pay for the other sidecars, directory
        inventory, reporting or MCP. Never move the full scan deadline.
        """
        from .status_watch import StatusWatch, stamp
        from .terminal import publish

        c = self.collector
        if self.watcher is None:
            self.watcher = StatusWatch(self.source)
        # Reconcile the gap between the full read and arming the watch.
        change = "status" if stamp(self.source) != c.status_stamp else None
        while self.last_field and not self.stopping.is_set() and time.monotonic() < self.next_scan:
            change = change or self.watcher.wait(self.next_scan, c.status_stamp)
            if change != "status":
                if change == "journal":
                    self.next_scan = 0
                return
            change = None
            old = c.received_ns, c.status_health[1]
            projecting = c.read_status(advance_page)
            if old == (c.received_ns, c.status_health[1]) and c.checked_ns:
                continue
            self.available, self.revision, self.last_observation = c.status_health
            publish(self, reset=bool(projecting))
            if projecting:
                return

    async def collect(self):
        self.watcher = None
        try:
            await self.collect_loop()
        finally:
            if self.watcher:
                await asyncio.to_thread(self.watcher.close)
                self.watcher = None

    async def collect_loop(self):
        while not self.stopping.is_set():
            old_revision = self.metrics.get("revision")
            old_game = self.metrics.get("projection_revision")
            try:
                more = await asyncio.to_thread(self.observe)
                self.available, self.revision, self.last_observation = (
                    self.collector.status_health
                )
                self.state, self.error = "running", None
                revision = self.metrics.get("revision")
                game_revision = self.metrics.get("projection_revision")
                if revision is not None and (revision != old_revision or game_revision != old_game):
                    self.bus.publish("edgpt", revision)
                if more:
                    continue
                if self.last_field and self.next_scan > time.monotonic():
                    await asyncio.to_thread(self.follow_field)
                    continue
                if self.watcher:
                    await asyncio.to_thread(self.watcher.close)
                    self.watcher = None
            except Exception as exc:  # noqa: BLE001 - retry from committed offsets
                if self.last_field:
                    from .terminal import publish
                    await asyncio.to_thread(publish, self, reset=True)
                self.state = "degraded"
                self.error = (
                    getattr(exc, "sqlite_errorname", None)
                    or str(exc)[:180]
                    or type(exc).__name__
                )
                if self.jobs and self.collector and not self.reported:
                    c = self.collector
                    try:
                        await asyncio.to_thread(
                            self.jobs.import_progress,
                            c.import_id,
                            c.source,
                            c.done,
                            c.total,
                            "failed",
                            self.error,
                        )
                    except (OSError, pysqlite3.Error):
                        pass  # core.sqlite can be on the same full disk
            try:
                await asyncio.wait_for(self.stopping.wait(), self.settings["interval"])
            except TimeoutError:
                pass

    async def start(self):
        if self.store is None:
            raise RuntimeError("storage_unavailable")
        if self.task is None:
            await super().start()
            from .session_events import SessionEvents
            self.session_events = SessionEvents(self.store, self.session_authority)
            self.stopping = asyncio.Event()
            self.task = asyncio.create_task(self.collect())

    async def stop(self):
        self.galaxy.configure("off")
        self.galaxy.guidance.clear()
        self.queries.views.clear()
        if self.reports:
            from .reports import KIND
            await asyncio.to_thread(self.jobs.cancel_provider, KIND)
        if self.task:
            self.stopping.set()
            if self.watcher:
                self.watcher.interrupt()
            await self.task
            if self.last_field:
                from .terminal import publish
                await asyncio.to_thread(publish, self, reset=True)
            self.task = None
            c, self.collector = self.collector, None
            if c:
                try:
                    await asyncio.to_thread(c.close)
                except (OSError, pysqlite3.Error) as exc:
                    self.error = str(exc)[:180]
                if self.jobs and not self.reported:
                    try:
                        await asyncio.to_thread(
                            self.jobs.import_progress,
                            c.import_id,
                            c.source,
                            c.done,
                            c.total,
                            "interrupted",
                        )
                    except (OSError, pysqlite3.Error) as exc:
                        self.error = str(exc)[:180]
            self.reported = False
        await super().stop()

    def read_cockpit(self, cmd):
        from .live import Cockpit
        return Cockpit(self).read(cmd)

    def source_observation(self):
        """Publish availability separately from the last valid game timestamp."""
        if self.state != "running" or not self.store:
            return None
        health = self.telemetry()
        if self.revision is None:
            return None
        return self.revision, bool(self.available), (
            datetime.fromisoformat(health["source_time"]).timestamp() if health["source_time"] else None
        )

    def telemetry(self):
        status = next((row for row in self.metrics.get("sidecars", ())
                       if row["name"] == "Status.json" and row["status"] == "ok"), {})
        try:
            event_time = datetime.fromisoformat(status.get("source_time") or "")
            source_time = event_time.isoformat() if event_time.tzinfo else None
        except (TypeError, ValueError):
            source_time = None
        return {"source_time": source_time, "observed_at": self.last_observation,
                "processed_at": status.get("processed_at")}

    def health(self):
        return {
            **super().health(),
            "collector": self.metrics,
            "collecting": self.task is not None,
            "source_available": self.available,
            "source_path": str(self.source),
            "source_directory": str(self.source.parent),
            **self.telemetry(),
            "game_running": self.game_running if self.state == "running" else None,
            "revision": self.revision,
            "session_events": self.session_delivery,
        }


    def load_source(self, core):
        row = core.run(
            lambda db: db.execute(
                "SELECT value FROM local_preferences WHERE name='journal_folder'"
            ).fetchone()
        )
        if row:
            self.source = Path(row[0]) / "Status.json"

    async def set_journal_folder(self, core, folder):
        if not folder.is_absolute() or not await asyncio.to_thread(folder.is_dir):
            raise ValueError("Папка журналов недоступна")
        await asyncio.to_thread(
            core.run,
            lambda db: db.execute(
                "INSERT OR REPLACE INTO local_preferences VALUES ('journal_folder',?)",
                (str(folder),),
            ),
        )
        running = self.task is not None
        if running:
            await self.stop()
        self.source = folder / "Status.json"
        self.metrics = {}
        self.available = self.revision = self.last_observation = None
        if running:
            await self.start()



def build(context):
    module = EDGPT(context.stores.get("edgpt"), context.bus, journal_directory(), jobs=context.jobs, probe=context.probe)
    if context.jobs and context.probe:
        from .reports import Reports
        module.reports = Reports(module, context.probe)
    if context.stores.get("core"):
        module.load_source(context.stores["core"])
    return module
