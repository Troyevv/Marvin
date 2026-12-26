"""Marvin Pets. All durations are in model milliseconds, independent of Qt and UTC."""
from dataclasses import dataclass
import json
import math
from pathlib import Path
import random

from . import acting, dialogue

ASSETS = Path(__file__).with_name("assets")
# A first project gives each resident a recognisable introduction. Later
# projects can start elsewhere, but preparation still leads to its payoff.
ROUTINES = {
    "koda": ("console",),
    "iva": ("plans", "assembly", "part"),
    "orbi": ("chart", "radar", "radio"),
    "nimi": ("calibration", "data", "hologram"),
    "sol": ("seeds", "garden", "pear"),
    "mira": ("archive",),
    "rin": ("tuning", "beat", "cookie"),
    "sei": ("leaves", "brew"),
}
# Indices into each hobby's authored beats. After the opening phrase the
# resident improvises. A visit continues at the same beat after a break.
OPENINGS = {
    "console": (1, 0, 2), "book": (2, 0, 1), "coffee": (1, 0),
    "plans": (0, 1, 2), "assembly": (2, 0, 1), "part": (0, 2, 1),
    "chart": (0, 1, 2), "radar": (0, 1), "radio": (2, 0, 1),
    "calibration": (0, 2, 1), "data": (2, 0, 1), "hologram": (2, 0, 1),
    "seeds": (0, 2, 1), "garden": (0, 1, 3), "pear": (0, 1, 2),
    "archive": (0, 2, 1, 3), "letter": (0, 2, 1), "bookmark": (2, 0, 1),
    "tuning": (2, 0, 1), "beat": (0, 1, 2), "cookie": (2, 0, 1),
    "leaves": (1, 0, 2), "brew": (0, 1, 2), "tea": (1, 0, 2),
    "biscuit": (2, 0, 1),
}
# Rest at the shared hand pose between actions. These pauses are cut short
# by input, so a long look at a page never delays a tap.
SETTLE_MS = {"archive": 1110, "letter": 930, "book": 1040, "chart": 810,
             "console": 580, "plans": 720, "garden": 880, "tuning": 750,
             "beat": 440, "tea": 1260, "brew": 1050, "leaves": 950}
BREAKS = {"console": "coffee", "archive": "bookmark"}
# Existing prop-specific gestures. No success clip for a transport change.
RECONNECTED = {
    "chart": "var_chart_accent2", "radar": "var_radar_accent2",
    "radio": "var_radio_accent1", "beat": "var_beat_accent2",
    "brew": "var_brew_accent1", "garden": "var_garden_accent1",
    "archive": "var_archive_accent2", "coffee": "var_coffee_accent1",
}
COOLDOWN = {"notice": 14000, "tap": 2750, "error": 7000, "briefing": 18000}
HOLDING = {"setup", "activity", "review", "finish", "tidy", "attend", "putDown"}
WALKERS = {"iva", "sol"}
LIFT = (0, 1, 2, 4, 5)


def load_pack(name):
    """Called on the appearance worker. Only the selected manifest is read."""
    profiles = json.loads((ASSETS / "profiles.json").read_bytes())
    habitat = profiles["habitat"][name]
    pack = json.loads((ASSETS / name / "resident.json").read_bytes())
    scene = json.loads((ASSETS / "scenes/scene.json").read_bytes())
    if (pack["id"] != name or pack["version"] != 1
            or any(not (0 <= page < len(pack["pages"]) and 0 <= anchor <= w
                        and 0 < h <= height + 10 and min(w, height, width) > 0 and min(x, y) >= 0
                        and x + w <= pack["pages"][page]["width"] and y + h <= pack["pages"][page]["height"])
                   for page, x, y, w, h, anchor, height, width in pack["frames"])
            or len(habitat["spots"]) != len(pack["hobbies"])
            or any(not track or any(not 0 <= f < len(pack["frames"]) or t <= 0 for f, t in track)
                   for track in pack["clips"].values())):
        raise ValueError("invalid resident")
    return dict(pack, habitat=habitat, traits=profiles["temperament"][name],
                soft=profiles["soft"], priority=profiles["priority"], props=scene["propsByResident"][name])


