"""EDGPT domain reducers. Values in the archive always retain their original JSON."""

import json

from .domains import combat_exploration, economy_navigation, special_mechanics
from .equipment import engineering, inventory, ships


from .values import dump, identifier, records, select


class GameEvent:
    def __init__(self, db, edition, row):
        self.db, self.edition, self.row = db, edition, row
        self.seq = self.marker = row["seq"]
        self.action = row["event"] or "DamagedRecord"
        self.world, self.fid = row["environment"], row["commander"]
        self.pilot = (edition, self.world, self.fid)
        # R2.1 stores local generation numbers. Derive the public session identity
        # from the source prefix so a different archive import order preserves it.
        _, offset = row["session"].split(":")
        anchor = db.execute(
            "SELECT prefix_hash FROM observations WHERE generation=? AND end_offset>? "
            "ORDER BY end_offset LIMIT 1",
            (row["generation"], int(offset)),
        ).fetchone()
        self.session = anchor[0].hex()
        self.epoch = self.ship = self.vehicle = self.market = self.system = None

    def open_session(self):
        old = self.db.execute(
            "SELECT * FROM pilots WHERE edition=? AND world=? AND fid=?", self.pilot
        ).fetchone()
        self.epoch = old["epoch"] if old else None
        if self.action == "NewCommander":
            self.epoch = self.row["prefix_hash"].hex()
        # Keep an unconfirmed save separate across login boundaries.
        self.scope = dump(
            [self.world, self.fid, self.epoch or ("unconfirmed/" + self.session)]
        )
        self.base = (self.edition, self.scope)
        if old and old["session"] == self.session and self.action != "NewCommander":
            self.ship, self.vehicle, self.market, self.system = (
                old[k] for k in ("ship", "vehicle", "market", "system")
            )
        self.db.execute(
            """INSERT INTO sessions VALUES(?,?,?,?,?,?,?,1)
               ON CONFLICT(edition,scope,id) DO UPDATE SET last_seq=excluded.last_seq,
               event_count=event_count+1""",
            (*self.base, self.session, self.marker, self.marker, 0, self.ship),
        )
        self.save_pilot()

    def save_pilot(self, closed=False):
        self.db.execute(
            "INSERT OR REPLACE INTO pilots VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                *self.pilot,
                self.epoch,
                self.session,
                self.ship,
                self.vehicle,
                self.market,
                self.system,
                int(closed),
                self.marker,
            ),
        )
        self.db.execute(
            "UPDATE sessions SET ship=? WHERE edition=? AND scope=? AND id=?",
            (self.ship, *self.base, self.session),
        )

    def end_session(self, confirmed=True):
        self.db.execute(
            "UPDATE sessions SET closed=? WHERE edition=? AND scope=? AND id=?",
            (1 if confirmed else 2, *self.base, self.session),
        )
        if self.action == "ClearSavedGame":
            self.epoch = None
        self.save_pilot(True)

    def get(self, section, owner="", key=""):
        row = self.db.execute(
            "SELECT data FROM entities WHERE edition=? AND scope=? AND section=? AND owner=? AND object=?",
            (*self.base, section, owner, key),
        ).fetchone()
        return json.loads(row[0]) if row else {}

    def put(self, section, data, owner="", key="", quality="known"):
        if owner is None or key is None:
            return
        self.db.execute(
            "INSERT OR REPLACE INTO entities VALUES(?,?,?,?,?,?,?,?)",
            (*self.base, section, owner, key, dump(data), self.seq, quality),
        )

    def remove(self, section, owner="", key=None):
        clause = " AND object=?" if key is not None else ""
        args = (*self.base, section, owner)
        self.db.execute(
            "DELETE FROM entities WHERE edition=? AND scope=? AND section=? AND owner=?"
            + clause,
            (*args, key) if key is not None else args,
        )

    def record(self, section, details, key="", significant=False):
        self.db.execute(
            "INSERT OR REPLACE INTO game_history VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                *self.base,
                self.session,
                self.marker,
                self.row["ordering"],
                section,
                key or "",
                self.action,
                dump(details),
                int(significant),
            ),
        )


