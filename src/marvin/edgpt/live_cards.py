"""Local cockpit presentation contract. Inputs are committed R2.2 projection facts."""

from marvin.core.language import formatted_number, messages, tr

import hashlib
import json
from dataclasses import asdict, dataclass, field
from typing import Literal

from .domains import organic_receipt
from .player_labels import SHIPS, material, mission_goal, mission_name, utc_time
from .player_labels import localised, name as display_name

Category = Literal[
    "missions",
    "navigation",
    "warnings",
    "combat",
    "inventory",
    "exploration",
    "station",
    "commander",
]
CATEGORIES = (
    "missions",
    "navigation",
    "warnings",
    "combat",
    "inventory",
    "exploration",
    "station",
    "commander",
)


@messages
def LABELS():
    return dict(
        zip(
            CATEGORIES,
            (
                tr("edgpt.live_cards", "Missions"),
                tr("edgpt.live_cards", "Navigation"),
                tr("edgpt.live_cards", "Warnings"),
                tr("edgpt.live_cards", "Combat"),
                tr("edgpt.live_cards", "Materials"),
                tr("edgpt.live_cards", "Exploration"),
                tr("edgpt.live_cards", "Stations"),
                tr("edgpt.live_cards", "Commander"),
            ),
            strict=True,
        )
    )


def label(value, limit=96):
    return " ".join(str(value).split())[:limit] if value is not None else ""


def number(value, suffix=""):
    if type(value) not in (int, float):
        return "—"
    return formatted_number(f"{value:,.2f}".rstrip("0").rstrip(".")) + suffix


def fact(name, value):
    return {"label": name, "value": label(value)}


@dataclass
class Instrument:
    kind: str
    glyph: str
    caption: str = ""
    value: str = ""
    unit: str = ""
    state: str = ""
    tone: str = "normal"
    readings: list = field(default_factory=list)
    nodes: list = field(default_factory=list)
    ratio: float | None = None
    threshold: float | None = None
    destination: str = ""
    quantity: int | float | None = None


@dataclass
class Card:
    category: Category
    title: str
    detail: str = ""
    facts: list = field(default_factory=list)
    current: int | None = None
    total: int | None = None
    priority: int = 1

    instrument: Instrument | None = None

    def view(self):
        return {**asdict(self), "category_name": LABELS[self.category]}

    def wire(self, change):
        semantic_key = change["id"] + "/" + self.category
        # An observation ID deduplicates transport. A subject distinguishes
        # different materials / missions even when both lack a display name.
        subject = [self.category, change.get("object")]
        if self.category == "combat":
            d = change["details"]
            subject.extend((change["action"], d.get("VictimFaction"), d.get("Target"),
                            d.get("AwardingFaction"), d.get("candidate_missions")))
        return {
            **self.view(),
            "subject": hashlib.sha256(json.dumps(subject, sort_keys=True).encode()).hexdigest()[:24],
            "version": 1,
            "id": semantic_key,
            "semantic_key": semantic_key,
            # Keep the legacy priority contract. P0 is reserved for a proven
            # immediate risk; the existing configurable fuel/hull threshold is P1.
            "level": 1 if self.priority >= 3 else 2 if self.priority == 2 else 3,
            "scope": change["scope"],
            "session": change["session"],
            "revision": change["revision"],
            "source": change["provenance"],
            "journal": change["journal"],
            "observed_at": change["provenance"]["observed_at"],
            "category_name": LABELS[self.category],
            "live": change["live_eligible"],
        }


@messages
def STATUS():
    return {
        "active": tr("edgpt.live_cards", "In progress"),
        "complete": tr("edgpt.live_cards", "Ready to turn in"),
        "completed": tr("edgpt.live_cards", "Mission turned in"),
        "failed": tr("edgpt.live_cards", "Mission failed"),
        "abandoned": tr("edgpt.live_cards", "Mission abandoned"),
        "no_longer_active": tr("edgpt.live_cards", "No longer active"),
    }


