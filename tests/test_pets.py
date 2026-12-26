"""Deterministic model time, real owner hooks and isolated Qt lifecycle."""
import json
import os
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from marvin.core.activity import Activity
from marvin.core.tunnel import Tunnel
from marvin.ui.pets import acting, dialogue
from marvin.ui.pets.controller import NAMES, PetController, now, read_state, write_state
from marvin.ui.pets.events import PetEvents
from marvin.ui.pets.life import ASSETS, PetLife, load_pack


def until(life, phase):
    end = life.clock + 300000
    while life.phase != phase:
        assert life.clock < end, (life.name, life.phase, phase)
        life.advance(life.hold)


class Residents(unittest.TestCase):
    def test_travel_keeps_the_same_body_and_lands_in_both_directions(self):
        for name in NAMES:
            for start, end in [(0, 1), (1, -1), (-1, 0)]:
                with self.subTest(name=name, start=start, end=end):
                    life = PetLife(load_pack(name), {"spot": start})
                    life.walk(end)
                    positions, lifts, steps = [], [], set()
                    while life.phase in ("rise", "travel", "settle"):
                        self.assertEqual(life.frame, 0)
                        self.assertLessEqual(life.lift, 6)
                        positions.append(life.x)
                        lifts.append(life.lift)
                        steps.add(life.step)
                        life.advance(life.hold)
                    self.assertEqual(positions, sorted(positions, reverse=end < start))
                    self.assertEqual((positions[0], positions[-1]), (start*91, end*91))
                    self.assertEqual((lifts[0], lifts[-1], life.step, life.lift), (0, 0, 0, 0))
                    if name in ("iva", "sol"):
                        self.assertEqual(max(lifts), 0)
                        sign = 1 if end > start else -1
                        self.assertEqual(steps, {i*sign for i in range(17)})
                    else:
                        self.assertEqual(steps, {0})
                        self.assertGreaterEqual(max(lifts), 5)

    def test_gestures_keep_the_object_in_hand_until_put_away(self):
        for name in NAMES:
            pack = load_pack(name)
            clips = pack["clips"]
            for hobby in pack["hobbies"]:
                with self.subTest(name=name, hobby=hobby["id"]):
                    grip = clips[hobby["setup"]["clip"]][-1][0]
                    self.assertNotEqual(grip, 0)
                    self.assertEqual(clips[hobby["away"]["clip"]][0][0], grip)
                    gestures = [*hobby["beats"], *hobby["accents"], hobby["review"], hobby["notice"]]
                    for gesture in gestures:
                        track = clips[gesture["clip"]]
                        self.assertEqual((track[0][0], track[-1][0]), (grip, grip))
                        self.assertNotIn(0, [pose for pose, _ in track])

    @patch("marvin.ui.pets.controller.now")
    def test_slow_paint_does_not_accumulate_or_skip_the_next_pose(self, clock):
        controller = Mock()
        controller.life = life = PetLife(load_pack("orbi"))
        life.cue("setup", "life_chart_setup")
        controller.last_tick = 100
        clock.return_value = 109
        PetController.publish(controller)
        controller.timer.start.assert_called_once_with(life.hold - 9)
        clock.return_value = 100 + life.hold + 80
        PetController.advance(controller)
        self.assertEqual(life.index, 1)
        self.assertEqual(life.hold, life.track[1][1])
        clock.return_value += life.hold + 4
        PetController.advance(controller)
        self.assertEqual(life.hold, life.track[2][1] - 4)

    def test_pixel_travel_uses_registered_drawings(self):
        for name in NAMES:
            pack = load_pack(name)
            clips = pack["clips"]
            for destination, gaze in ((1, "gazeRight"), (-1, "gazeLeft")):
                life = PetLife(pack)
                life.walk(destination)
                allowed = {f for k in ("quiet", gaze) for f, _ in clips[k]}
                walk = clips.get(gaze.replace("gaze", "walk"))
                if walk:
                    allowed = {0, clips[gaze][3][0], *(f for f, _ in walk)}
                poses = []
                while life.phase in ("rise", "travel", "settle"):
                    poses.append(life.pose)
                    self.assertIn(life.pose, allowed)
                    _, _, _, _, height, _, row, _ = pack["frames"][life.pose]
                    self.assertLessEqual(height * 113 / row + life.lift, 121)
                    life.advance(life.hold)
                self.assertEqual((poses[0], poses[-1]), (0, 0))
                if walk:
                    self.assertEqual(set(poses), allowed)
                    turn = [0, clips[gaze][3][0]]
                    self.assertEqual(poses, turn + [f for f, _ in walk] * 2 + turn[::-1])
                else:
                    self.assertIn(clips[gaze][3][0], poses)

    def test_no_legacy_legs_or_oversized_blink_during_sleep(self):
        for name in NAMES:
            pack = load_pack(name)
            life = PetLife(pack, {"spot": 1, "energy": .1}, rng=random.Random(44))
            legacy = {f for k, track in pack["clips"].items()
                      if k.startswith(("rise", "walk", "settle")) or k in ("getUp", "sitDown")
                      for f, _ in track if f}
            until(life, "sit")
            while life.phase != "rest":
                self.assertNotIn(life.frame, legacy)
                self.assertLess(life.clock, 140000)
                life.advance(life.hold)
        koda = load_pack("koda")
        for key in ("blink", "rest_sleepIn", "rest_sleepLoop", "rest_sleepShift", "rest_wake"):
            for frame, _ in koda["clips"][key]:
                cell = koda["frames"][frame]
                self.assertLessEqual(cell[3] * 113 / cell[7], 100)

    def test_notice_looks_at_pointer_without_scanning_the_other_side(self):
        for name in NAMES:
            for side, opposite in (("Left", "Right"), ("Right", "Left")):
                life = PetLife(load_pack(name))
                life.offer("notice", side)
                until(life, "reaction")
                gaze = life.pack["clips"]["gaze" + side]
                self.assertEqual(life.track[0][0], 0)
                self.assertEqual(life.track[-1][0], 0)
                self.assertEqual([f for f, _ in life.track].count(gaze[3][0]), 1)
                self.assertIn((gaze[3][0], 540), life.track)
                self.assertNotIn(life.pack["clips"]["gaze" + opposite][3][0],
                                 [f for f, _ in life.track])

                life.advance(life.hold)
                self.assertEqual(life.pose, gaze[3][0])
                self.assertLessEqual(life.clock, 250)
                self.assertTrue(life.offer("tap"))
                life.advance(220)
                self.assertEqual(life.reaction, "tap")
                self.assertGreater(life.index, 0)
                self.assertEqual(life.aside, dialogue.LINES[name]["tap"][0])

    def test_tap_during_a_habit_returns_by_the_matching_hand_pose(self):
        for name in NAMES:
            pack = load_pack(name)
            item, _ = acting.HABITS[name]
            away = pack["clips"][f"life_{item}_away"]
            for index, (pose, _) in enumerate(pack["clips"][f"life_{item}_setup"]):
                if not pose:
                    continue
                with self.subTest(name=name, pose=pose):
                    life = PetLife(pack)
                    life.cue("pause", "habit")
                    for _ in range(index):
                        life.advance(life.hold)
                    self.assertTrue(life.offer("tap"))
                    self.assertEqual(life.pose, pose)
                    remaining = []
                    while life.phase == "pause":
                        remaining.append(life.pose)
                        life.advance(life.hold)
                    closing = [f for f, _ in away]
                    self.assertEqual(remaining, closing[closing.index(pose):])
                    self.assertEqual(life.reaction, "tap")
                    self.assertFalse(life.history)

    def test_openings_use_compatible_poses_and_water_only_once(self):
        from marvin.ui.pets.life import OPENINGS
        seen = set()
        for name in NAMES:
            pack = load_pack(name)
            for h in pack["hobbies"]:
                life = PetLife(pack, rng=random.Random(28))
                life.begin(h)
                life.arrive()
                anchor = life.track[-1][0]
                seen.add(h["id"])
                clips = []
                while life.phase not in ("finish", "putDown"):
                    if life.phase == "activity" and life.index == 0:
                        self.assertEqual((life.track[0][0], life.track[-1][0]), (anchor, anchor))
                        clips.append(life.clip)
                    life.advance(life.hold)
                expected = [h["beats"][i]["clip"] for i in OPENINGS[h["id"]]]
                self.assertEqual(clips[:len(expected)], expected)
                self.assertTrue(all(a != b for a, b in zip(clips, clips[1:])))
                if h["id"] == "garden":
                    self.assertEqual(clips.count("life_garden_beat1"), 1)
        self.assertEqual(seen, set(OPENINGS))

    def test_actions_settle_before_the_next_movement(self):
        for name in NAMES:
            pack = load_pack(name)
            for hobby in pack["hobbies"]:
                with self.subTest(name=name, hobby=hobby["id"]):
                    life = PetLife(pack, rng=random.Random(44))
                    life.begin(hobby)
                    life.arrive()
                    until(life, "activity")
                    for _ in range(3):
                        self.assertIn(life.phase, ("activity", "review"))
                        self.assertGreaterEqual(life.track[-1][1] * life.tempo, 400)
                        self.assertGreaterEqual(sum(t for _, t in life.track) * life.tempo, 900)
                        while life.index < len(life.track) - 1:
                            life.advance(life.hold)
                        life.advance(life.hold)
                    while life.index < len(life.track) - 1:
                        life.advance(life.hold)
                    self.assertTrue(life.offer("tap"))
                    self.assertLessEqual(life.hold, 90)

    def test_coffee_and_part_stay_in_hand(self):
        koda = load_pack("koda")["clips"]
        self.assertEqual([f for f, _ in koda["life_coffee_beat0"]], [25, 26, 27, 25])
        iva = load_pack("iva")
        part = next(h for h in iva["hobbies"] if h["id"] == "part")
        for gesture in part["beats"] + part["accents"]:
            self.assertEqual({f for f, _ in iva["clips"][gesture["clip"]]}, {25, 26})

    def test_tap_shortens_rest_but_preserves_the_hand_motion(self):
        life = PetLife(load_pack("mira"), rng=random.Random(19))
        until(life, "activity")
        self.assertEqual(life.clip, "life_archive_beat0")
        original = life.pack["clips"][life.clip]
        self.assertEqual(life.track[:-1], original[:-1])
        self.assertGreater(life.track[-1][1], original[-1][1])
        self.assertTrue(life.offer("tap"))
        for frame, _ in original:
            self.assertEqual(life.pose, frame)
            life.advance(life.hold)
        self.assertEqual(life.phase, "tidy")
        until(life, "reaction")
        until(life, "activity")
        self.assertEqual(life.clip, "life_archive_beat2")

    def test_habits_and_greetings_start_and_end_in_neutral_pose(self):
        for name in NAMES:
            life = PetLife(load_pack(name))
            clips = life.pack["clips"]
            item, gesture = acting.HABITS[name]
            anchor = clips[f"life_{item}_setup"][-1][0]
            self.assertEqual((clips[gesture][0][0], clips[gesture][-1][0],
                              clips[f"life_{item}_away"][0][0]), (anchor,)*3)
            until(life, "pause")
            self.assertEqual(life.clip, "habit")
            self.assertFalse(life.history)
            self.assertIsNone(life.job)
            self.assertEqual(life.track, acting.habit(clips, name))
            self.assertNotEqual(acting.greeting(clips, name), acting.greeting(clips, name, returning=True))
            for kind in ("tap", "returned", "success", "confirm", "error"):
                life = PetLife(life.pack, rng=random.Random(44))
                self.assertTrue(life.offer(kind))
                until(life, "reaction")
                self.assertEqual((life.track[0][0], life.track[-1][0]), (0, 0))
                self.assertTrue(all(0 <= f < len(life.pack["frames"]) and t > 0 for f, t in life.track))
                if kind == "tap":
                    self.assertEqual(life.track, clips["hello"])
                    self.assertEqual(len({f for f, _ in life.track[1:-1]}), 16)
                if kind == "error":
                    self.assertIn(clips["error"][3][0], [f for f, _ in life.track])
                if kind == "success":
                    self.assertIn(clips["success"][3][0], [f for f, _ in life.track])

    def test_second_tap_shows_the_object_in_hand_in_every_hobby(self):
        for name in NAMES:
            pack = load_pack(name)
            for h in pack["hobbies"]:
                life = PetLife(pack, rng=random.Random(44))
                life.begin(h)
                life.arrive()
                until(life, "activity")
                job = life.job
                self.assertTrue(life.offer("tap"))
                until(life, "reaction")
                self.assertFalse(life.offer("tap"))
                until(life, "activity")
                life.advance(1400)
                self.assertTrue(life.offer("tap"))
                until(life, "attend")
                self.assertIs(life.job, job)
                self.assertEqual(life.reaction, "tap")
                self.assertEqual(life.clip, acting.SHOW[h["id"]])
                self.assertEqual(life.aside, dialogue.SHOW[h["id"]][0])
                self.assertEqual(life.track[0][0], life.track[-1][0])
                self.assertNotEqual(life.frame, 0)
                self.assertEqual(life.station_state()[life.spot+1], -1)

    def test_long_rest_blinks_and_remains_interruptible(self):
        for name in NAMES:
            life = PetLife(load_pack(name))
            life.still("repose", 5100)
            self.assertTrue(any(f for f, _ in life.track))
            self.assertAlmostEqual(sum(t for _, t in life.track), 5100)
            life.offer("tap")
            life.advance(135)
            self.assertEqual(life.reaction, "tap")

    def test_first_projects_and_breaks(self):
        projects = {
            "koda": ["console", "coffee", "console"],
            "mira": ["archive", "bookmark", "archive"],
            "iva": ["plans", "assembly", "part"],
            "orbi": ["chart", "radar", "radio"],
            "nimi": ["calibration", "data", "hologram"],
            "sol": ["seeds", "garden", "pear"],
            "rin": ["tuning", "beat", "cookie"],
            "sei": ["leaves", "brew", "tea"],
        }
        for name, sequence in projects.items():
            with self.subTest(name=name):
                life = PetLife(load_pack(name), rng=random.Random(3))
                for activity in sequence:
                    until(life, "setup")
                    self.assertEqual(life.activity, activity)
                    until(life, "activity")

    def test_intermission_survives_restart_and_priority_event(self):
        for name in ("koda", "mira"):
            life = PetLife(load_pack(name), rng=random.Random(285))
            until(life, "putDown")
            before = life.job.snapshot()
            until(life, "activity")
            short = life.activity
            life = PetLife(life.pack, life.snapshot(), 8000)
            self.assertEqual(life.saved_work.snapshot(), before)
            until(life, "activity")
            life.offer("confirm")
            until(life, "reaction")
            self.assertEqual(life.clip, "confirm")
            until(life, "setup")
            self.assertEqual(life.activity, short)
            until(life, "finish")
            until(life, "setup")
            self.assertEqual(life.job.snapshot(), before)
            self.assertIsNone(life.saved_work)
            until(life, "finish")
            self.assertEqual(life.activity, before["id"])

    def test_attention_keeps_item_and_follows_pointer_at_rest(self):
        for name in NAMES:
            life = PetLife(load_pack(name), rng=random.Random(6))
            life.offer("notice", "Left")
            until(life, "reaction")
            self.assertEqual(life.clip, "gazeLeft")
            until(life, "review")
            self.assertEqual(life.station_state()[life.spot+1], -1)
            life.offer("request")
            until(life, "attend")
            life.offer("tap")
            until(life, "tidy")
            until(life, "reaction")
            self.assertEqual(life.clip, "touch")

    def test_sleep_continues_on_reopen_until_deliberate_touch(self):
        life = PetLife(load_pack("sei"), {"spot": 1, "sleepLeftMs": 110000}, 45000)
        life.advance(3500)
        self.assertTrue(life.phase.startswith("sleep"))
        self.assertEqual(life.snapshot()["sleepLeftMs"], 61500)
        life.offer("tap")
        until(life, "wake")
        until(life, "reaction")
        self.assertEqual(life.clip, "touch")

    def test_orbi_distinguishes_hover_outage_and_return_with_map_in_hand(self):
        life = PetLife(load_pack("orbi"), rng=random.Random(44))
        until(life, "activity")
        for kind, expected in (("notice", "var_chart_accent0"), ("lost", "life_chart_review"),
                               ("back", "var_chart_accent2")):
            self.assertTrue(life.offer(kind))
            until(life, "attend")
            self.assertEqual(life.clip, expected)
            self.assertEqual(life.station_state()[1], -1)
            life.advance(5100)
            self.assertEqual(life.activity, "chart")

    def test_garden_waits_then_inspects_instead_of_watering_twice(self):
        life = PetLife(load_pack("sol"), rng=random.Random(11))
        water = life.hobbies["garden"]["beats"][1]["clip"]
        watered = False
        while life.clock < 360000:
            if life.activity == "garden" and life.phase == "activity":
                if "garden" in life.objects:
                    self.assertGreaterEqual(life.clock, life.objects["garden"][1])
                    self.assertNotEqual(life.clip, water)
                elif life.clip == water:
                    watered = True
            if life.objects.get("garden", ("",))[0] == "used":
                break
            life.advance(life.hold)
        self.assertTrue(watered)
        self.assertEqual(life.objects["garden"][0], "used")

    def test_assets_and_half_hour_without_input(self):
        from PySide6.QtGui import QImage
        index = json.loads((ASSETS / "index.json").read_bytes())["residents"]
        self.assertEqual(set(index), set(NAMES))
        for name in NAMES:
            with self.subTest(name=name):
                pack = load_pack(name)
                pages = []
                for page in pack["pages"]:
                    image = QImage(str(ASSETS / page["file"]))
                    pages.append(image)
                    self.assertEqual((image.width(), image.height()), (page["width"], page["height"]))
                self.assertEqual(len(pack["frames"]), index[name]["frames"])
                for page, x, y, w, h, anchor, row_h, row_w in pack["frames"]:
                    self.assertTrue(0 < anchor < w and min(x, y) >= 0)
                    self.assertLessEqual(x + w, pages[page].width())
                    self.assertLessEqual(y + h, pages[page].height())
                    self.assertLessEqual(w * 113 / row_w, 116)
                    self.assertLessEqual(h * 113 / row_h, 121)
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
    def test_full_body_steps(self):
        for name in ("iva", "sol"):
            pack = load_pack(name)
            for direction in ("Left", "Right"):
                cycle = pack["clips"]["walk" + direction]
                cells = [pack["frames"][f] for f, _ in cycle]
                self.assertEqual(len(cells), 16)
                self.assertEqual(len({tuple(cell[:3]) for cell in cells}), 16)
                self.assertEqual(len({tuple(cell[6:]) for cell in cells}), 1)
                heights = [cell[4] * 113 / cell[6] for cell in cells]
                self.assertLessEqual(max(heights) - min(heights), 3)
                self.assertGreater(min(heights), 108)
                life = PetLife(pack)
                life.walk(1 if direction == "Right" else -1)
                until(life, "travel")
                for i, (frame, ms) in enumerate(cycle * 2):
                    self.assertEqual(life.pose, frame)
                    if 3 <= i < 29:
                        self.assertEqual(life.hold, ms)
                    else:
                        self.assertGreater(life.hold, ms)
                    self.assertAlmostEqual(abs(life.x), i * 91 / 32)
                    life.advance(life.hold)
                self.assertEqual(life.phase, "settle")

    def test_all_shipped_animation_sheets_are_used(self):
        sheets = {page["file"] for name in NAMES for page in load_pack(name)["pages"]}
        self.assertEqual(sheets, {p.relative_to(ASSETS).as_posix()
                                  for p in (ASSETS / "redraw").glob("*.png")})

    def test_artwork_registration(self):
        from PySide6.QtGui import QImage
        for name in NAMES:
            pack = load_pack(name)
            pages = [QImage(str(ASSETS / page["file"])) for page in pack["pages"]]
            for page, x, y, w, h, *_ in pack["frames"]:
                atlas = pages[page]
                # Check that the hair has room above it, and the feet really
                # touch the baseline. Ignore translucent antialiasing pixels.
                def opaque(row):
                    return sum(atlas.pixel(col, row) >> 24 > 140 for col in range(x, x+w))
                # Nimi's hair meets the previous row at its narrowest point.
                self.assertLessEqual(opaque(y), 10 if name == "nimi" else 3, (name, x, y))
                self.assertGreater(opaque(y+6), opaque(y), (name, x, y))
                self.assertGreater(opaque(y+h-1), 0, (name, x, y))

    def test_personal_lines_and_quiet_hover(self):
        self.assertEqual(set(dialogue.LINES), set(NAMES))
        for name in NAMES:
            pack = load_pack(name)
            lines = dialogue.LINES[name]
            self.assertEqual(set(lines), set(pack["priority"]) - {"notice"})
            for kind, choices in lines.items():
                with self.subTest(name=name, kind=kind):
                    life = PetLife(pack)
                    self.assertTrue(life.offer(kind))
                    until(life, "reaction")
                    self.assertEqual(life.aside, choices[0])
                    self.assertGreaterEqual(len(set(choices)), 2)
                    self.assertEqual((life.track[0][0], life.track[-1][0]), (0, 0))
            life = PetLife(pack)
            self.assertTrue(life.offer("notice"))
            until(life, "reaction")
            self.assertFalse(life.aside)
            hello = pack["clips"]["hello"]
            self.assertEqual({pack["frames"][f][0] for f, _ in hello[1:-1]}, {len(pack["pages"]) - 1})
            poses = [pack["frames"][f] for f, _ in hello[1:-1]]
            self.assertEqual(len(poses), 16)
            # Distinct cells, not duplicate IDs or a reversed run of eight frames.
            self.assertEqual(len({tuple(cell[:3]) for cell in poses}), len(poses))
            self.assertTrue(all(60 <= ms <= 500 for _, ms in hello))

    def test_reconnect_during_a_lost_signal_gesture(self):
        for name in NAMES:
            life = PetLife(load_pack(name))
            self.assertTrue(life.offer("lost"))
            until(life, "reaction")
            self.assertEqual(life.aside, dialogue.LINES[name]["lost"][0])
            self.assertTrue(life.offer("back"))
            until(life, "rest")
            until(life, "reaction")
            self.assertEqual(life.aside, dialogue.LINES[name]["back"][0])

    def test_quiet_after_result(self):
        life = PetLife(load_pack("koda"))
        self.assertTrue(life.offer("success"))
        until(life, "reaction")
        life.advance(6000)
        life.still("rest", 800)
        self.assertTrue(life.offer("lost"))
        until(life, "reaction")
        self.assertNotIn("lost", life.aside_index)
        self.assertGreater(life.clock - life.aside_at, 2800)

    def test_personal_greetings_continue_after_switching_resident(self):
        for name in NAMES:
            first = PetLife(load_pack(name))
            first.offer("tap")
            until(first, "reaction")
            again = PetLife(first.pack, first.snapshot(), 1000)
            self.assertFalse(again.aside)
            again.offer("tap")
            until(again, "reaction")
            self.assertNotEqual(first.aside, again.aside, name)
            self.assertNotEqual(first.track, again.track, name)

    def test_click_during_blink_does_not_wait_through_the_rest(self):
        for name in NAMES:
            life = PetLife(load_pack(name))
            life.still("rest", 4500)
            life.advance(life.hold)
            self.assertTrue(life.offer("tap"))
            life.advance(450)
            self.assertEqual(life.reaction, "tap", name)

    def test_activity_baseline_does_not_cancel_user_tap(self):
        controller = Mock()
        controller.events = PetEvents()
        controller.life = life = PetLife(load_pack("orbi"))
        life.offer("tap")
        PetController.accept(controller, {"activity": Activity().since(None, 0)})
        life.advance(160)
        self.assertEqual(life.reaction, "tap")
        life.pending = ("success", "Right", 1500)
        PetController.accept(controller, {"activity": Activity().since(None, 0)})
        self.assertIsNone(life.pending)

    def test_personal_taps_rotate(self):
        for name in NAMES:
            life = PetLife(load_pack(name))
            self.assertTrue(life.offer("tap"))
            until(life, "reaction")
            first = life.track
            self.assertEqual(life.aside, dialogue.LINES[name]["tap"][0])
            self.assertFalse(life.offer("tap"))
            self.assertEqual(life.aside_index, {"tap": 1})
            life.advance(3000)
            life.still("rest", 900)
            self.assertTrue(life.offer("tap"))
            until(life, "reaction")
            self.assertNotEqual(first, life.track)
            self.assertEqual(life.aside, dialogue.LINES[name]["tap"][1])
            self.assertEqual(life.aside_at, life.clock)

    def test_panel(self):
        subprocess.run([sys.executable, str(Path(__file__).with_name("pets_panel.py"))],
                       env=os.environ | {"QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
                       timeout=45, check=True)
