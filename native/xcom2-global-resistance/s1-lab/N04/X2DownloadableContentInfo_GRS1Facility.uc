class X2DownloadableContentInfo_GRS1Facility extends X2DownloadableContentInfo;

// One facility in one disposable copy. No action on any other source.
static event OnPreMission(XComGameState StartGameState, XComGameState_MissionSite MissionState)
{
    local XComGameState_BattleData B;
    local XComGameState_WorldRegion W;
    local XComGameState_HeadquartersAlien A;
    local GRS1Trip T;
    local string Campaign;
    if (MissionState == none || MissionState.Source != 'MissionSource_AlienNetwork' ||
        string(MissionState.GeneratedMission.Mission.MissionName) != "SabotageAlienFacility" ||
        StartGameState == none || class'GRS1Trip'.static.Current() != none) return;
    foreach StartGameState.IterateByClassType(class'GRS1Trip',T) return;
    foreach StartGameState.IterateByClassType(class'XComGameState_BattleData',B) break;
    W = XComGameState_WorldRegion(`XCOMHISTORY.GetGameStateForObjectID(MissionState.Region.ObjectID));
    A = XComGameState_HeadquartersAlien(`XCOMHISTORY.GetSingleGameStateObjectForClass(
        class'XComGameState_HeadquartersAlien',true));
    Campaign = class'GRS1Trip'.static.CampaignKey();
    if (B == none || B.m_iMissionID != MissionState.ObjectID || B.ObjectID <= 0 ||
        W == none || W.AlienFacility.ObjectID != B.m_iMissionID ||
        A == none || A.bAcceleratingDoom || Campaign == "") return;
    T = GRS1Trip(StartGameState.CreateNewStateObject(class'GRS1Trip'));
    T.Campaign = Campaign;
    T.SiteID = B.m_iMissionID;
    T.RegionID = W.ObjectID;
    T.BattleID = B.ObjectID;
    T.Seed = B.iLevelSeed;
    T.FacilityDoom = MissionState.Doom;
    T.Trace("depart");
}

// CHL #1425. A new tactical object is not automatically transferred.
// Check the actual pre-cleanup state while the original facility still exists.
static event ModifyStrategyStartState(XComGameState StartState)
{
    local GRS1Trip T;
    local XComGameState_MissionSite M;
    local XComGameState_WorldRegion W;
    local XComGameState_BattleData B;
    local XComGameState_HeadquartersXCom HQ;
    local XComGameState_HeadquartersAlien A;
    T = class'GRS1Trip'.static.Current();
    if (StartState == none || T == none || T.Returned || T.Projected) return;
    B = XComGameState_BattleData(StartState.GetGameStateForObjectID(T.BattleID));
    M = XComGameState_MissionSite(StartState.GetGameStateForObjectID(T.SiteID));
    W = XComGameState_WorldRegion(StartState.GetGameStateForObjectID(T.RegionID));
    foreach StartState.IterateByClassType(class'XComGameState_HeadquartersXCom',HQ) break;
    foreach StartState.IterateByClassType(class'XComGameState_HeadquartersAlien',A) break;
    if (!T.Matches(B) || M == none || W == none || M.Source != 'MissionSource_AlienNetwork' ||
        M.Region.ObjectID != T.RegionID || W.AlienFacility.ObjectID != T.SiteID ||
        HQ == none || HQ.MissionRef.ObjectID != T.SiteID || A == none || A.bAcceleratingDoom ||
        string(B.MapData.ActiveMission.MissionName) != "SabotageAlienFacility") return;
    T = GRS1Trip(StartState.ModifyStateObject(class'GRS1Trip',T.ObjectID));
    if (T == none) return;
    T.Returned = true;
    T.Matched = T.GoalWon(B);
    T.Trace("before-cleanup");
}

static event OnPostMission()
{
    local GRS1Trip T;
    T = class'GRS1Trip'.static.Current();
    if (T == none || !T.Returned || !T.Matched || T.Projected) return;
    Project();
}

// Shared by the verified tactical return and the isolated SDK SimCombat test.
static function Project()
{
    local GRS1Trip T;
    local XComGameState_BattleData B;
    local XComGameState_WorldRegion W;
    local XComGameState G;
    local XComGameState_GameTime ClockState;
    local XComGameState_MissionSite M;
    local XComGameState_HeadquartersXCom HQ;
    local XComGameState_HeadquartersAlien A;
    T = class'GRS1Trip'.static.Current();
    if (T == none || T.Projected || T.GetParentGameState() == none) return;
    B = XComGameState_BattleData(`XCOMHISTORY.GetGameStateForObjectID(T.BattleID));
    W = XComGameState_WorldRegion(`XCOMHISTORY.GetGameStateForObjectID(T.RegionID));
    if (!T.GoalWon(B) || W == none || W.AlienFacility.ObjectID != 0) return;
    G = W.GetParentGameState();
    if (G == none || G.HistoryIndex <= T.GetParentGameState().HistoryIndex) return;
    // RemoveStateObject retains a record flagged bRemoved in the cleanup frame.
    M = XComGameState_MissionSite(G.GetGameStateForObjectID(T.SiteID));
    if (M == none || !M.bRemoved || M.Source != 'MissionSource_AlienNetwork' ||
        M.Region.ObjectID != T.RegionID || M.ObjectID != B.m_iMissionID ||
        string(B.MapData.ActiveMission.MissionName) != "SabotageAlienFacility") return;
    foreach G.IterateByClassType(class'XComGameState_HeadquartersXCom',HQ) break;
    foreach G.IterateByClassType(class'XComGameState_HeadquartersAlien',A) break;
    if (HQ == none || !HQ.bReturningFromMission || HQ.MissionRef.ObjectID != T.SiteID ||
        A == none || A.bAcceleratingDoom || !A.bRecentlySabotagedFacility) return;
    CHReleaseLog("S1-04 cleanup" @ G.HistoryIndex @ A.PendingDoomData.Length,'GRS1Facility');
    ClockState = XComGameState_GameTime(`XCOMHISTORY.GetSingleGameStateObjectForClass(class'XComGameState_GameTime',true));
    if (ClockState == none || ClockState.CurrentTime.m_iYear <= 0) return;
    // Only the diagnostic receipt is changed. No reward, unit, region or timer edits.
    G = class'XComGameStateContext_ChangeContainer'.static.CreateChangeState("S1 diagnostic projection");
    T = GRS1Trip(G.ModifyStateObject(class'GRS1Trip',T.ObjectID));
    T.Projected = true;
    T.Effective = ClockState.CurrentTime;
    T.Expires = T.Effective;
    class'X2StrategyGameRulesetDataStructures'.static.AddHours(T.Expires,168);
    `GAMERULES.SubmitGameState(G);
    T = class'GRS1Trip'.static.Current();
    if (T != none && T.Projected) T.Trace("committed");
}

static event OnLoadedSavedGameToStrategy()
{
    local GRS1Trip T;
    T = class'GRS1Trip'.static.Current();
    if (T != none && T.Campaign == class'GRS1Trip'.static.CampaignKey()) T.Trace("reload");
}
