class GRTrip extends XComGameState_BaseObject dependson(GRWarState);

// One reusable attempt. Never distribute tactical XP or call a reward delegate here.
var string Campaign;
var int SiteID, RegionID, BattleID, Seed, Policy;
var bool Returned, Matched, Applied;
var bool OfferChannels, UsedChannels;
var name MissionType;

static function GRTrip Current()
{
    return GRTrip(`XCOMHISTORY.GetSingleGameStateObjectForClass(class'GRTrip',true));
}

static function int ForSite(XComGameState_MissionSite M)
{
    local string Kind;
    if(M==none || M.Class!=class'XComGameState_MissionSite') return 0;
    Kind=string(M.GeneratedMission.Mission.MissionName);
    if(M.Source=='MissionSource_AlienNetwork' && Kind=="SabotageAlienFacility") return 2;
    if(M.Source=='MissionSource_GuerillaOp' && Kind=="DestroyRelay") return 3;
    if(M.Source=='MissionSource_GuerillaOp' && (Kind=="HackWorkstation" || Kind=="HackWorkstationADV" || Kind=="HackWorkstationTrain")) return 5;
    if(M.Source=='MissionSource_GuerillaOp' && (Kind=="RecoverItem" || Kind=="RecoverItemADV" || Kind=="RecoverItemTrain" || Kind=="RecoverItemVehicle")) return 6;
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
    if(B==none || B.m_bIsFirstMission || B.m_iMissionID!=M.ObjectID || B.ObjectID<=0 || W==none ||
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
    T.MissionType=M.GeneratedMission.Mission.MissionName;
    T.UsedChannels=false;
    T.OfferChannels=(P==3 || P==5 || P==6) && !M.bForceNoSitRep &&
        class'GRInfluence'.default.bLocalChannels &&
        class'GRInfluence'.static.Network(War,War.FindSector(T.RegionID));
    T.Returned=false;
    T.Matched=false;
    T.Applied=false;
}

function bool Matches(XComGameState_BattleData B)
{
    return B!=none && B.ObjectID==BattleID && B.m_iMissionID==SiteID && B.iLevelSeed==Seed;
}

// Once the native orders and plot sitreps are known, use the same WotC
// effect as Private Channels. Only touch this mutable BattleData. The
// strategic mission, force level, squads and all spawn schedules stay intact.
static function StartChannels(XComGameState G)
{
    local XComGameState_BattleData B;
    local GRTrip T;
    local X2SitRepTemplate Template;
    local X2SitRepEffect_ModifyKismetVariable TimerEffect;
    local array<name> Names;
    local int N;
    foreach G.IterateByClassType(class'GRTrip',T) break;
    if(T==none || T.Applied || T.Returned || !T.OfferChannels || T.UsedChannels) return;
    foreach G.IterateByClassType(class'XComGameState_BattleData',B) break;
    if(!T.Matches(B) || B.m_bIsFirstMission || B.MapData.ActiveMission.MissionName!=T.MissionType ||
        (T.Policy!=3 && T.Policy!=5 && T.Policy!=6) ||
        `SecondWaveEnabled('ExtendedMissionTimers') || `SecondWaveEnabled('BetaStrike')) return;
    foreach class'X2SitRepTemplateManager'.static.IterateEffects(class'X2SitRepEffect_ModifyKismetVariable',TimerEffect,B.ActiveSitReps)
        return;
    Template=class'X2SitRepTemplateManager'.static.GetSitRepTemplateManager().FindSitRepTemplate('PrivateChannelsSitRep');
    if(Template==none || Template.PositiveEffects.Length!=1 || Template.PositiveEffects[0]!='IncreaseTimer2Effect' ||
        Template.NegativeEffects.Length!=0 || B.ActiveSitReps.Find('PrivateChannelsSitRep')!=INDEX_NONE) return;
    Names.AddItem('PrivateChannelsSitRep');
    foreach class'X2SitRepTemplateManager'.static.IterateEffects(class'X2SitRepEffect_ModifyKismetVariable',TimerEffect,Names)
    {
        if(TimerEffect.ValueAdjustment!=2) return;
        ++N;
    }
    if(N!=1) return;
    B.ActiveSitReps.AddItem('PrivateChannelsSitRep');
    T.UsedChannels=true;
}

// -2 = unknown or conflicting evidence. Evac after a successful objective
// follows WotC's own result. Do not penalize ambiguous extraction.
function int Result(XComGameState_BattleData B)
{
    local int I;
    local name Goal,Kind;
    if(!Matches(B)) return -2;
    Kind=B.MapData.ActiveMission.MissionName;
    if(MissionType!='' && Kind!=MissionType) return -2;
    if(Policy==2 && Kind=='SabotageAlienFacility') Goal='DestroyFacility';
    else if(Policy==3 && Kind=='DestroyRelay') Goal='DestroyRelay';
    else if(Policy==4 && Kind=='Terror') Goal='Rescue_T1';
    else if(Policy==4 && Kind=='ChosenRetaliation') Goal='SaveCivilians';
    else if(Policy==5 && MissionType!='') Goal='Hack';
    else if(Policy==6 && MissionType!='') Goal='Recover';
    else return -2;
    for(I=0;I<B.MapData.ActiveMission.MissionObjectives.Length;++I)
    {
        if(B.MapData.ActiveMission.MissionObjectives[I].ObjectiveName!=Goal ||
            !B.MapData.ActiveMission.MissionObjectives[I].bIsStrategyObjective) continue;
        if(B.bLocalPlayerWon) return B.MapData.ActiveMission.MissionObjectives[I].bCompleted ? 1 : -2;
        if(B.MapData.ActiveMission.MissionObjectives[I].bCompleted) return -2;
        return B.bMissionAborted ? 0 : -1;
    }
    return -2;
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
    T.Matched=T.Result(B)!=-2;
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
    local int I,J,Hold,Duration,Outcome,Pct;
    local GRWarState.GREntry Timing;
    T=Current();
    if(T==none || !T.Returned || !T.Matched || T.Applied || T.GetParentGameState()==none ||
        War==none || War.SchemaVersion!=2 || T.Campaign!=War.CampaignKey || class'GRFronts'.static.Locked() ||
        !`XCOMHQ.bReturningFromMission || `XCOMHQ.MissionRef.ObjectID!=T.SiteID) return;
    I=War.FindSector(T.RegionID);
    if(I<0 || I>=War.Sectors.Length || (War.LastOperationBattle==T.BattleID &&
        War.LastOperationSite==T.SiteID && War.LastOperationSeed==T.Seed)) return;
    B=XComGameState_BattleData(`XCOMHISTORY.GetGameStateForObjectID(T.BattleID));
    W=XComGameState_WorldRegion(`XCOMHISTORY.GetGameStateForObjectID(T.RegionID));
    Outcome=T.Result(B);
    if(Outcome==-2 || W==none) return;
    if(Outcome==1 && T.Policy==2)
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
    E.Outcome=Outcome;
    War.EnsureDistricts();
    if(T.UsedChannels && B.ActiveSitReps.Find('PrivateChannelsSitRep')!=INDEX_NONE)
    {
        Timing.RegionIndex=I;
        Timing.Kind=10;
        Timing.Outcome=1;
        Timing.Earned=2;
        War.LogEntry(Timing);
    }
    E.UnitR=War.Regions[I].Resistance.Id;
    E.UnitA=War.Regions[I].Advent.Id;
    // Do not turn unrelated tactical kills into permanent casualties.
    if(Outcome<=0)
        class'GRInfluence'.static.Pressure(War,I,E);
    else if((T.Policy==4 || T.Policy==6) && (War.Step>=War.Sectors[I].SupportedUntil || War.Districts[I].SupportKind==1))
    {
        E.Earned=T.Policy==4 ? 28 : 16;
        War.Sectors[I].SupportedUntil=War.Step+E.Earned;
        War.Districts[I].SupportKind=T.Policy;
        War.Districts[I].PressureUntil=0;
    }
    else if(T.Policy!=4 && T.Policy!=6 && (War.Sectors[I].DisruptedUntil==0 ||
        War.Step>=War.Sectors[I].DisruptedUntil+8))
    {
        Duration=T.Policy==2 ? 28 : 16;
        Pct=T.Policy==2 ? Clamp(class'GRInfluence'.default.FacilityHoldPct,25,30) :
            Clamp(class'GRInfluence'.default.SabotageHoldPct,15,25);
        Hold=War.Ready(E.UnitA)*Pct/100;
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
            War.Districts[I].HoldKind=T.Policy;
            E.Earned=Duration;
        }
    }
    ++War.Revision;
    War.LogEntry(E);
    `GAMERULES.SubmitGameState(G);
}