@dataclass
class Work:
    hobby: dict
    left: float
    beats: int
    inspect: int
    last_beat: str = ""
    last_review: str = ""

    def snapshot(self):
        return dict(id=self.hobby["id"], leftMs=max(100, self.left),
                    beats=self.beats, inspectAt=self.inspect)


def bounded(value, maximum, minimum=0):
    if type(value) not in (int, float) or not minimum <= value <= maximum:
        raise ValueError("invalid checkpoint")
    return value


class PetLife:
    def __init__(self, pack, saved=None, gap=0, rng=None):
        self.pack = pack
        self.name = pack["id"]
        self.profile, self.traits = pack["habitat"], pack["traits"]
        self.rng = rng or random.Random()
        self.spots = {h["id"]: s for h, s in zip(pack["hobbies"], self.profile["spots"])}
        self.hobbies = {h["id"]: h for h in [*pack["hobbies"], pack["rare"], pack["rareAlt"]]}
        self.clock = self.last_user = 0
        self.job = self.saved_work = self.pending = None
        self.reacted = {}
        self.gesture_at = -math.inf
        self.reaction = ""
        self.work_at = 0
        self.aside = ""
        self.aside_at = -math.inf
        self.last_habit = -math.inf
        self.dirty = False
        state = saved or {}
        if (state.get("spot", 0) not in (-1, 0, 1)
                or not isinstance(state.get("history", []), list)
                or not isinstance(state.get("recentGestures", []), list)):
            raise ValueError("invalid state")
        # Remember only the next line per event or activity. Never restore
        # an old caption, an input event or the contents of a task.
        self.aside_index = {
            key: int(bounded(index, 2 * len(dialogue.LINES[self.name].get(key) or dialogue.SHOW[key])))
            for key, index in state.get("lines", {}).items()
            if key in dialogue.LINES[self.name] or key in self.spots
        }
        self.spot = int(bounded(state.get("spot", 0), 1, -1))
        self.x = self.spot * 91
        self.energy = bounded(state.get("energy", .88), 1)
        self.history = state.get("history", [])[-6:].copy()
        self.gestures = state.get("recentGestures", [])[-2:].copy()
        if (any(h not in self.hobbies for h in self.history)
                or any(c not in pack["clips"] for c in self.gestures)):
            raise ValueError("unknown history")
        self.last_rare = state.get("lastRare")
        if self.last_rare not in (None, pack["rare"]["id"], pack["rareAlt"]["id"]):
            raise ValueError("unknown episode")
        self.rare_at = (bounded(state["rareLeftMs"], 810000) if "rareLeftMs" in state
                        else self.rng.uniform(207000, 325000))
        self.nap_at = bounded(state.get("napGateLeftMs", 0), 85000)
        self.nap_end = bounded(state.get("sleepLeftMs", 0), 123000)
        self.objects = {}
        for key, obj in state.get("objects", {}).items():
            if key not in self.hobbies or obj["state"] not in ("used", "waiting", "readied"):
                raise ValueError("unknown object")
            self.objects[key] = (obj["state"], bounded(obj["leftMs"], 90000))
        gap = max(0, min(gap, 28800000))
        sleeping = self.nap_end > 0 and self.spot == 1
        if gap >= 40000 or sleeping:
            self.clock = self.last_user = gap
            self.energy = min(1, self.energy + gap / (100000 if sleeping else 290000))
        if (job := state.get("job")) and gap <= 900000 and not sleeping:
            self.job = self.restore_work(job)
            if resume := state.get("resume"):
                if BREAKS.get(resume["id"]) != self.activity:
                    raise ValueError("unrelated break")
                self.saved_work = self.restore_work(resume)
        if sleeping and gap >= self.nap_end:
            self.cue("wake", "rest_wake")
        elif sleeping:
            self.still("sleep", min(1100, self.nap_end - gap), pack["clips"]["rest_sleepLoop"][0][0])
        else:
            self.still("rest", 640 if self.job or gap >= 40000 else self.rng.uniform(760, 1400))
        if gap >= 40000 and not sleeping:
            self.offer("returned")

    def restore_work(self, job):
        return Work(self.hobbies[job["id"]], bounded(job["leftMs"], 80000, 1),
                    int(bounded(job["beats"], 120)), int(bounded(job["inspectAt"], 128, 1)))

    def snapshot(self):
        return dict(spot=self.spot, energy=self.energy, history=self.history.copy(),
                    lines=self.aside_index.copy(), recentGestures=self.gestures.copy(), lastRare=self.last_rare,
                    rareLeftMs=max(12000, self.rare_at - self.clock),
                    napGateLeftMs=max(0, self.nap_at - self.clock),
                    sleepLeftMs=max(1, self.nap_end - self.clock) if self.phase.startswith("sleep") else 0,
                    objects={key: dict(state=s, leftMs=max(0, t - self.clock))
                             for key, (s, t) in self.objects.items()},
                    job=self.job and self.job.snapshot(),
                    resume=self.saved_work and self.saved_work.snapshot())

    @property
    def activity(self):
        return self.job.hobby["id"] if self.job else ""

    @property
    def frame(self):
        return self.track[self.index][0]

    @property
    def pose(self):
        if self.phase not in ("rise", "travel", "settle"):
            return self.frame
        if step := self.step:
            return self.walk_cycle[abs(step) - 1][0]
        side = "Right" if self.direction == 1 else "Left"
        gaze = self.pack["clips"]["gaze" + side]
        if self.name in WALKERS:
            # Eyes lead the turn. Look forward again only after the stop.
            looking = self.index > 0 if self.phase == "rise" else self.index == 0
            return gaze[3][0] if looking else 0
        if self.phase == "rise":
            return gaze[min(self.index, 3)][0]
        if self.phase == "settle":
            return gaze[min(-1, self.index - 4)][0]
        # During the crossing keep the eyes on the destination. The
        # take-off and landing already contain their own eye movements.
        return gaze[3][0]

    def cue(self, phase, clip, tempo=1):
        self.phase, self.clip, self.tempo = phase, clip, tempo
        clips = self.pack["clips"]
        if clip == "habit":
            self.track = acting.habit(clips, self.name)
            self.last_habit = self.clock
        elif phase == "reaction":
            self.track = acting.response(clips, self.name, self.reaction, clip,
                                         self.aside_index.get(self.reaction, 0))
        else:
            self.track = clips[clip]
        if phase == "setup":
            self.work_at = self.clock
        if clip == "blink":
            # Use the full close/reopen sequence. Keep the anticipation and
            # recovery, with a much shorter closure than a sleepy blink.
            quiet = self.pack["clips"]["quiet"]
            self.track = [(0, 360), *((f, 35 if ms < 90 else 70) for f, ms in quiet[1:-1]), (0, 490)]
        self.index = 0
        self.hold = self.track[0][1] * tempo

    def still(self, phase, duration, frame=0):
        self.phase, self.clip, self.tempo = phase, "hold", 1
        self.track, self.index, self.hold = [(frame, duration)], 0, duration
        if phase in ("rest", "repose") and duration >= 2100 and not self.pending:
            # One quiet blink inside a long rest. Preserve the scheduled end
            # and interrupt at a neutral pose, even during the first hold.
            blink = [(f, 38) for f, _ in self.pack["clips"]["quiet"][1:-1]]
            spare = duration - sum(ms for _, ms in blink)
            self.hold = spare * (.39 if self.profile["restless"] else .57)
            self.track = [(0, self.hold), *blink, (0, spare - self.hold)]

    def presence(self):
        if self.clock - self.last_user > 40000:
            self.offer("returned")
        self.last_user = self.clock

    def expire(self):
        if self.pending and self.pending[2] < self.clock:
            self.pending = None

    def clear_remote_event(self):
        if self.pending and self.pending[0] not in ("tap", "notice", "returned"):
            self.pending = None

    def offer(self, kind, side="Right"):
        self.expire()
        priority = self.pack["priority"]
        if kind == "tap" and self.pending and self.pending[0] == "returned":
            self.pending = None
        if kind in ("lost", "back") and self.pending and self.pending[0] in ("lost", "back"):
            # A brief outage resolved before a safe pose. Don't act it out later.
            if self.pending[0] != kind:
                self.pending = None
            return False
        if (kind not in priority
                or (kind in self.pack["soft"] and self.clock - self.gesture_at < 5000
                    and not (kind == "back" and self.reacted.get("lost") == self.gesture_at)
                    and not (kind in ("request", "background") and self.clock - self.gesture_at >= 1800
                             and self.reacted.get("tap") == self.gesture_at))
                or self.clock - self.reacted.get(kind, -math.inf) < COOLDOWN.get(kind, 11000)
                or self.pending and priority[self.pending[0]] >= priority[kind]
                or self.phase == "reaction" and priority[kind] <= priority[self.reaction]
                and not (self.reaction == "lost" and kind == "back")):
            return False
        self.pending = kind, side, self.clock + (16000 if kind in ("error", "briefing") else 9500)
        if self.phase == "reaction" and self.reaction == "notice":
            self.hold = min(self.hold, 85)
        elif self.phase in ("rest", "repose") or self.phase == "pause" and self.frame == 0:
            self.hold = min(self.hold, 130)
        elif self.phase in ("activity", "review", "attend") and self.index == len(self.track) - 1:
            self.hold = min(self.hold, 90)
        elif self.phase == "sleep" and priority[kind] >= 2:
            self.hold = min(self.hold, 380)
        return True

    def varied(self, options, *, idle=False):
        clips = [c for c in dict.fromkeys(options) if c in self.pack["clips"]]
        choices = ([c for c in clips if c not in self.gestures]
                   or [c for c in clips if c not in self.gestures[-1:]] or clips)
        clip = self.rng.choice(choices)
        # Idle blinks between two requests must not evict the last reply.
        if not idle:
            self.gestures = self.gestures[-1:] + [clip]
        return clip

    def speak(self, kind, holding=False):
        # A passive hover is always silent. Brief ambient events must not
        # drown out the previous line, except for a restored connection.
        if kind not in dialogue.LINES[self.name]:
            return
        recovered = kind == "back" and self.reacted.get("lost") == self.aside_at
        if kind in self.pack["soft"] and not recovered and self.clock - self.aside_at < 11000:
            return
        item = self.activity if holding and kind == "tap" else ""
        key = item or kind
        choices = dialogue.SHOW[item] if item else dialogue.LINES[self.name][kind]
        index = self.aside_index.get(key, 0)
        self.aside = choices[index % len(choices)]
        # Keep the two alternating gestures in phase with the line cycle.
        self.aside_index[key] = index % (2 * len(choices)) + 1
        self.aside_at = self.clock

    def react(self, holding=False):
        kind, side, _ = self.pending
        self.pending = None
        first = kind not in self.reacted
        self.reacted[kind] = self.gesture_at = self.clock
        self.reaction = kind
        if holding:
            h = self.job.hobby
            options = []
            # Reserve the most legible look up from the prop for a real
            # interruption. A spontaneous inspection has a different rhythm.
            attention = next((e for e in h["accents"] if e.get("kind") == "attention"), h["notice"])
            preferred = attention["clip"]
            if kind == "tap":
                preferred = acting.SHOW.get(self.activity, preferred)
            elif kind in ("background", "lost"):
                preferred = h["review"]["clip"]
            elif kind == "result":
                preferred = next((e["clip"] for e in h["accents"] if e.get("kind") == "posture"), preferred)
            elif kind == "back":
                preferred = RECONNECTED.get(self.activity, preferred)
            for clip in [preferred, h["review"]["clip"]]:
                track = self.pack["clips"][clip]
                if track[0][0] == self.frame == track[-1][0]:
                    options.append(clip)
            if options:
                chosen = options[0] if first or kind in ("tap", "lost", "back", "background") else self.varied(options)
                self.speak(kind, holding=True)
                self.cue("attend", chosen, {"lost": 1.16, "back": .94}.get(kind, 1.04))
                if kind == "lost":
                    self.hold += 145
            else:
                self.reaction = ""
                self.beat()
            return
        self.speak(kind)
        gl = self.traits["glance"]
        p = self.profile
        choices = {
            "request": [p["watch"], *gl], "background": gl, "result": [p["brief"], *gl],
            "success": ["success"] if first else ["success", *self.traits["warm"]],
            "error": [p["fail"]] if first else [p["fail"], *self.traits["worry"]],
            "briefing": [p["brief"], *gl], "returned": ["touch"],
            "confirm": ["confirm"] if first else ["confirm", "think", "gazeRight", "gazeLeft"],
            "notice": ["gaze" + side], "tap": ["touch"],
            "lost": ["think"], "back": ["gazeRight", "gazeLeft"],
        }
        # Some 'watch' clips start with a tool already in hand.
        neutral = [c for c in choices[kind] if self.pack["clips"][c][0][0] == 0]
        self.cue("reaction", self.varied(neutral or gl), {"rin": .98, "sei": 1.04}.get(self.name, 1))

    @property
    def quiet(self):
        return self.clock - self.last_user > self.profile["quiet"] * 1000

    def station_state(self):
        ready = {self.spots.get(key, 0) for key, (state, until) in self.objects.items()
                 if state == "waiting" or until > self.clock}
        held = self.phase in HOLDING and self.frame != 0
        return tuple(-1 if held and s == self.spot else int(s in ready)
                     for s in (-1, 0, 1))

    def weight(self, h):
        key = h["id"]
        spot = self.spots[key]
        previous = self.history[-1] if self.history else None
        age = 1 + self.history[::-1].index(key) if key in self.history else None
        factor = min(1, .24 * age) if age else 1.55
        if key in self.hobbies.get(previous, {}).get("follow", ()):
            factor *= 1.8
        if spot == self.spot:
            factor *= 1.15
        if self.objects.get(key, ("",))[0] == "waiting":
            factor *= 2.3
        if self.quiet and spot == 1:
            factor *= 1.5
        return h["weight"] * factor

    def choose(self):
        route = ROUTINES[self.name]
        previous = self.history[-1] if self.history else None
        if not previous:
            return self.hobbies[route[0]]
        if self.name == "sei":
            state, until = self.objects.get("brew", ("", 0))
            if state == "readied" and until > self.clock:
                return self.hobbies["tea"]
        if self.name == "sol":
            state, until = self.objects.get("garden", ("", 0))
            if state == "waiting" and until <= self.clock and previous != "garden":
                return self.hobbies["garden"]
        if self.clock > self.rare_at and self.energy > .66:
            rare = self.pack["rare"]
            if self.last_rare == rare["id"]:
                rare = self.pack["rareAlt"]
            self.rare_at = self.clock + self.rng.uniform(*((380000, 620000) if self.last_rare
                                                          else (195000, 275000)))
            self.last_rare = rare["id"]
            return rare
        if len(route) > 1 and previous == route[0]:
            if self.objects.get(route[1], ("", 0))[0] != "waiting":
                return self.hobbies[route[1]]
        if (len(route) == 3 and tuple(self.history[-2:]) == route[:2]
                and (route[2] not in self.history or self.rng.random() < .6)):
            return self.hobbies[route[2]]
        options = []
        for h in self.pack["hobbies"]:
            if h["id"] in ("bookmark", "tea"):
                continue
            state, until = self.objects.get(h["id"], ("", 0))
            if state != "waiting" or until <= self.clock:
                options.append(h)
        choices = [h for h in options if h["id"] not in self.history[-1:]] or options
        return self.rng.choices(choices, weights=[self.weight(h) for h in choices])[0]

    def walk(self, destination):
        self.destination = destination
        if self.spot == destination:
            self.arrive()
            return
        self.direction = 1 if destination > self.spot else -1
        self.origin = self.x
        self.dock("rise")

    def dock(self, phase):
        if self.name in WALKERS:
            self.still(phase, 125)
            self.track *= 2
        else:
            self.still(phase, 98)
            self.track *= len(LIFT)

    @property
    def lift(self):
        if self.name in WALKERS:
            return 0
        if self.phase == "rise":
            return LIFT[self.index]
        if self.phase == "settle":
            return LIFT[-1-self.index]
        if self.phase == "travel":
            return 5 + round(math.sin(self.index * math.pi / 12))
        return 0

    @property
    def step(self):
        if self.phase != "travel" or self.name not in WALKERS:
            return 0
        return self.direction * (1 + self.index % len(self.walk_cycle))

    @property
    def walk_cycle(self):
        return self.pack["clips"]["walkRight" if self.direction == 1 else "walkLeft"]

    def arrive(self):
        if self.pending and self.pending[0] not in self.pack["soft"]:
            self.react()
        elif self.job:
            self.cue("setup", self.job.hobby["setup"]["clip"])
        else:
            self.still("sit", 290)

    def inspect_after(self):
        return self.rng.randint(*self.traits["focus"]) - int(self.name == "sei" and self.activity == "brew")

    def rest(self):
        if self.pending:
            self.react()
            return
        if not self.job:
            if self.clock >= self.nap_at and (self.energy < .35 or self.quiet and self.energy < .79):
                self.walk(1)
                return
            if self.phase != "pause":
                if not self.quiet and self.clock - self.last_habit > 85000:
                    self.cue("pause", "habit", .92 if self.profile["restless"] else 1.05)
                    return
                idle = ["breath", "blink"] if self.quiet else self.traits["idle"]
                self.cue("pause", self.varied(idle, idle=True), .86 if self.profile["restless"] else 1.09)
                return
            self.begin(self.choose())
        self.dirty = True
        self.walk(self.spots.get(self.activity, 0))

    def begin(self, h):
        seconds = self.rng.uniform(*h["seconds"]) * self.profile["focus"]
        if self.saved_work:
            seconds *= .26 if h["id"] == "bookmark" else .62
        self.job = Work(h, seconds * 1000, 0, 0)
        self.job.inspect = self.inspect_after()

    def beat(self):
        job = self.job
        h = job.hobby
        if h.get("rare"):
            if self.phase == "setup":
                self.cue("activity", h["reveal"]["clip"])
            else:
                self.cue("finish", h["finish"][0]["clip"])
            return
        if job.left <= 0 and self.phase == "review":
            finish = h["finish"][(job.beats + len(self.history)) % len(h["finish"])]
            self.cue("finish", finish["clip"])
            return
        if (self.phase == "review" and self.activity in BREAKS and job.left > 3000
                and job.beats >= 6 and self.history[-1:] != [BREAKS[self.activity]]):
            self.cue("putDown", h["away"]["clip"])
            return
        if job.left <= 0 or self.phase == "activity" and job.beats >= job.inspect:
            job.inspect = job.beats + self.inspect_after()
            phase, entries, fallback = "review", h["accents"], h["review"]
        else:
            job.beats += 1
            phase, entries, fallback = "activity", h["beats"], h["beats"][0]
        if phase == "activity":
            opening = OPENINGS.get(self.activity, ())
            index = opening[job.beats-1] if job.beats <= len(opening) else None
            if self.activity == "garden" and index == 1 and self.objects.get("garden", ("",))[0] == "waiting":
                index = 2
            # Water once. Later on the same visit she only checks the leaves.
            pool = [e for i, e in enumerate(entries) if self.activity != "garden" or i not in (1, 2)]
            options = [entries[index]] if index is not None else [e for e in pool if e["clip"] != job.last_beat]
        else:
            # Reserve the demonstration for the visitor. Do not play
            # it as a random inspection immediately before the same tap.
            reserved = (job.last_review, acting.SHOW.get(self.activity))
            options = [e for e in entries if e["clip"] not in reserved and e.get("kind") != "attention"]
        chosen = (self.rng.choices(options, weights=[e.get("weight", 1) for e in options])[0]
                  if options else fallback)
        self.cue(phase, chosen["clip"], self.rng.uniform(*self.pack["motion"]))
        if phase == "activity":
            job.last_beat = self.clip
        else:
            job.last_review = self.clip
        if not self.pending:
            pose, length = self.track[-1]
            rest = SETTLE_MS.get(self.activity, 760)
            # Vary the space between gestures more than the speed of the hand.
            pause = round(rest * self.rng.uniform(.72, 1.28))
            self.track = [*self.track[:-1], (pose, length + pause)]

    def complete(self):
        key = self.activity
        self.history = self.history[-5:] + [key]
        checking = self.objects.get(key, ("",))[0] == "waiting"
        self.objects[key] = ("used", self.clock + 36000)
        if self.name == "sol" and key == "garden" and not checking:
            self.objects[key] = ("waiting", self.clock + 72000)
        if self.name == "sei" and key == "brew":
            self.objects[key] = ("readied", self.clock + 75000)
        if self.name == "sei" and key == "tea":
            self.objects.pop("brew", None)
        self.job, self.saved_work = self.saved_work, None
        self.dirty = True
        if self.pending:
            self.react()
        elif self.job:
            self.still("rest", self.rng.uniform(*self.traits["settle"]))
        else:
            self.still("repose", self.rng.uniform(*self.traits["settle"]))

    def boundary(self):
        self.expire()
        match self.phase:
            case "rise":
                stations = abs(self.destination - self.spot)
                if self.name in WALKERS:
                    # Each pair of footfalls covers half a station. Keep the
                    # neutral base frame while pose selects the walking art.
                    cycle = self.walk_cycle
                    # Slow the first and last weight transfer without moving
                    # the planted foot or pausing at the intermediate station.
                    steps = [(0, ms) for _, ms in cycle] * (2 * stations)
                    for i, factor in enumerate((1.6, 1.3, 1.1)):
                        for j in (i, -1 - i):
                            steps[j] = (0, round(steps[j][1] * factor))
                    self.still("travel", steps[0][1])
                    self.track = steps
                else:
                    self.still("travel", 32 + .3 * self.profile["pace"])
                    self.track *= 32 * stations
            case "travel":
                self.spot = self.destination
                self.x = 91 * self.spot
                self.dock("settle")
            case "settle":
                self.dirty = True
                self.arrive()
            case "sit":
                self.nap_end = self.clock + self.rng.uniform(*self.profile["nap"]) * 1000
                self.dirty = True
                self.cue("sleepIn", "rest_sleepIn")
            case "sleep" | "sleepIn" | "sleepBreath":
                if self.clock >= self.nap_end or self.pending and self.pack["priority"][self.pending[0]] >= 2:
                    self.cue("wake", "rest_wake")
                elif self.phase == "sleep":
                    self.cue("sleepBreath", "rest_sleepShift" if self.rng.random() < .25 else "rest_sleepLoop", 1.25)
                else:
                    self.still("sleep", min(self.nap_end - self.clock, self.rng.uniform(4500, 10300)), self.frame)
            case "wake":
                self.still("riseFromRest", 210 if self.pending or self.profile["restless"] else 390)
            case "riseFromRest":
                self.nap_at = self.clock + 85000
                self.dirty = True
                if self.pending:
                    self.react()
                else:
                    self.still("rest", self.rng.uniform(2500, 4700))
            case "attend":
                self.reaction = ""
                if self.pending and self.pending[0] not in self.pack["soft"]:
                    self.cue("tidy", self.job.hobby["away"]["clip"])
                else:
                    self.beat()
            case "reaction":
                upset = self.reaction == "error"
                self.reaction = ""
                delay = self.rng.uniform(*((920, 1430) if upset else self.traits["interrupt"]))
                self.still("rest", 130 if self.pending else delay + 340)
            case "tidy":
                if self.pending:
                    self.react()
                else:
                    self.still("rest", 420)
            case "finish":
                self.complete()
            case "putDown":
                self.saved_work = self.job
                self.objects[self.activity] = ("readied", self.clock + 75000)
                self.begin(self.hobbies[BREAKS[self.activity]])
                self.dirty = True
                self.still("rest", 480)
            case "repose":
                if self.pending:
                    self.react()
                else:
                    self.cue("stretch", self.varied(["life_rest", "blink", "breath"], idle=True))
            case "stretch":
                self.still("rest", 130 if self.pending else self.rng.uniform(*self.profile["rest"]) * 330)
            case "setup" | "activity" | "review":
                if self.pending and not self.job.hobby.get("rare"):
                    show = self.pending[0] == "tap" and self.clock - self.reacted.get("tap", -math.inf) < 28000
                    if show or self.pending[0] in self.pack["soft"]:
                        self.react(holding=True)
                    else:
                        self.dirty = True
                        self.cue("tidy", self.job.hobby["away"]["clip"])
                else:
                    self.beat()
            case "rest" | "pause":
                self.rest()

    def advance(self, elapsed):
        while elapsed > 0:
            used = min(elapsed, self.hold)
            elapsed -= used
            self.clock += used
            self.hold -= used
            if self.phase in ("activity", "review"):
                self.job.left -= used
            if self.phase.startswith("sleep"):
                self.energy = min(1, self.energy + used / 100000)
            elif self.phase in ("rest", "repose", "stretch", "pause"):
                self.energy = min(1, self.energy + used / 4000000)
            else:
                self.energy = max(0, self.energy - used / 720000)
            if self.hold > 0:
                break
            if self.pending and self.clip == "habit" and self.frame:
                # The return stroke passes through the same grip. Join it
                # at an identical drawing, never by dropping the prop.
                for i in range(len(self.track)-1, self.index, -1):
                    if self.track[i][0] == self.frame:
                        self.index = i
                        break
            if self.pending and self.phase == "reaction" and self.reaction == "notice":
                self.react()
            elif self.phase in ("pause", "rest", "repose") and self.pending and self.frame == 0:
                self.react()
            elif self.index + 1 == len(self.track):
                self.boundary()
            else:
                self.index += 1
                if self.phase == "travel":
                    p = self.index / len(self.track)
                    distance = self.destination*91 - self.origin
                    if self.name in WALKERS:
                        self.x = self.origin + distance*p
                    else:
                        self.x = round(self.origin + distance*p*p*(3 - 2*p))
                self.hold = self.track[self.index][1] * self.tempo
                # A tap during a blink should finish the blink, not the
                # multi-second idle hold that follows the open eyes.
                if self.pending and self.phase in ("rest", "repose", "pause") and self.frame == 0:
                    self.hold = min(self.hold, 90)
                elif self.pending and self.phase in ("activity", "review", "attend") and self.index == len(self.track)-1:
                    self.hold = min(self.hold, 90)
