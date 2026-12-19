"""Deterministic model time, real owner hooks and isolated Qt lifecycle."""
import json
import os
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest

from marvin.core.activity import Activity
from marvin.core.tunnel import Tunnel
from marvin.ui.pets.controller import NAMES, now, read_state, write_state
from marvin.ui.pets.events import PetEvents
from marvin.ui.pets.life import ASSETS, PetLife, load_pack


def until(life, phase):
    end = life.clock + 300000
    while life.phase != phase:
        assert life.clock < end, (life.name, life.phase, phase)
        life.advance(life.hold)


class Residents(unittest.TestCase):
    def test_assets_and_half_hour_without_input(self):
        from PySide6.QtGui import QImage
        index = json.loads((ASSETS / "index.json").read_bytes())["residents"]
        self.assertEqual(set(index), set(NAMES))
        for name in NAMES:
            with self.subTest(name=name):
                pack = load_pack(name)
                for page in pack["pages"]:
                    image = QImage(str(ASSETS / name / page["file"]))
                    self.assertEqual((image.width(), image.height()), (1024, 1024))
                self.assertEqual(len(pack["frames"]), index[name]["frames"])
                for page, x, y, w, h, dx, dy in pack["frames"]:
                    self.assertTrue(0 <= page < len(pack["pages"]) and x+w <= 1024 and y+h <= 1024)
                    self.assertTrue(0 <= dx <= 192-w and 0 <= dy <= 128-h)
                life = PetLife(pack, rng=random.Random(285))
                phases, activities = set(), set()
                while life.clock < 1800000:
                    phases.add(life.phase)
                    if life.phase == "finish":
                        activities.add(life.activity)
                        self.assertNotIn(life.activity, life.history[-1:])
                    self.assertLessEqual(abs(life.x), 91)
                    life.advance(life.hold)
                self.assertTrue({"sleep", "wake", "rest", "travel", "review", "riseFromRest"} <= phases)
                self.assertEqual(activities, set(life.hobbies))

    def test_attention_then_safe_interrupt_and_resume(self):
        for name in NAMES:
            with self.subTest(name=name):
                life = PetLife(load_pack(name), rng=random.Random(285))
                until(life, "activity")
                job = life.job
                life.offer("request")
                until(life, "attend")
                left = job.left
                self.assertEqual(life.station_state()[life.spot+1], -1)
                self.assertFalse(life.offer("background"))
                until(life, "activity")
                self.assertEqual(left, job.left)
                life.offer("confirm")
                until(life, "tidy")
                progress = vars(job).copy()
                until(life, "reaction")
                self.assertEqual(life.clip, "confirm")
                until(life, "setup")
                self.assertIs(life.job, job)
                self.assertEqual(progress, vars(job))
                self.assertEqual(life.spot, life.spots[life.activity])

    def test_variation_priority_cooldown(self):
        for name in NAMES:
            life = PetLife(load_pack(name), rng=random.Random(285))
            clips = []
            for _ in range(8):
                self.assertTrue(life.offer("success"))
                until(life, "reaction")
                clips.append(life.clip)
                self.assertFalse(life.offer("success"))
                life.advance(12000)
            self.assertGreaterEqual(len(set(clips)), 2)
            self.assertTrue(all(a != b for a,b in zip(clips, clips[1:])))
            life.offer("result")
            life.offer("error")
            until(life, "reaction")
            self.assertEqual(life.clip, life.profile["fail"])

    def test_restart_gaps(self):
        pack = load_pack("sei")
        life = PetLife(pack, rng=random.Random(1))
        until(life, "activity")
        saved = life.snapshot()
        for gap in (-1, 5000, 90000, 720000, 1200000, 86400000):
            restored = PetLife(pack, saved, gap)
            self.assertLessEqual(restored.clock, 28800000)
            self.assertEqual(restored.spot, life.spot)
            self.assertEqual(restored.activity, life.activity if gap <= 900000 else "")
            self.assertFalse(restored.reacted)
        until(life, "sleep")
        saved = life.snapshot()
        for gap, phase in [(5000, "sleep"), (saved["sleepLeftMs"] + 1, "wake")]:
            restored = PetLife(pack, saved, gap)
            self.assertEqual(restored.phase, phase)
            self.assertEqual(restored.x, 91)
            until(restored, "riseFromRest")

    def test_checkpoint_limits(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "pets-state.json")
            for bad in [b"{", b'{"version":2,"residents":{"sei":{}}}', b" " * 33000]:
                path.write_bytes(bad)
                self.assertEqual(read_state(path), {})
            write_state(path, {"sei": {"spot": 1}, "unexpected": {}})
            self.assertEqual(read_state(path), {"sei": {"spot": 1}})
            with self.assertRaises(ValueError):
                PetLife(load_pack("sei"), {"energy": float("nan")})
            with self.assertRaises(ValueError):
                PetLife(load_pack("iva"), {"history": ["tea"]})