@messages
def ROUTE():
    return {
        "plotted": tr("edgpt.live_cards", "Route plotted"),
        "unverified_origin": tr("edgpt.live_cards", "Route start unconfirmed"),
        "cleared": tr("edgpt.live_cards", "Route cancelled"),
        "arrived": tr("edgpt.live_cards", "Destination reached"),
        "clear_pending": tr("edgpt.live_cards", "Route cleared · flight outcome pending"),
        "jump_interrupted": tr("edgpt.live_cards", "Jump aborted"),
        "en_route": tr("edgpt.live_cards", "On route"),
        "off_route": tr("edgpt.live_cards", "Off route"),
        "relocated": tr("edgpt.live_cards", "Route interrupted by relocation"),
        "stale_plan": tr("edgpt.live_cards", "Route plan stale"),
        "ship_changed": tr("edgpt.live_cards", "Route interrupted by ship change"),
    }


def mission_card(data, action="", previous=None):
    progress = data.get("objective_progress") or {}
    title = mission_name(data) or (
        tr("edgpt.live_cards", "Combat mission") if data.get("KillCount") is not None else tr("edgpt.live_cards", "Commander mission")
    )
    current, total = progress.get("confirmed"), progress.get("required")
    status = STATUS.get(data.get("status"), tr("edgpt.live_cards", "Mission update"))
    if action == "MissionAccepted":
        status = tr("edgpt.live_cards", "Mission accepted")
    elif action == "MissionRedirected":
        status = tr("edgpt.live_cards", "New destination")
    elif action == "CargoDepot" and current is not None:
        status = tr("edgpt.live_cards", "Delivery target met") if current == total else tr("edgpt.live_cards", "Delivery")
    goal = mission_goal(data)
    facts = [fact(tr("edgpt.live_cards", "Target"), goal)] if goal else []
    if total is not None:
        confirmed = number(current)
        if previous is not None and previous.get("confirmed") is not None:
            confirmed = number(previous["confirmed"]) + " → " + confirmed
        facts += [
            fact(tr("edgpt.live_cards", "Credited / target"), confirmed + " / " + number(total)),
            fact(tr("edgpt.live_cards", "Remaining"), number(progress.get("remaining"))),
        ]
    if progress.get("reason") == "journal_has_no_per_kill_mission_credit" and data.get("status") == "active":
        status += tr("edgpt.live_cards", " · Journal does not confirm kill credit")
    for name, value in (
        (
            tr("edgpt.live_cards", "Destination"),
            data.get("NewDestinationSystem") or data.get("DestinationSystem"),
        ),
        (
            tr("edgpt.live_cards", "Destination station"),
            data.get("NewDestinationStation")
            or data.get("DestinationStation")
            or data.get("DestinationSettlement"),
        ),
        (
            tr("edgpt.live_cards", "Reward"),
            number(data["Reward"], " CR") if type(data.get("Reward")) is int and data["Reward"] >= 0 else None,
        ),
        (tr("edgpt.live_cards", "Turn in"), data.get("observed_handover")),
        (tr("edgpt.live_cards", "Deadline"), utc_time(data.get("Expiry")) or None),
    ):
        if name in {tr("edgpt.live_cards", "Destination"), tr("edgpt.live_cards", "Destination station"), tr("edgpt.live_cards", "Turn in")}:
            value = display_name(value)
        if value:
            facts.append(fact(name, value))
    mode = data.get("status")
    finished = mode in {"completed", "failed", "abandoned", "no_longer_active"}
    unknown = not finished and total is not None and current is None
    tone = ("danger" if mode in {"failed", "abandoned"} else
            "success" if mode in {"complete", "completed"} or (current is not None and current == total)
            else "caution" if unknown else "normal")
    fields = {f["label"]: f for f in facts}
    order = (tr("edgpt.live_cards", "Turn in"), tr("edgpt.live_cards", "Reward")) if finished else (tr("edgpt.live_cards", "Target"), tr("edgpt.live_cards", "Destination station"), tr("edgpt.live_cards", "Destination"), tr("edgpt.live_cards", "Reward"))
    caption, value, unit = tr("edgpt.live_cards", "MISSION"), "", ""
    state = status.split(" · ")[0]
    if finished:
        value = {"completed": tr("edgpt.live_cards", "Turned in"), "failed": tr("edgpt.live_cards", "Failed"), "abandoned": tr("edgpt.live_cards", "Abandoned")}.get(mode, "")
        if mode != "completed":
            order = (tr("edgpt.live_cards", "Target"),)
    elif total is not None:
        caption, value, unit = tr("edgpt.live_cards", "CREDITED"), "?" if unknown else number(current), "/ " + number(total)
        if unknown:
            state += tr("edgpt.live_cards", " · progress unknown")
        elif progress.get("unit") == "items":
            caption, value, unit = tr("edgpt.live_cards", "DELIVERY"), number(current) + " / " + number(total), tr("edgpt.live_cards", "units")
            order = (tr("edgpt.live_cards", "Modify"), tr("edgpt.live_cards", "Destination station"), tr("edgpt.live_cards", "Reward"), tr("edgpt.live_cards", "Destination"))
            if action == "CargoDepot":
                prior = (previous or {}).get("confirmed")
                if current > 0 and (prior is None or current > prior):
                    fields[tr("edgpt.live_cards", "Modify")] = fact(tr("edgpt.live_cards", "Modify"), tr("edgpt.live_cards", "Cargo credited"))
                if progress.get("remaining"):
                    state = tr("edgpt.live_cards", "Left to deliver ") + number(progress["remaining"], tr("edgpt.live_cards", " units"))
    elif action in {"MissionAccepted", "MissionRedirected"}:
        value = tr("edgpt.live_cards", "Accepted") if action == "MissionAccepted" else tr("edgpt.live_cards", "New target")
    readings = [fields[k] for k in order if k in fields][:2]
    hud = Instrument("objective", "crosshair" if progress.get("unit") == "kills" else "flag",
                     caption, value, unit, state, tone, readings)
    return Card("missions", title, status, facts, current, total, 2, hud)