def missions(e, d):
    a = e.action
    if a == "Missions":
        for group, status in (
            ("Active", "active"),
            ("Failed", "failed"),
            ("Complete", "complete"),
        ):
            if not isinstance(d.get(group), list):
                continue
            if group == "Active":
                active = {
                    identifier(entry.get("MissionID")) for entry in records(d, group)
                }
                for row in e.db.execute(
                    """SELECT object,data FROM entities WHERE edition=? AND scope=? AND section='missions'
                       AND owner='' AND json_extract(data,'$.status')='active'""",
                    e.base,
                ).fetchall():
                    if row[0] not in active:
                        e.put(
                            "missions",
                            json.loads(row[1]) | {"status": "no_longer_active"},
                            key=row[0],
                        )
            for entry in records(d, group):
                key = identifier(entry.get("MissionID"))
                if key:
                    e.put(
                        "missions",
                        e.get("missions", key=key)
                        | select(entry, "Name Expires PassengerMission")
                        | {"status": status},
                        key=key,
                    )
        e.record(
            "missions",
            {"active_observed": len(d["Active"])}
            if isinstance(d.get("Active"), list)
            else {},
        )
    elif a == "Passengers" and isinstance(d.get("Manifest"), list):
        e.put(
            "passengers",
            {
                "manifest": [
                    select(p, "MissionID Type Count VIP Wanted")
                    for p in records(d, "Manifest")
                ]
            },
            e.ship or e.session,
        )
    elif a in {
        "MissionAccepted",
        "MissionCompleted",
        "MissionFailed",
        "MissionAbandoned",
        "MissionRedirected",
        "CargoDepot",
    }:
        key = identifier(d.get("MissionID"))
        if not key:
            return
        detail = select(
            d,
            "Name LocalisedName Faction DestinationSystem DestinationStation Reward Expiry "
            "Count Commodity PassengerCount PassengerType PassengerVIP PassengerWanted "
            "NewDestinationSystem NewDestinationStation ItemsDelivered TotalItemsToDeliver "
            "UpdateType KillCount TargetType MaterialsReward CommodityReward",
        )
        statuses = {
            "MissionAccepted": "active",
            "MissionCompleted": "completed",
            "MissionFailed": "failed",
            "MissionAbandoned": "abandoned",
        }
        if a in statuses:
            detail["status"] = statuses[a]
        e.put("missions", e.get("missions", key=key) | detail, key=key)
        e.record("missions", detail, key, a == "MissionCompleted")


def reduce_event(e, d):
    a = e.action
    if a in {"Commander", "NewCommander", "LoadGame"}:
        e.put(
            "commander",
            select(d, "Commander Name FID GameMode Group Loan Horizons Odyssey"),
            key=a,
        )
        if a in {"NewCommander", "LoadGame"}:
            e.record(
                "sessions",
                select(d, "Commander Ship ShipID GameMode"),
                significant=True,
            )
    elif a in {"Rank", "Progress", "Promotion", "Reputation"}:
        detail = select(
            d,
            "Combat Trade Explore Soldier Exobiologist Empire Federation CQC "
            "Alliance Independent",
        )
        key = "Rank" if a == "Promotion" else a
        if a == "Promotion":
            detail = e.get("commander", key=key) | detail
        e.put("commander", detail, key=key)
    elif a == "Statistics":
        for name, values in d.items():
            if isinstance(values, dict):
                e.put("statistics", values, key=identifier(name))
    elif a in {"Shutdown", "ClearSavedGame"}:
        e.record("sessions", {"closed": True}, significant=True)
        e.end_session()
        return
    ships(e, d)
    inventory(e, d)
    engineering(e, d)
    missions(e, d)
    economy_navigation(e, d)
    combat_exploration(e, d)
    special_mechanics(e, d)
