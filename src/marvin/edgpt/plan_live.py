"""Plan episodes on the existing cockpit cursor. Cache data, never deliveries."""
from datetime import UTC, datetime
from typing import NamedTuple

from .couriers import CourierReview, instant, review_target
from .live_cards import fact, label, mission_card, remaining
from .planning import alert_key, focused, latest


class Focus(NamedTuple):
    group: str = ""
    redirect: str | None = None
    wake: float | None = None
    key: str = ""
    entry: tuple | None = None


def focus(db, control, flight, now):
    plan = latest(db, flight["scope"])
    if plan["status"] != "active":
        return Focus()
    review = CourierReview(db, control, flight, plan, now)
    row = focused(plan, review.rules)
    if not row:
        return Focus()
    # All redirect deltas of this step in a batch describe one current
    # assignment. Keep unrelated missions on their ordinary HUD path.
    redirect = row["key"] if row["key"] in review.redirects else None
    group = row["group"]
    if row["alert"] != "redirect":
        row = review.earliest_here() or row
    end = instant(row["deadline"])
    wake = min((t for t in (end - 900, end) if t > now.timestamp()), default=None) if end else None
    action = row["alert"]
    if not action or flight["vehicle"] != "Ship":
        return Focus(group, redirect, wake)
    data = review.mission(row["key"])
    if action == "redirect":
        seq = review.redirects.get(row["key"])
        episode = review_target(data)
        if review.here(episode):
            return Focus(group, redirect, wake)
        episode = (episode["system"], episode["station"])
        title = "Место сдачи изменилось"
        state = "Проверьте новый порт перед вылетом" if review.here(row["target"]) else "Проверьте остановку"
        data = dict(data, previous_stop=row["target"])
    else:
        # Old active rows can survive a relog until this pilot's Missions snapshot.
        source = db.execute("""SELECT e.seq FROM entities e JOIN observations o ON o.seq=e.seq
            JOIN sessions s ON s.edition=e.edition AND s.scope=e.scope AND s.id=e.owner
            JOIN entities m ON m.edition=e.edition AND m.scope=e.scope AND m.section='missions'
              AND m.owner='' AND m.object=? AND json_extract(m.field_sources,'$.status')>=s.first_seq
            WHERE e.edition=? AND e.scope=? AND e.section='navigation' AND e.owner=?
            AND e.object='location' AND o.event='Docked'""", (row["key"], *review.base, flight["session"])).fetchone()
        if not source:
            return Focus(group, redirect, wake)
        seq = source[0]
        episode = [flight["system_address"], flight["docked_market"]]
        title = "Срочная сдача в порту"
        state = "Проверьте сдачу перед вылетом"
    if not db.execute("SELECT 1 FROM live_observations WHERE seq=? AND published=1", (seq,)).fetchone():
        return Focus(group, redirect, wake)
    key = alert_key(flight["scope"], plan, row, episode)
    entry = action, seq, row["key"], data, title, state, end, instant(plan["changed"])
    return Focus(group, redirect, wake, key, entry)


def update(game, db, control, result, cmd, now):
    flight = result["flight"]
    if not flight["active"] or control["building"] is not None:
        return
    version = db.execute("SELECT max(revision) FROM activity_plans WHERE scope=?", (flight["scope"],)).fetchone()[0]
    if not version:
        return
    # The partial index excludes Status ticks, inventory, combat and science.
    cursor = db.execute("""SELECT max(seq) FROM game_history INDEXED BY plan_changes
        WHERE edition=? AND scope=? AND section IN ('missions','visits','stations')""",
        (control["active"], flight["scope"])).fetchone()[0]
    route = flight.get("route") or {}
    identity = (result["context"], version, cursor, flight["vehicle"],
                route.get("revision"), route.get("status"), route.get("jump_index"),
                flight["system_address"], flight["docked_market"])
    cached = getattr(game, "_plan_focus", None)
    if not cached or cached[0] != identity or not cached[1] <= now.timestamp() < cached[2]:
        current = focus(db, control, flight, now)
        cached = identity, now.timestamp(), current.wake or float("inf"), current
        game._plan_focus = cached
    current = cached[3]
    flight["plan_group"] = current.group
    flight["plan_cursor"] = cursor
    flight["plan_revision"] = version
    if current.key:
        publish(game, db, result, cmd, now, current.key, current.entry)
    return current.redirect


def publish(game, db, result, cmd, now, key, entry):
    flight = result["flight"]
    flight["plan_key"] = key
    if result["reset"] or cmd.after < 0:
        return
    action, seq, subject, data, title, state, end, changed = entry
    crossing = action == "deadline" and (0 < result["checked_ms"] - cmd.checked_ms <= 30000
                and cmd.checked_ms < (end - 900) * 1000 <= result["checked_ms"] and changed < end - 900)
    if not crossing and seq <= cmd.after:
        return
    source = game.provenance(db, seq)
    stamp = end - 900 if crossing else instant(source["source_time"])
    if not stamp or stamp < int(changed) or not -2 <= now.timestamp() - stamp < 30:
        return
    card = mission_card(data)
    card.title = title
    card.priority = 2
    target = review_target(data)
    if action == "redirect":
        system, station = label(data.get("OldDestinationSystem")), label(data.get("OldDestinationStation"))
        previous = "Было"
        if not (system and station):
            old = data["previous_stop"]
            system, station, previous = old["system"], old["station"], "В плане"
        card.instrument.caption = "НОВЫЙ ПОРТ"
        card.instrument.value = target["system"]
        card.instrument.unit = target["station"]
        card.instrument.readings = [fact(previous, system), fact("Порт", station)]
    else:
        card.instrument.caption = "ДО СРОКА · МИН:СЕК"
        card.instrument.value = remaining(end, now.timestamp())
        card.instrument.readings = [fact("Срок · UTC", datetime.fromtimestamp(end, UTC).strftime("%H:%M:%S")),
                                    fact("Задание", "№ " + subject)]
    card.instrument.state = state
    card.instrument.tone = "caution"
    notice = card.wire(dict(id=key, object=subject, scope=flight["scope"], session=flight["session"],
                            revision=seq, provenance=source, journal=None, live_eligible=True))
    notice.update(plan_key=key, effective_at=datetime.fromtimestamp(stamp, UTC).isoformat())
    if action == "deadline":
        notice["plan_expiry"] = end
    result["cards"].insert(0, notice)
    del result["cards"][12:]
