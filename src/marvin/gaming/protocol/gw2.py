"""Public GW2 feeds. Only allow-listed fields reach Gaming, never guild identifiers."""

from datetime import datetime
import json

from . import standard


def project(stream, raw):
    from .domain import Entity, Fact

    data = json.loads(raw)
    if stream == "build":
        if type(data["id"]) is not int or data["id"] < 0:
            raise ValueError("unsupported_format")
        return None, [Fact(version=1,position=0,subject="build",kind="measurement",value=data["id"],
                           unit="version",occurred_ms=None)]
    rows = []
    def add(key, schema, **fields):
        rows.append(Entity(version=1, subject=key, position=0, occurred_ms=None, kind="entity",
                           data=dict(schema_id=schema, **fields)))

    if stream == "market":
        if len(data)!=3 or {row["id"] for row in data} != {19721,19750,19701}:
            raise ValueError("stale_target")
        for row in data:
            add("item_"+str(row["id"]), "market.quote.v1", item_id=row["id"],
                tradable=row["whitelisted"], buys=row["buys"], sells=row["sells"])
        return None, rows
    if data["id"] != "2-1" or not data["maps"]:
        raise ValueError("stale_target")
    start = datetime.fromisoformat(data["start_time"])
    end = datetime.fromisoformat(data["end_time"])
    if not start.tzinfo or not end.tzinfo or end <= start:
        raise ValueError("stale_target")
    for team in ("red", "green", "blue"):
        add("team_"+team, "match.score.v1", team=team.title(), world_id=data["worlds"][team],
            score=data["scores"][team], kills=data["kills"][team], deaths=data["deaths"][team],
            victory_points=data["victory_points"][team], start=data["start_time"], end=data["end_time"])
    for arena in data["maps"]:
        for node in arena["objectives"]:
            if len(rows) >= 128:
                raise ValueError("resource_limit")
            add("zone_"+node["id"], "match.objective.v1", map_id=arena["id"],
                category=node["type"], owner=node["owner"], last_flipped=node.get("last_flipped"),
                capture_points=node.get("points_capture"))
    return "wvw_2-1_"+str(int(start.timestamp())), rows


def update(registry, item, generation, raw):
    from .domain import RECORD
    from .stream import Batch, checkpoint, ingest

    try:
        campaign, rows = project(item.target.stream, raw)
    except (KeyError, IndexError, TypeError, OverflowError) as exc:
        raise ValueError("unsupported_format") from exc
    if len(rows)>128 or len({row.subject for row in rows}) != len(rows):
        raise ValueError("resource_limit")

    def read(db):
        registry.authorize(item, "collect", generation)
        previous = db.execute("SELECT subject,body FROM live_state WHERE source=?", (item.id,)).fetchall()
        return checkpoint(db,item), {k:RECORD.validate_json(v) for k,v in previous}

    point, state = registry.store.run(read)
    if point and campaign and point.campaign and int(campaign.rsplit("_",1)[1]) < int(point.campaign.rsplit("_",1)[1]):
        raise ValueError("stale_target")
    rebuild = not point or point.campaign != campaign or state.keys() != {r.subject for r in rows}
    if not rebuild:
        rows = [r for r in rows if r.model_copy(update={"position":state[r.subject].position}) != state[r.subject]]
    if not rows:
        return False
    position = point.position if point else 0
    revision = point.revision+1 if point else 1
    if item.target.stream == "build":
        revision = rows[0].value
    batch = Batch(version=1,game=item.game,producer=item.target.producer,stream=item.target.stream,
        stream_epoch=1,revision=revision,through=position+len(rows),campaign=campaign,branch=None,session=None,
        snapshot=rebuild,complete=False,records=[r.model_copy(update={"position":position+i})
                                               for i,r in enumerate(rows,1)])
    ingest(registry,item,generation,batch,expected=point)
    return True


def adapter():
    from .adapters import Adapter, Feed
    base = "https://api.guildwars2.com/v2/"
    return Adapter("Guild Wars 2", "api", game="gw2", producer="arena", default_stream="build",
        hint="Торговые заявки каждые 2 мин, матч WvW 2-1 каждую минуту, сборка раз в час.",
        entities={model:standard.ENTITIES[model] for model in (standard.Quote,standard.Score,standard.Objective)},
        feeds={
            "market": Feed("Торговый пост",base+"commerce/prices?ids=19721,19750,19701",120),
            "wvw": Feed("Матч WvW 2-1",base+"wvw/matches/2-1",60),
            "build": Feed("Сборка",base+"build",3600),
        }, update=update)