def route_nodes(stops, current):
    # Project actual nearby stops onto the two axes with the largest coordinate span.
    if not isinstance(stops, list) or not stops:
        return []
    start = max(0, min((current or 0) - 1, len(stops) - 5))
    sample = stops[start : start + 5]
    from .tracking import coordinate

    points = [coordinate(stop) for stop in sample]
    axes = []
    if all(p is not None for p in points):
        spans = [
            max(p[i] for p in points) - min(p[i] for p in points) for i in range(3)
        ]
        axes = sorted(range(3), key=lambda i: -spans[i])[:2]
    nodes = []
    for i, stop in enumerate(sample):
        x, y = (i / max(1, len(sample) - 1), 0.5)
        if axes:
            a, b = axes
            x = (
                (points[i][a] - min(p[a] for p in points)) / spans[a]
                if spans[a]
                else 0.5
            )
            y = (
                (points[i][b] - min(p[b] for p in points)) / spans[b]
                if spans[b]
                else 0.5
            )
        nodes.append(
            {
                "x": x,
                "y": y,
                "index": start + i,
                "final": start + i == len(stops) - 1,
                "name": label(stop.get("StarSystem"), 40),
            }
        )
    return nodes


def route_card(data, jump=False):
    status = data.get("status")
    system = display_name(data.get("StarSystem"))
    dest = display_name((data.get("destination") or {}).get("StarSystem"))
    title = (
        system
        if jump and system
        else ROUTE.get(status, tr("edgpt.live_cards", "Hyperspace jump") if jump else tr("edgpt.live_cards", "Route"))
    )
    detail = ROUTE.get(status, tr("edgpt.live_cards", "Hyperspace jump")) if jump else dest
    facts = []
    if jump:
        facts.append(fact(tr("edgpt.live_cards", "Jump"), number(data.get("JumpDist"), tr("edgpt.live_cards", " ly"))))
    current, total = data.get("jump_index"), data.get("total_jumps")
    if jump or total is not None:
        facts.extend(
            [
                fact(tr("edgpt.live_cards", "Jump / total"), number(current) + " / " + number(total)),
                fact(tr("edgpt.live_cards", "Jumps remaining"), number(data.get("remaining_jumps"))),
            ]
        )
    if jump or data.get("destination"):
        facts.extend(
            [
                fact(tr("edgpt.live_cards", "Travelled"), number(data.get("flown_ly"), tr("edgpt.live_cards", " ly"))),
                fact(
                    tr("edgpt.live_cards", "Remaining on route"),
                    number(data.get("remaining_route_ly"), tr("edgpt.live_cards", " ly")),
                ),
                fact(
                    tr("edgpt.live_cards", "Direct to target"),
                    number(data.get("direct_to_destination_ly"), tr("edgpt.live_cards", " ly")),
                ),
            ]
        )
    if status == "arrived":
        title = ROUTE[status]
        detail = system or dest
    elif dest and jump:
        detail += " · " + dest
    if data.get("route_length_ly") is not None:
        facts.append(fact(tr("edgpt.live_cards", "Planned distance"), number(data["route_length_ly"], tr("edgpt.live_cards", " ly"))))
    if data.get("FuelLevel") is not None:
        facts.append(fact(tr("edgpt.live_cards", "Fuel"), number(data["FuelLevel"], tr("edgpt.live_cards", " t"))))
    metric = (
        number(current)
        if total is not None
        else number(data.get("JumpDist"))
        if jump
        else ""
    )
    unit = "/ " + number(total) if total is not None else tr("edgpt.live_cards", "ly") if jump else ""
    tone = (
        "success"
        if status == "arrived"
        else "caution"
        if status
        in {
            "off_route",
            "unverified_origin",
            "stale_plan",
            "cleared",
            "relocated",
            "ship_changed",
        }
        else "normal"
    )
    telemetry = []
    for key, name, suffix in (
        ("remaining_route_ly", tr("edgpt.live_cards", "Remaining"), tr("edgpt.live_cards", " ly")),
        ("flown_ly", tr("edgpt.live_cards", "Travelled"), tr("edgpt.live_cards", " ly")),
        ("FuelLevel", tr("edgpt.live_cards", "Fuel"), tr("edgpt.live_cards", " t")),
        ("direct_to_destination_ly", tr("edgpt.live_cards", "Direct"), tr("edgpt.live_cards", " ly")),
        ("route_length_ly", tr("edgpt.live_cards", "Planned distance"), tr("edgpt.live_cards", " ly")),
        ("JumpDist", tr("edgpt.live_cards", "Jump"), tr("edgpt.live_cards", " ly")),
    ):
        if data.get(key) is not None:
            telemetry.append(fact(name, number(data[key], suffix)))
    hud = Instrument(
        "route",
        "flag" if status == "arrived" else "rocket-launch",
        tr("edgpt.live_cards", "JUMP") if total is not None else tr("edgpt.live_cards", "RANGE") if jump else "",
        metric,
        unit,
        ROUTE.get(status, tr("edgpt.live_cards", "Hyperspace jump")),
        tone,
        telemetry,
        route_nodes(data.get("stops"), current),
    )
    if data.get("remaining_jumps") is not None and status != "arrived":
        hud.state += tr("edgpt.live_cards", " · remaining ") + number(data["remaining_jumps"])
    hud.destination = dest
    return Card("navigation", title, detail, facts, current, total, 2, hud)