class Transitions(unittest.TestCase):
    def test_overlapping_requests_and_job(self):
        tunnel = Tunnel(None, 0, "")
        tunnel.transport_tag = "test"
        events = PetEvents()
        facts = tunnel.activity = Activity()
        self.assertEqual(events.receive(facts.since(None, 0), now()), [])
        for name in ("a", "b"):
            tunnel.request_received("test", name)
        facts.record("task", "a", "running")
        tunnel.request_finished("test", "a", "failed")
        tunnel.request_finished("test", "b", "succeeded")
        facts.record("task", "a", "cancelled")
        self.assertEqual((tunnel.last_request_id, tunnel.last_outcome), ("b", "succeeded"))
        batch = facts.since(events.epoch, 0)
        self.assertEqual(events.receive(batch, now()), ["request", "request", "background", "error", "success"])
        self.assertEqual(events.receive(batch, now()), [])
        self.assertFalse(events.active)

    def test_epoch_overflow_unknown_and_replay(self):
        events, facts = PetEvents(), Activity()
        facts.record("task", "1", "running")
        self.assertFalse(events.receive(facts.since(None, 0), now()))
        facts.record("task", "1", "succeeded")
        facts.record("request", "2", "received")
        facts.record("request", "2", "unknown")
        facts.record("request", "2", "succeeded")
        self.assertEqual(events.receive(facts.since(events.epoch, 1), now()), ["request"])
        for i in range(72):
            facts.record("task", str(i).zfill(120), "running")
        self.assertEqual(len(facts.records), 64)
        self.assertTrue(facts.since(events.epoch, 5)["gap"])
        self.assertLessEqual(len(json.dumps(facts.since(events.epoch, facts.sequence-8))), 2048)
        self.assertFalse(events.receive(Activity().since(events.epoch, 5), now()))


class Surface(unittest.TestCase):
    def test_transparent_gutter(self):
        # The QML clip includes one extra atlas pixel on all four sides.
        from PySide6.QtGui import QImage
        for name in NAMES:
            pack = load_pack(name)
            pages = [QImage(str(ASSETS / name / page["file"])) for page in pack["pages"]]
            for page, x, y, w, h, dx, dy in pack["frames"]:
                atlas = pages[page]
                # Include the four corners, guard the outer texture edges.
                for row in (y-1, y+h):
                    if 0 <= row < atlas.height():
                        self.assertFalse(any(atlas.pixel(col, row) >> 24
                            for col in range(max(0, x-1), min(atlas.width(), x+w+1))), name)
                for col in (x-1, x+w):
                    if 0 <= col < atlas.width():
                        self.assertFalse(any(atlas.pixel(col, row) >> 24 for row in range(y, y+h)), name)

    def test_panel(self):
        subprocess.run([sys.executable, str(Path(__file__).with_name("pets_panel.py"))],
                       env=os.environ | {"QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
                       timeout=45, check=True)
