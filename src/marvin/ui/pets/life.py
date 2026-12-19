"""Marvin Pets. All durations are in model milliseconds, independent of Qt and UTC."""
from dataclasses import dataclass
import json
import math
from pathlib import Path
import random

ASSETS = Path(__file__).with_name("assets")
CONNECTIONS = {
    ("iva", "plans", "assembly"): 2.3, ("orbi", "chart", "radar"): 2.3,
    ("nimi", "calibration", "data"): 2.7, ("mira", "archive", "bookmark"): 2.1,
    ("rin", "tuning", "beat"): 2.3,
}
COOLDOWN = {"notice": 14000, "tap": 4500, "error": 7000, "briefing": 18000}
HOLDING = {"setup", "activity", "finish", "tidy", "attend"}


def load_pack(name):
    """Called on the appearance worker. Only the selected manifest is read."""
    profiles = json.loads((ASSETS / "profiles.json").read_bytes())
    habitat = profiles["habitat"][name]
    pack = json.loads((ASSETS / name / "resident.json").read_bytes())
    scene = json.loads((ASSETS / "scenes/scene.json").read_bytes())
    if (pack["id"] != name or pack["version"] != 1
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
        self.job = self.pending = None
        self.reacted = {}
        self.gesture_at = -math.inf
        self.reaction = self.last_clip = ""
        self.dirty = False
        state = saved or {}
        if (state.get("spot", 0) not in (-1, 0, 1)
                or not isinstance(state.get("history", []), list)
                or not isinstance(state.get("recentGestures", []), list)):
            raise ValueError("invalid state")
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
            self.job = Work(self.hobbies[job["id"]], bounded(job["leftMs"], 80000, 1),
                            int(bounded(job["beats"], 120)), int(bounded(job["inspectAt"], 128, 1)))
        if sleeping and gap >= self.nap_end:
            self.cue("wake", "rest_wake")
        elif sleeping:
            self.still("sleep", min(1100, self.nap_end - gap), pack["clips"]["rest_sleepLoop"][0][0])
        else:
            self.still("rest", 640 if self.job or gap >= 40000 else self.rng.uniform(2000, 5000))
        if gap >= 40000 and self.phase != "wake":
            self.offer("returned")

    def snapshot(self):
        job = self.job
        return dict(spot=self.spot, energy=self.energy, history=self.history.copy(),
                    recentGestures=self.gestures.copy(), lastRare=self.last_rare,
                    rareLeftMs=max(12000, self.rare_at - self.clock),
                    napGateLeftMs=max(0, self.nap_at - self.clock),
                    sleepLeftMs=max(1, self.nap_end - self.clock) if self.phase.startswith("sleep") else 0,
                    objects={key: dict(state=s, leftMs=max(0, t - self.clock))
                             for key, (s, t) in self.objects.items()},
                    job=job and dict(id=self.activity, leftMs=max(100, job.left),
                                     beats=job.beats, inspectAt=job.inspect))

    @property
    def activity(self):
        return self.job.hobby["id"] if self.job else ""

    @property
    def frame(self):
        return self.track[self.index][0]

    def cue(self, phase, clip, tempo=1):
        self.phase, self.clip, self.tempo = phase, clip, tempo
        self.track = self.pack["clips"][clip]
        self.index = 0
        self.hold = self.track[0][1] * tempo

    def still(self, phase, duration, frame=0):
        self.phase, self.clip, self.tempo = phase, "hold", 1
        self.track, self.index, self.hold = [(frame, duration)], 0, duration

    def presence(self):
        if self.clock - self.last_user > 40000:
            self.offer("returned")
        self.last_user = self.clock

    def expire(self):
        if self.pending and self.pending[2] < self.clock:
            self.pending = None

    def offer(self, kind, side="Right"):
        self.expire()
        priority = self.pack["priority"]
        if (kind not in priority
                or kind in self.pack["soft"] and self.clock - self.gesture_at < 5000
                or self.clock - self.reacted.get(kind, -math.inf) < COOLDOWN.get(kind, 11000)
                or self.pending and priority[self.pending[0]] >= priority[kind]
                or self.phase == "reaction" and priority[kind] <= priority[self.reaction]):
            return False
        self.pending = kind, side, self.clock + (16000 if kind in ("error", "briefing") else 9500)
        if self.phase == "rest":
            self.hold = min(self.hold, 130)
        elif self.phase == "sleep" and priority[kind] >= 2:
            self.hold = min(self.hold, 380)
        return True

    def varied(self, options):
        clips = [c for c in dict.fromkeys(options) if c in self.pack["clips"]]
        choices = ([c for c in clips if c not in self.gestures]
                   or [c for c in clips if c not in self.gestures[-1:]] or clips)
        clip = self.rng.choice(choices)
        self.gestures = self.gestures[-1:] + [clip]
        return clip

    def react(self, holding=False):
        kind, side, _ = self.pending
        self.pending = None
        first = kind not in self.reacted
        self.reacted[kind] = self.gesture_at = self.clock
        self.reaction = kind
        if holding:
            h = self.job.hobby
            options = []
            for entry in [h["review"], *h["accents"]]:
                track = self.pack["clips"][entry["clip"]]
                if track[0][0] == self.frame == track[-1][0]:
                    options.append(entry["clip"])
            if options:
                self.cue("attend", self.varied(options), 1.04)
            else:
                self.reaction = ""
                self.beat()
            return
        gl = self.traits["glance"]
        p = self.profile
        choices = {
            "request": [p["watch"], *gl], "background": gl, "result": [p["brief"], *gl],
            "success": [p["done"], *self.traits["warm"]],
            "error": [p["fail"]] if first else [p["fail"], *self.traits["worry"]],
            "briefing": [p["brief"], *gl], "returned": ["touch", "gazeRight", "gazeLeft"],
            "confirm": ["confirm"] if first else ["confirm", "think", "gazeRight", "gazeLeft"],
            "notice": ["gaze" + side, *gl], "tap": ["touch", *gl],
        }
        self.cue("reaction", self.varied(choices[kind]), {"rin": .88, "sei": 1.13}.get(self.name, 1))

    @property
    def quiet(self):
        return self.clock - self.last_user > self.profile["quiet"] * 1000

    def station_state(self):
        ready = {self.spots.get(key, 0) for key, (state, until) in self.objects.items()
                 if state == "waiting" or until > self.clock}
        return tuple(-1 if self.phase in HOLDING and s == self.spot else int(s in ready)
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
        if self.name == "sei" and key == "tea":
            state, until = self.objects.get("brew", ("", 0))
            factor *= 4 if state == "readied" and until > self.clock else .28
        if self.quiet and spot == 1:
            factor *= 1.5
        return h["weight"] * factor * CONNECTIONS.get((self.name, previous, key), 1)

    def choose(self):
        if self.clock > self.rare_at and self.energy > .66:
            rare = self.pack["rare"]
            if self.last_rare == rare["id"]:
                rare = self.pack["rareAlt"]
            self.rare_at = self.clock + self.rng.uniform(*((380000, 620000) if self.last_rare
                                                          else (195000, 275000)))
            self.last_rare = rare["id"]
            return rare
        options = []
        for h in self.pack["hobbies"]:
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
        self.direction = "Right" if destination > self.spot else "Left"
        self.origin = self.x
        self.cue("rise", "rise" + self.direction)

    def arrive(self):
        if self.job:
            self.cue("setup", self.job.hobby["setup"]["clip"])
        else:
            self.cue("sit", "sitDown")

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
                idle = ["breath", "blink"] if self.quiet else self.traits["idle"]
                self.cue("pause", self.varied(idle), .86 if self.profile["restless"] else 1.09)
                return
            h = self.choose()
            self.job = Work(h, self.rng.uniform(*h["seconds"]) * 1000 * self.profile["focus"], 0, 0)
            self.job.inspect = self.inspect_after()
        self.dirty = True
        self.walk(self.spots.get(self.activity, 0))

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
        if job.left <= 0 or self.phase == "activity" and job.beats >= job.inspect:
            job.inspect = job.beats + self.inspect_after()
            phase, entries, fallback = "review", h["accents"], h["review"]
        else:
            job.beats += 1
            phase, entries, fallback = "activity", h["beats"], h["beats"][0]
        self.last_clip = self.rng.choice([e["clip"] for e in entries if e["clip"] != self.last_clip]
                                         or [fallback["clip"]])
        self.cue(phase, self.last_clip, self.rng.uniform(*self.pack["motion"]))

    def complete(self):
        key = self.activity
        self.history = self.history[-5:] + [key]
        self.objects[key] = ("used", self.clock + 36000)
        if self.name == "sol" and key == "garden":
            self.objects[key] = ("waiting", self.clock + 72000)
        if self.name == "sei" and key == "brew":
            self.objects[key] = ("readied", self.clock + 75000)
        if self.name == "sei" and key == "tea":
            self.objects.pop("brew", None)
        self.job = None
        self.dirty = True
        if self.pending:
            self.react()
        else:
            self.still("rest", self.rng.uniform(*self.profile["rest"]) * 430 +
                       self.rng.uniform(*self.traits["settle"]))

    def boundary(self):
        self.expire()
        match self.phase:
            case "rise":
                distance = abs(self.destination * 91 - self.origin)
                count = max(8, round(distance / self.profile["stride"]) * 4)
                self.cue("travel", "walk" + self.direction, self.profile["pace"] / 76)
                self.track = [self.track[i % len(self.track)] for i in range(count)]
            case "travel":
                self.spot = self.destination
                self.x = 91 * self.spot
                self.cue("settle", "settle" + self.direction)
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
                self.cue("riseFromRest", "getUp")
            case "riseFromRest":
                self.nap_at = self.clock + 85000
                self.dirty = True
                if self.pending:
                    self.react()
                else:
                    self.still("rest", self.rng.uniform(2500, 4700))
            case "attend":
                self.reaction = ""
                self.beat()
            case "reaction":
                upset = self.reaction == "error"
                self.reaction = ""
                self.still("rest", self.rng.uniform(*((650, 1200) if upset else self.traits["interrupt"])))
            case "tidy":
                if self.pending:
                    self.react()
                else:
                    self.still("rest", 420)
            case "finish":
                self.complete()
            case "setup" | "activity" | "review":
                if self.pending and self.job.beats and not self.job.hobby.get("rare"):
                    if self.pending[0] in self.pack["soft"]:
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
            elif self.phase in ("rest", "pause"):
                self.energy = min(1, self.energy + used / 4000000)
            else:
                self.energy = max(0, self.energy - used / 720000)
            if self.hold > 0:
                break
            if self.index + 1 == len(self.track):
                self.boundary()
            else:
                self.index += 1
                if self.phase == "travel":
                    p = (self.index + 1) / len(self.track)
                    eased = p*p/.26 if p < .13 else .87-(1-p)**2/.26 if p > .87 else p-.065
                    self.x = math.floor(self.origin + (self.destination*91 - self.origin)*eased/.87 + .5)
                self.hold = self.track[self.index][1] * self.tempo
