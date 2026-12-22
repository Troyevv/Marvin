class GRTrip extends XComGameState_BaseObject dependson(GRWarState);

// One reusable attempt. Never distribute tactical XP or call a reward delegate here.
var string Campaign;
var int SiteID, RegionID, BattleID, Seed, Policy;
var bool Returned, Matched, Applied;

static function GRTrip Current()
{
    return GRTrip(`XCOMHISTORY.GetSingleGameStateObjectForClass(class'GRTrip',true));
}

static function int ForSite(XComGameState_MissionSite M)
{
    local string Kind;
    if(M==none || GRMissionSite(M)!=none) return 0;
    Kind=string(M.GeneratedMission.Mission.MissionName);
    if(M.Source=='MissionSource_AlienNetwork' && Kind=="SabotageAlienFacility") return 2;
    if(M.Source=='MissionSource_GuerillaOp' && Kind=="DestroyRelay") return 3;
    if(M.Source=='MissionSource_Retaliation' && (Kind=="Terror" || Kind=="ChosenRetaliation")) return 4;
    return 0;
}

static function Depart(XComGameState G,XComGameState_MissionSite M,GRWarState War)
{
    local XComGameState_BattleData B;
    local XComGameState_WorldRegion W;
    local GRTrip T;
    local int P;
    P=ForSite(M);
    if(P==0 || G==none || War==none || War.SchemaVersion!=2 || class'GRFronts'.static.Locked() ||
        War.FindSector(M.Region.ObjectID)<0) return;
    foreach G.IterateByClassType(class'GRTrip',T) return;
    foreach G.IterateByClassType(class'XComGameState_BattleData',B) break;
    W=XComGameState_WorldRegion(`XCOMHISTORY.GetGameStateForObjectID(M.Region.ObjectID));
    if(B==none || B.m_iMissionID!=M.ObjectID || B.ObjectID<=0 || W==none ||
        (P==2 && W.AlienFacility.ObjectID!=M.ObjectID)) return;
    T=Current();
    if(T==none) T=GRTrip(G.CreateNewStateObject(class'GRTrip'));
    else T=GRTrip(G.ModifyStateObject(class'GRTrip',T.ObjectID));
    if(T==none) return;
    T.Campaign=War.CampaignKey;
    T.SiteID=B.m_iMissionID;
    T.RegionID=W.ObjectID;
    T.BattleID=B.ObjectID;
    T.Seed=B.iLevelSeed;
    T.Policy=P;
    T.Returned=false;
    T.Matched=false;
    T.Applied=false;
}

function bool Matches(XComGameState_BattleData B)
{
    return B!=none && B.ObjectID==BattleID && B.m_iMissionID==SiteID && B.iLevelSeed==Seed;
}

function bool Won(XComGameState_BattleData B)
{
    local int I;
    local name Goal;
    local string Kind;
    if(!Matches(B) || !B.bLocalPlayerWon) return false;
    Kind=string(B.MapData.ActiveMission.MissionName);
    if(Policy==4) return !B.bMissionAborted && (Kind=="Terror" || Kind=="ChosenRetaliation");
    if(Policy==2 && Kind=="SabotageAlienFacility") Goal='DestroyFacility';
    else if(Policy==3 && Kind=="DestroyRelay") Goal='DestroyRelay';
    else return false;
    for(I=0;I<B.MapData.ActiveMission.MissionObjectives.Length;++I)
        if(B.MapData.ActiveMission.MissionObjectives[I].ObjectiveName==Goal)
            return B.MapData.ActiveMission.MissionObjectives[I].bIsStrategyObjective &&
                B.MapData.ActiveMission.MissionObjectives[I].bCompleted;
    return false;
}

// CHL #1425. Match the attempt before stock mission cleanup.
static function ReturnTrip(XComGameState G)
{
    local GRTrip T;
    local XComGameState_MissionSite M;
    local XComGameState_WorldRegion W;
    local XComGameState_BattleData B;
    local XComGameState_HeadquartersXCom HQ;
    T=Current();
    if(G==none || T==none || T.Returned || T.Applied) return;
    B=XComGameState_BattleData(G.GetGameStateForObjectID(T.BattleID));
    M=XComGameState_MissionSite(G.GetGameStateForObjectID(T.SiteID));
    W=XComGameState_WorldRegion(G.GetGameStateForObjectID(T.RegionID));
    foreach G.IterateByClassType(class'XComGameState_HeadquartersXCom',HQ) break;
    if(!T.Matches(B) || ForSite(M)!=T.Policy || W==none || M.Region.ObjectID!=T.RegionID ||
        (T.Policy==2 && W.AlienFacility.ObjectID!=T.SiteID) ||
        HQ==none || HQ.MissionRef.ObjectID!=T.SiteID) return;
    T=GRTrip(G.ModifyStateObject(class'GRTrip',T.ObjectID));
    if(T==none) return;
    T.Returned=true;
    T.Matched=T.Won(B);
}

