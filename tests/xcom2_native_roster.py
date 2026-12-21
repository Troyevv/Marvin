"""Check an isolated diagnostic GR sortie against its actual strategic roster.

Reads only native audit records. Supply one attempt, from the last ROSTER before
DEPART through the first ROSTER after TRANSFER. Reject repeated launches rather
than combining different outcomes of a reloaded save. HP assumes stock militia.
The deployment-only check ends before settlement and additionally requires
an independent count from GR307QA's tactical history scan.
"""
import argparse
from pathlib import Path


def roster(row):
    members = {}
    for value in row[1:]:
        formation, serial, wounds, xp, known = map(int, value.split("/"))
        key = formation, serial
        if min(key) <= 0 or xp < 0 or wounds < 0 or known not in (0, 1):
            raise ValueError(f"Invalid strategic member {key}")
        if key in members:
            raise ValueError(f"Duplicate strategic member {key}")
        members[key] = (wounds, xp, known)
    return members


def check(path, conflict, require_wound=False, *, deployment_only=False):
    if deployment_only and require_wound:
        raise ValueError("A wound check needs a transfer")
    stage = "strategy"
    scans = 0
    baseline = result = None
    identities = {}
    objects = set()
    units = set()
    allies = {}
    with path.open("rb") as stream:
        for record in stream:
            if not record.endswith(b"\n"):
                continue
            if deployment_only:
                if b"Critical:" in record:
                    raise ValueError("Critical error during deployment")
                _, counted, totals = record.partition(b"ScriptLog: GR307QA TOTAL ")
                if counted:
                    if stage != "bound" or list(map(int, totals.split())) != [expected, 0]:
                        raise ValueError("Unexpected tactical headcount or turret")
                    scans += 1
                    continue
            _, marker, payload = record.partition(b"MarvinGlobalResistance: MARVIN_GR_")
            if not marker:
                continue
            fields = payload.decode("ascii", "replace").split()
            if len(fields) < 2:
                raise ValueError("Malformed GR record")
            kind, *args = fields
            if kind == "REJECTED":
                raise ValueError("Game rejected the transfer")
            if kind == "ROSTER":
                if stage == "strategy":
                    step = int(args[0])
                    baseline = roster(args)
                elif stage == "transferred":
                    if int(args[0]) != step:
                        raise ValueError("Missing same-step roster after transfer")
                    result = roster(args)
                    stage = "done"
                elif stage != "done":
                    raise ValueError("Unexpected strategic snapshot inside sortie")
                continue
            if kind == "LOADOUT_MISMATCH" and stage == "deploying":
                raise ValueError(f"Unexpected loadout during deployment: {args}")
            if kind == "DEPART" and args[0] != str(conflict):
                raise ValueError("Supply only one sortie")
            if args[0] != str(conflict):
                continue
            if kind == "DEPART":
                if stage != "strategy" or baseline is None or len(args) != 5:
                    raise ValueError("Missing roster or multiple attempts")
                expected_allies, enemies = map(int, args[2:4])
                expected = expected_allies + enemies
                if min(expected_allies, enemies) < 1 or args[4] not in ("0", "1"):
                    raise ValueError("Invalid departure")
                rifle = "MilitiaRifle_MG" if args[4] == "1" else "MilitiaRifle_CV"
                stage = "deploying"
            elif kind == "IDENTITY":
                _, formation, serial, wounds, xp, known, matches = map(int, args)
                key = formation, serial
                if stage != "deploying" or key in identities:
                    raise ValueError(f"Unexpected identity {key}")
                if known != matches or known not in (0, 1):
                    raise ValueError(f"Name or appearance mismatch {key}")
                if known or wounds or key in baseline:
                    if baseline.get(key) != (wounds, xp, known):
                        raise ValueError(f"Member differs from strategy {key}")
                identities[key] = (wounds, xp, known)
            elif kind == "UNIT":
                _, formation, serial, obj, team, weapon, hp, _ = args
                key = int(formation), int(serial)
                obj = int(obj)
                if stage != "deploying" or min(*key, obj) <= 0 or obj in objects or key in units:
                    raise ValueError(f"Invalid tactical binding {key}")
                units.add(key)
                objects.add(obj)
                if team == "64" and weapon == rifle:
                    allies[key] = int(hp)
                elif team != "16" or weapon != "AdvTrooperM1_WPN":
                    raise ValueError(f"Unexpected team or weapon {team} {weapon}")
            elif kind == "BOUND":
                if (stage != "deploying" or args[1:] != [str(expected), str(expected), "1"]
                        or len(units) != expected or len(allies) != expected_allies
                        or allies.keys() != identities.keys()):
                    raise ValueError("Incomplete or rejected deployment")
                for key, hp in allies.items():
                    if hp != max(1, 3 - identities[key][0]):
                        raise ValueError(f"Unexpected HP for {key}")
                stage = "bound"
            elif kind == "SETTLE":
                if (stage != "bound" or len(args) != 5 or int(args[1]) <= 0
                        or args[1] != args[2] or args[3:] != ["1", str(expected)]):
                    raise ValueError("Mission or bound count mismatch")
                stage = "settled"
            elif kind == "RETURN":
                if stage != "settled" or len(args) != 6:
                    raise ValueError("Duplicate or unexpected return")
                survivors, remaining, active = map(int, args[3:])
                if not (0 <= survivors <= expected_allies and 0 <= remaining <= enemies):
                    raise ValueError("Invalid survivor counts")
                if active != (conflict if survivors and remaining else 0):
                    raise ValueError("Unexpected active conflict after return")
                stage = "returned"
            elif kind == "TRANSFER":
                if stage != "returned" or args[1:] != [str(survivors), str(remaining)]:
                    raise ValueError("Unexpected transfer")
                stage = "transferred"

    if deployment_only:
        if stage != "bound" or not scans:
            raise ValueError("Expected one deployment and an independent count before settlement")
        return dict(bound=len(units), identified=sum(v[2] for v in identities.values()),
                    scans=scans, turrets=0)
    if stage != "done":
        raise ValueError(f"Incomplete evidence at {stage}")
    returning = allies.keys() & result.keys()
    if len(returning) != survivors:
        raise ValueError("Surviving members do not match reported strength")
    for key in returning:
        wounds, xp, known = result[key]
        if known != 1 or xp <= identities[key][1] or not 0 <= wounds < 3:
            raise ValueError(f"Invalid post-battle state for {key}")
    wounded = sum(result[key][0] > 0 for key in returning)
    if require_wound and not wounded:
        raise ValueError("No wounded survivor in this attempt")
    return dict(bound=len(units), identified=sum(v[2] for v in identities.values()),
                survivors=survivors, wounded=wounded)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log", type=Path)
    parser.add_argument("--conflict", type=int, required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--require-wound", action="store_true")
    mode.add_argument("--deployment-only", action="store_true")
    options = parser.parse_args()
    try:
        print(check(options.log, options.conflict, options.require_wound,
                    deployment_only=options.deployment_only))
    except ValueError as exc:
        parser.exit(1, f"GR roster: {exc}\n")
