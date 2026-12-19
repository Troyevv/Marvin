"""EDGPT domain reducers. Values in the archive always retain their original JSON."""

import json
from datetime import datetime, timedelta

from .domains import combat_exploration, economy_navigation, special_mechanics
from .equipment import engineering, inventory, ships
from .tracking import progress, route_signal
from .values import dump, identifier, records, select


class GameEvent:
    def __init__(self, db, edition, row):
        self.db, self.edition, self.row = db, edition, row
        self.seq = self.marker = row["seq"]
        self.action = row["event"] or "DamagedRecord"
        self.changed_sections = set()
        self.recorded = False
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

    def continues_save(self, old, data):
        """Only join ordinary logins from the same ordered Journal source."""
        if not old["epoch"]:
            return False
        previous = self.db.execute(
            "SELECT source,generation,event,source_time FROM observations WHERE seq=?",
            (old["seq"],),
        ).fetchone()
        if previous["source"] != self.row["source"]:
            return False
        # A reset with no FID is not indexed by journal_order on older archives.
        if self.db.execute(
            """SELECT 1 FROM observations WHERE event IN ('ClearSavedGame','NewCommander')
               AND commander IS NULL AND source=? AND environment=?
               AND source_time BETWEEN ? AND ? LIMIT 1""",
            (self.row["source"], self.world, previous["source_time"], self.row["source_time"]),
        ).fetchone():
            return False
        if not old["epoch"].startswith("unconfirmed/"):
            return True
        if self.action not in {"Commander", "LoadGame"}:
            return False
        if previous["generation"] == self.row["generation"] and self.action == "LoadGame":
            return previous["event"] is not None
        if previous["event"] != "Shutdown" or not previous["source_time"] or not self.row["source_time"]:
            return False
        old_scope = dump([self.world, self.fid, old["epoch"]])
        login = self.db.execute(
            """SELECT data FROM entities WHERE edition=? AND scope=? AND section='commander'
               AND owner='' AND object='LoadGame'""", (self.edition, old_scope)
        ).fetchone()
        if not login:
            return False
        name = data.get("Name") or data.get("Commander")
        prior = json.loads(login[0]).get("Commander")
        return not (name and prior and name != prior)

    def open_session(self, data=None):
        old = self.db.execute(
            "SELECT * FROM pilots WHERE edition=? AND world=? AND fid=?", self.pilot
        ).fetchone()
        self.epoch = None
        if self.action == "NewCommander":
            self.epoch = self.row["prefix_hash"].hex()
        elif old and (old["session"] == self.session or self.continues_save(old, data or {})):
            self.epoch = old["epoch"]
        # Keep the uncertainty visible. The first observed session anchors the
        # chain, while telemetry and location still start afresh on each login.
        self.epoch = self.epoch or "unconfirmed/" + self.session
        self.scope = dump([self.world, self.fid, self.epoch])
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

    def put(self, section, data, owner="", key="", quality="known", *, merge=False, retain=()):
        if owner is None or key is None:
            return
        self.changed_sections.add(section)
        sources = {field: self.seq for field in data}
        if merge or retain:
            prior = self.db.execute(
                "SELECT data,field_sources FROM entities WHERE edition=? AND scope=? AND "
                "section=? AND owner=? AND object=?",
                (*self.base, section, owner, key),
            ).fetchone()
            if prior:
                values, origins = json.loads(prior["data"]), json.loads(prior["field_sources"])
                # A replacement snapshot can omit identity fields. Keep their
                # original source without carrying forward stale measurements.
                if not merge:
                    values = {k: values[k] for k in retain if k in values}
                    origins = {k: origins[k] for k in values}
                data = values | data
                sources = origins | sources
        self.db.execute(
            "INSERT OR REPLACE INTO entities VALUES(?,?,?,?,?,?,?,?,?)",
            (
                *self.base,
                section,
                owner,
                key,
                dump(data),
                self.seq,
                quality,
                dump(sources),
            ),
        )

    def remove(self, section, owner="", key=None):
        self.changed_sections.add(section)
        clause = " AND object=?" if key is not None else ""
        args = (*self.base, section, owner)
        self.db.execute(
            "DELETE FROM entities WHERE edition=? AND scope=? AND section=? AND owner=?"
            + clause,
            (*args, key) if key is not None else args,
        )

    def record(self, section, details, key="", significant=False):
        self.recorded = True
        self.db.execute(
            "INSERT OR REPLACE INTO game_history VALUES(?,?,?,?,?,?,?,?,?,?,?)",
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
                self.seq,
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
                    identifier(entry.get("MissionID"))
                    for g in ("Active", "Complete", "Failed")
                    for entry in records(d, g)
                }
                for row in e.db.execute(
                    """SELECT object,data FROM entities WHERE edition=? AND scope=? AND section='missions'
                       AND owner='' AND json_extract(data,'$.status')='active'""",
                    e.base,
                ).fetchall():
                    if row[0] not in active:
                        e.record(
                            "missions",
                            {
                                "mission_id": row[0],
                                "previous_status": "active",
                                "status": "no_longer_active",
                            },
                            row[0],
                        )
                        e.put(
                            "missions",
                            {"status": "no_longer_active"},
                            key=row[0],
                            merge=True,
                        )
            for entry in records(d, group):
                key = identifier(entry.get("MissionID"))
                if key:
                    previous = e.get("missions", key=key).get("status")
                    if previous != status:
                        e.record(
                            "missions",
                            {
                                "mission_id": key,
                                "previous_status": previous,
                                "status": status,
                            },
                            key,
                        )
                    observed = select(entry, "Name Expires PassengerMission")
                    remaining = entry.get("Expires")
                    if type(remaining) is int and remaining > 0 and e.row["source_time"]:
                        try:
                            observed["Expiry"] = (datetime.fromisoformat(e.row["source_time"]) +
                                                  timedelta(seconds=remaining)).isoformat()
                        except (ValueError, OverflowError):
                            pass
                    e.put(
                        "missions",
                        observed
                        | {"status": status},
                        key=key,
                        merge=True,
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
            "UpdateType KillCount Target TargetType TargetFaction Wing Influence Reputation TargetType_Localised "
            "DestinationSettlement OldDestinationSystem OldDestinationStation PassengerVIPs Fine PermitsAwarded "
            "ItemsCollected CargoType StartMarketID EndMarketID Progress MaterialsReward CommodityReward",
        )
        statuses = {
            "MissionAccepted": "active",
            "MissionCompleted": "completed",
            "MissionFailed": "failed",
            "MissionAbandoned": "abandoned",
        }
        prior = e.get("missions", key=key)
        objective = progress(a, prior, d)
        if objective and (a == "CargoDepot" or a == "MissionAccepted"):
            detail["objective_progress"] = objective
        if a == "MissionAccepted":
            detail["accepted_at"] = e.row["source_time"]
            detail["origin"] = e.get("navigation", e.session, "location")
        if a in statuses:
            detail["status"] = statuses[a]
        e.put("missions", detail, key=key, merge=True)
        change = {**detail, "mission_id": key, "previous_status": prior.get("status")}
        if "objective_progress" in detail:
            change["previous_progress"] = prior.get("objective_progress")
        e.record("missions", change, key, a == "MissionCompleted")


def reduce_event(e, d):
    a = e.action
    if a == "SellOrganicData" and e.row["source_time"]:
        # A copied receipt must not change the balance, history or HUD a second time.
        # Keep identical entries at different indices inside a genuine receipt.
        prior = e.db.execute(
            """SELECT 1 FROM observations o INDEXED BY observation_event
               CROSS JOIN game_history h ON h.seq=o.seq
               WHERE o.event=? AND o.source_time=? AND h.edition=? AND h.scope=?
                 AND h.section='exploration' AND h.details=? LIMIT 1""",
            (a, e.row["source_time"], *e.base, dump(select(d, "MarketID BioData"))),
        ).fetchone()
        if prior:
            return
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
        e.put("commander", detail, key=key, merge=a == "Promotion")
    elif a == "Statistics":
        for name, values in d.items():
            if isinstance(values, dict):
                e.put("statistics", values, key=identifier(name))
    elif a in {"Shutdown", "ClearSavedGame"}:
        route_signal(e, d)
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
    if not e.recorded and e.changed_sections:
        e.record("state", {"updated_sections": sorted(e.changed_sections)})