static function Apply(GRWarState War)
{
    local GRTrip T;
    local XComGameState_BattleData B;
    local XComGameState_WorldRegion W;
    local XComGameState G;
    local XComGameState_MissionSite M;
    local XComGameState_HeadquartersAlien A;
    local GRWarState.GREntry E;
    local int I,J,Hold,Duration;
    T=Current();
    if(T==none || !T.Returned || !T.Matched || T.Applied || T.GetParentGameState()==none ||
        War==none || War.SchemaVersion!=2 || T.Campaign!=War.CampaignKey || class'GRFronts'.static.Locked() ||
        !`XCOMHQ.bReturningFromMission || `XCOMHQ.MissionRef.ObjectID!=T.SiteID) return;
    I=War.FindSector(T.RegionID);
    if(I<0 || I>=War.Sectors.Length || (War.LastOperationBattle==T.BattleID &&
        War.LastOperationSite==T.SiteID && War.LastOperationSeed==T.Seed)) return;
    B=XComGameState_BattleData(`XCOMHISTORY.GetGameStateForObjectID(T.BattleID));
    W=XComGameState_WorldRegion(`XCOMHISTORY.GetGameStateForObjectID(T.RegionID));
    if(!T.Won(B) || W==none) return;
    if(T.Policy==2)
    {
        G=W.GetParentGameState();
        if(W.AlienFacility.ObjectID!=0 || G==none || G.HistoryIndex<=T.GetParentGameState().HistoryIndex) return;
        M=XComGameState_MissionSite(G.GetGameStateForObjectID(T.SiteID));
        foreach G.IterateByClassType(class'XComGameState_HeadquartersAlien',A) break;
        if(M==none || !M.bRemoved || M.Source!='MissionSource_AlienNetwork' ||
            M.Region.ObjectID!=T.RegionID || A==none || !A.bRecentlySabotagedFacility) return;
    }
    G=class'XComGameStateContext_ChangeContainer'.static.CreateChangeState("GR: regional operation");
    War=GRWarState(G.ModifyStateObject(class'GRWarState',War.ObjectID));
    T=GRTrip(G.ModifyStateObject(class'GRTrip',T.ObjectID));
    T.Applied=true;
    War.LastOperationBattle=T.BattleID;
    War.LastOperationSite=T.SiteID;
    War.LastOperationSeed=T.Seed;
    E.RegionIndex=I;
    E.Kind=T.Policy;
    E.Control=War.Regions[I].Control;
    E.Outcome=1;
    E.UnitR=War.Regions[I].Resistance.Id;
    E.UnitA=War.Regions[I].Advent.Id;
    // Do not turn unrelated tactical kills into permanent casualties.
    if(T.Policy==4 && War.Step>=War.Sectors[I].SupportedUntil)
    {
        War.Sectors[I].SupportedUntil=War.Step+28;
        E.Earned=28;
    }
    else if(T.Policy!=4 && War.Step>=War.Sectors[I].DisruptedUntil)
    {
        Duration=T.Policy==2 ? 28 : 16;
        Hold=War.Ready(E.UnitA)*(T.Policy==2 ? 35 : 25)/100;
        for(J=0;J<War.Roster.Length && Hold>0;++J)
        {
            if(War.Roster[J].Formation!=E.UnitA || War.Roster[J].Wounds>0) continue;
            War.Roster[J].Wounds=Duration;
            War.Roster[J].Unavailable=true;
            --Hold;
            ++E.Wounded;
        }
        if(E.Wounded>0)
        {
            War.Sectors[I].DisruptedUntil=War.Step+Duration;
            E.Earned=Duration;
        }
    }
    ++War.Revision;
    War.LogEntry(E);
    `GAMERULES.SubmitGameState(G);
}
