"""Fixture of the attempt and reload contract. Does not read WotC saves."""
from pathlib import Path
from tempfile import TemporaryDirectory
import json

root = Path(__file__).parent
uc = (root / "X2DownloadableContentInfo_GRS1Facility.uc").read_text()
trip = (root / "GRS1Trip.uc").read_text()
after, load = uc.split("static event OnPostMission()")[1].split("static event OnLoadedSavedGameToStrategy()")
assert "M == none || !M.bRemoved" in after and "M.Region.ObjectID != T.RegionID" in after
assert "G.GetGameStateForObjectID(T.SiteID)" in after
assert "T.Effective = ClockState.CurrentTime" in after
assert "ReadyAt(RegionID,ClockState.CurrentTime)" in trip
assert after.count('SubmitGameState(') == 1
assert after.index('T.Projected) return') < after.index('T.Projected = true') < after.index('SubmitGameState(')
assert 'AddHours(T.Expires,168)' in after
assert 'ModifyStateObject(' not in load and 'SubmitGameState(' not in load and 'OnPostMission(' not in load
assert 'LessThan(When,Effective)' in trip and '!class' in trip and 'LessThan(When,Expires)' in trip
assert 'B.ObjectID == BattleID' in trip and 'B.iLevelSeed == Seed' in trip and 'B.m_iMissionID == SiteID' in trip
for forbidden in ['GiveRewards(', 'AddResource(', 'AddDoom', 'RemoveDoom', 'DelayDoomTimers(',
                  'GRWarState', 'OnSuccessFn(', 'AlienNetworkOnSuccess(', 'IncreaseForceLevel(']:
    assert forbidden not in uc + trip
assert uc.count("ModifyStateObject(class'GRS1Trip'") == uc.count("ModifyStateObject(") == 2

def project(state, event, hour):
    if (state['receipt'] is not None or any(event[k] != v for k,v in state['attempt'].items())
            or not all(event[k] for k in ('success','destroyed','cleared','removed','submitted'))
            or event['accelerating']):
        return False
    state['receipt'] = [hour, hour + 168]
    return True

def ready(state, region, hour):
    interval = state['receipt']
    if interval and region == state['attempt']['region'] and interval[0] <= hour < interval[1]:
        return 6
    return 8

attempt = dict(campaign="synthetic", site=811, region=20, battle=914, seed=3,
               source="MissionSource_AlienNetwork", mission="SabotageAlienFacility",
               goal="DestroyFacility")
facts = dict(attempt,success=True,destroyed=True,cleared=True,removed=True,submitted=True,accelerating=False)
state = dict(attempt=attempt, receipt=None)
for field,value in facts.items():
    negative = dict(facts)
    negative[field] = (not value) if isinstance(value,bool) else None
    assert not project(state,negative,100) and state["receipt"] is None
assert project(state,facts,100)
assert not project(state,facts,120)
with TemporaryDirectory() as td:
    path = Path(td)/"test.json"
    path.write_text(json.dumps(state))
    restored = json.loads(path.read_text())
    assert not project(restored,facts,150)
    assert restored["receipt"] == [100,268]
    assert [ready(restored,20,h) for h in (99,100,267,268)] == [8,6,6,8]
    assert ready(restored,21,101)==8
print("PASS fixture:",len(facts),"negative cases, duplicate, JSON reload, expiry, adjacent region")