def activity_card(change):
    d, a, section = change["details"], change["action"], change["section"]
    if section == "combat" and a in {"Bounty", "FactionKillBond", "CapShipBond"}:
        amount = d.get("TotalReward", d.get("Reward"))
        if type(amount) is not int or not 0 <= amount <= 2**53 - 1:
            amount = None
        candidates = d.get("candidate_missions", [])
        facts = [fact(tr("edgpt.live_cards", "Reward"), number(amount, " CR"))]
        target = str(d.get("Target") or "").casefold()
        model = SHIPS.get(target, (None,))[0] or {"cobra": "Cobra"}.get(target)
        if model:
            facts.append(fact(tr("edgpt.live_cards", "Target type"), model))
        if display_name(d.get("VictimFaction")):
            facts.append(fact(tr("edgpt.live_cards", "Target faction"), display_name(d["VictimFaction"])))
        readings = facts[1:3]
        links = [fact(title, goal) for title, goal in d.get("named_candidates", ())]
        facts.extend(links)
        status = (
            tr("edgpt.live_cards", "Mission credit unconfirmed")
            if candidates
            else tr("edgpt.live_cards", "Reward recorded")
        )
        hud = Instrument(
            "bounty",
            "crosshair",
            tr("edgpt.live_cards.variant", "CREDITED") if amount is not None else tr("edgpt.live_cards", "REWARD"),
            number(amount) if amount is not None else tr("edgpt.live_cards", "Recorded"),
            tr("edgpt.live_cards", "CR · voucher") if amount is not None else tr("edgpt.live_cards", "Amount unknown"),
            status,
            "caution" if candidates else "normal",
            readings,
        )
        if len(links) > 2:
            hud.state += tr("edgpt.live_cards", " · more in timeline: {0}").format(len(links) - 2)
        hud.quantity = amount if type(amount) in (float, int) else None
        return Card("combat", tr("edgpt.live_cards", "Combat reward"), status, facts, instrument=hud)
    if (
        section == "inventory"
        and d.get("container", "").startswith("materials")
        and "delta" in d
    ):
        delta = d["delta"]
        if type(delta) is not int or not delta:
            return None
        count = d.get("count")
        stock = fact(tr("edgpt.live_cards", "In stock"), number(count, tr("edgpt.live_cards", " units")) if type(count) is int and count >= 0 else tr("edgpt.live_cards", "Unknown"))
        hud = Instrument(
            "stock",
            "cube",
            tr("edgpt.live_cards", "RECEIVED") if delta > 0 else tr("edgpt.live_cards", "USED"),
            ("+" if delta > 0 else "") + number(delta),
            tr("edgpt.live_cards", "units"),
            tr("edgpt.live_cards", "Materials collected") if delta > 0 else tr("edgpt.live_cards", "Materials consumed"),
            "success" if delta > 0 else "normal",
            [stock],
        )
        hud.quantity = delta
        return Card(
            "inventory",
            material(d.get("item")) or tr("edgpt.live_cards", "Material"),
            tr("edgpt.live_cards", "Materials"),
            [fact(tr("edgpt.live_cards", "Modify"), number(delta)), stock],
            instrument=hud,
        )
    if section == "exploration" and a in {
        "ScanOrganic",
        "SellOrganicData",
        "CodexEntry",
    }:
        if a == "ScanOrganic":
            state = {
                "Log": tr("edgpt.live_cards", "First sample"),
                "Sample": tr("edgpt.live_cards", "Sample taken"),
                "Analyse": tr("edgpt.live_cards", "Analysis complete"),
            }.get(d.get("ScanType"), tr("edgpt.live_cards", "Organic scan"))
            hud = Instrument(
                "scan",
                "pulse",
                state=state,
                tone="success" if d.get("ScanType") == "Analyse" else "normal",
            )
            return Card(
                "exploration",
                localised(d.get("Species_Localised")) or tr("edgpt.live_cards", "Organic sample"),
                state,
                instrument=hud,
            )
        if a == "SellOrganicData":
            receipt = organic_receipt(d)
            if receipt is None:
                hud = Instrument("discovery", "planet", tr("edgpt.live_cards", "SALE"), tr("edgpt.live_cards", "Recorded"),
                                 state=tr("edgpt.live_cards", "Unknown amount · incomplete data"), tone="caution")
            else:
                base, bonus = receipt
                hud = Instrument(
                    "discovery", "planet", tr("edgpt.live_cards", "RECEIVED"), number(base + bonus), "CR",
                    tr("edgpt.live_cards", "Sale confirmed · sets ") + str(len(d["BioData"])), "success",
                    [fact(tr("edgpt.live_cards", "Base payout"), number(base, " CR")), fact(tr("edgpt.live_cards", "Actual bonus"), number(bonus, " CR"))],
                )
            return Card("exploration", tr("edgpt.live_cards", "Biological data sold"), hud.state, hud.readings, priority=2, instrument=hud)
        return Card(
            "exploration",
            tr("edgpt.live_cards", "Codex entry"),
            localised(d.get("Name_Localised")),
            instrument=Instrument(
                "discovery",
                "planet",
                state=localised(d.get("Name_Localised")) or tr("edgpt.live_cards", "Observation recorded"),
                tone="success",
            ),
        )
    if section == "visits" and a in {"Docked", "Undocked", "CarrierJump"}:
        state = {
            "Docked": tr("edgpt.live_cards", "Docked"),
            "Undocked": tr("edgpt.live_cards", "Undocked"),
            "CarrierJump": tr("edgpt.live_cards", "Fleet Carrier transfer"),
        }[a]
        title = (
            display_name(d.get("StationName"))
            or display_name(d.get("StarSystem"))
            or state
        )
        return Card(
            "station" if a != "CarrierJump" else "navigation",
            title,
            state,
            instrument=Instrument(
                "dock",
                "rocket" if a == "CarrierJump" else "crosshair",
                state=state,
                tone="success" if a == "Docked" else "normal",
                destination=label(d.get("StarSystem")) if d.get("StationName") else "",
            ),
        )
    if a == "Promotion" and section == "state":
        return Card(
            "commander",
            tr("edgpt.live_cards", "Promotion"),
            instrument=Instrument("rank", "flag", state=tr("edgpt.live_cards", "New rank"), tone="success"),
        )
    return None
