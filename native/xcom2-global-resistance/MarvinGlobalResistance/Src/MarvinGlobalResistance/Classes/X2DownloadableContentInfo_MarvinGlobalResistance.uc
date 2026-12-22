class X2DownloadableContentInfo_MarvinGlobalResistance extends X2DownloadableContentInfo
    config(MarvinGlobalResistance)
    dependson(GRWarState);

const SaveVersion = 2;
const StepHours = 6;
const MaxStepsPerUpdate = 4;

var config bool bExportToGameLog;
var config bool bEnableExistingCampaign;
var config bool bOpenOnMap;
var config bool Opened;
var private config bool MigrationFailed;
var config bool bTraceAcceptance;
// Mutable class default for this runtime only. Reset on campaign start and load. Never call SaveConfig.
var private config string ExportSession;
// Transient test request, cleared on every load. Never written to the ini.
var private config int TestPauseConflict;
// UI request only. Never persisted, never an authority for settlement.
var config int ReportSite;
var config bool ReportReady;

// The stock militia is flagged as civilian. Generic ADVENT scoring excludes
// civilian targets. Only the intervention roster uses these combatants.
static event OnPostTemplatesCreated()
{
    class'GRCombat'.static.RegisterFighter('CivilianMilitia', 'GRFighter');
    class'GRCombat'.static.RegisterFighter('CivilianMilitiaM2', 'GRFighterM2');
    class'GRCombat'.static.RegisterFighter('CivilianMilitiaM3', 'GRFighterM3');
}

static function GRWarState FindWar()
{
    return GRWarState(`XCOMHISTORY.GetSingleGameStateObjectForClass(class'GRWarState', true));
}

static function GRWarState CreateWar(XComGameState StartState, bool NewCampaign)
{
    local GRWarState War;
    War = GRWarState(StartState.CreateNewStateObject(class'GRWarState'));
    War.SchemaVersion = SaveVersion;
    War.CampaignKey = `FXSLIVE.GetGUID();
    War.NextConflictId = 1;
    War.bOccupiedStart = NewCampaign;
    return War;
}

static event InstallNewCampaign(XComGameState StartState)
{
    local GRWarState War;
    local XComGameState_GameTime ClockState;

    foreach StartState.IterateByClassType(class'GRWarState',War) return;
    War = CreateWar(StartState, true);
    // Regions, their links, HQ and the campaign clock already exist here.
    // No geoscape tick, scan, mission result or UI timer is required to create the fronts.
    foreach StartState.IterateByClassType(class'XComGameState_GameTime',ClockState) break;
    if(ClockState!=none && class'GRFronts'.static.Bootstrap(War,ClockState.CurrentTime,StartState))
        CHReleaseLog("MARVIN_GR_NEW " $ War.ObjectID @ War.Sectors.Length @ War.Roster.Length, 'MarvinGlobalResistance');
    else
        CHReleaseLog("MARVIN_GR_NEW deferred " $ War.ObjectID, 'MarvinGlobalResistance');
    default.ReportSite=0;
    default.ReportReady=false;
    default.MigrationFailed=false;
    default.Opened=false;
    default.TestPauseConflict = 0;
    default.ExportSession = "";
}

static function bool CanStart()
{
    return class'XComGameState_HeadquartersXCom'.static.IsObjectiveCompleted('T0_M7_WelcomeToGeoscape');
}

static function XComGameState_Tech MagneticResearch()
{
    local XComGameState_HeadquartersXCom HQ;
    local XComGameState_Tech Tech;
    local StateObjectReference TechRef;

    HQ = `XCOMHQ;
    if (HQ == none || !HQ.IsTechResearched('MagnetizedWeapons'))
        return none;

    foreach HQ.TechsResearched(TechRef)
    {
        Tech = XComGameState_Tech(`XCOMHISTORY.GetGameStateForObjectID(TechRef.ObjectID));
        if (Tech != none && Tech.GetMyTemplateName() == 'MagnetizedWeapons')
            return Tech;
    }
    return none;
}

static function bool IsDue(TDateTime Due, TDateTime Now)
{
    return !class'X2StrategyGameRulesetDataStructures'.static.LessThan(Now, Due);
}

// The return flag can survive Gatecrasher for days. Never clear a stock
// flag. Check actual flight and the active screen when entering strategy.
static function bool AircraftReady()
{
    local XComGameState_Skyranger Transport;
    if(`XCOMHQ==none || `XCOMHQ.IsCurrentlyInFlight()) return false;
    Transport=`XCOMHQ.GetSkyranger();
    return Transport!=none && !Transport.IsCurrentlyInFlight();
}

static function bool SafeToStart()
{
    return `HQPRES!=none && class'CHHelpers'.static.GeoscapeReadyForUpdate() &&
        AircraftReady() && CanStart();
}

static event UpdateDLC()
{
    local GRWarState War;
    local XComGameState Pending;
    local TDateTime Now;
    local int Steps;
    if (default.MigrationFailed || `XCOMHQ == none || `HQPRES == none) return;
    if (`XCOMHQ.bReturningFromMission && !SafeToStart()) return;
    War = FindWar();
    if (War == none && default.bEnableExistingCampaign && SafeToStart() && !class'GRFronts'.static.Locked())
    {
        Pending=class'XComGameStateContext_ChangeContainer'.static.CreateChangeState("GR: enable in existing campaign");
        War = CreateWar(Pending, false);
        default.ExportSession = "";
        Now=class'XComGameState_GeoscapeEntity'.static.GetCurrentTime();
        if(War==none || !class'GRFronts'.static.Bootstrap(War,Now))
        {
            default.MigrationFailed=true;
        `XCOMHISTORY.CleanupPendingGameState(Pending);
            return;
        }
        `GAMERULES.SubmitGameState(Pending);
        Publish();
        return;
    }
    if (War == none || War.SchemaVersion < 1 || War.SchemaVersion > SaveVersion) return;
    Now = class'XComGameState_GeoscapeEntity'.static.GetCurrentTime();
    if (War.Sectors.Length == 0)
    {
        if (!SafeToStart()) return;
    }
    else if (War.SchemaVersion != SaveVersion || War.Sectors.Length != War.Regions.Length ||
             !IsDue(War.NextStepTime, Now)) return;

    Pending = class'XComGameStateContext_ChangeContainer'.static.CreateChangeState("Global Resistance: advance war");
    War = GRWarState(Pending.ModifyStateObject(class'GRWarState', War.ObjectID));
    if (War.Sectors.Length == 0 && !class'GRFronts'.static.Bootstrap(War, Now))
    {
        default.MigrationFailed=true;
        `XCOMHISTORY.CleanupPendingGameState(Pending);
        return;
    }

    while (Steps < MaxStepsPerUpdate && IsDue(War.NextStepTime, Now))
    {
        class'GRFronts'.static.Advance(War);
        class'X2StrategyGameRulesetDataStructures'.static.AddHours(War.NextStepTime, StepHours);
        ++Steps;
    }

    // Never generate expired mission sites while catching up an older save.
    if (!IsDue(War.NextStepTime, Now))
    {
        class'GRInfluence'.static.Deliver(Pending,War);
        class'GRMissionSite'.static.SyncSites(Pending, War);
    }
    if (Steps>1 || War.Step==1)
        CHReleaseLog("MARVIN_GR_ADVANCE " $ War.ObjectID @ War.Step @ Steps @ War.NextConflictId, 'MarvinGlobalResistance');
    `GAMERULES.SubmitGameState(Pending);
    Publish();
}

static event OnLoadedSavedGameToStrategy()
{
    default.ReportSite=0;
    default.ReportReady=false;
    default.MigrationFailed=false;
    default.Opened=false;
    default.TestPauseConflict = 0;
    default.ExportSession = "";
    Publish();
}

static event OnLoadedSavedGameToTactical()
{
    local GRDeployment Deployment;
    local XComGameState_BattleData Battle;

    // A tactical rewind can return to strategy without a strategy load callback.
    default.ReportSite=0;
    default.ReportReady=false;
    default.MigrationFailed=false;
    default.Opened=false;
    default.TestPauseConflict = 0;
    default.ExportSession = "";
    Battle = XComGameState_BattleData(`XCOMHISTORY.GetSingleGameStateObjectForClass(class'XComGameState_BattleData', true));
    if (Battle == none || GRMissionSite(`XCOMHISTORY.GetGameStateForObjectID(Battle.m_iMissionID)) == none)
        return;

    Deployment = GRDeployment(`XCOMHISTORY.GetSingleGameStateObjectForClass(class'GRDeployment', true));
    if (Deployment == none || Deployment.SiteId != Battle.m_iMissionID)
    {
        CHReleaseLog("MARVIN_GR_REJECTED missing saved deployment " $ Battle.m_iMissionID, 'MarvinGlobalResistance');
        return;
    }
    CHReleaseLog("MARVIN_GR_RESUME " $ Deployment.ConflictId @ Deployment.Slots.Length @ int(Deployment.bBound), 'MarvinGlobalResistance');
    // LoadTacticalGame calls HideLoadingScreen only while a movie is playing.
    // Cold loads can end the movie before this tick. Use the complete
    // presentation cleanup (including StopMovie for a loading Bink).
    // Rendering alone leaves the loading soundtrack playing.
    if (!class'XComEngine'.static.IsAnyMoviePlaying())
    {
        `PRES.HideLoadingScreen();
        CHReleaseLog("MARVIN_GR_RENDER " $ Deployment.ConflictId, 'MarvinGlobalResistance');
    }
}

static function string FormationData(GRWarState War,GRWarState.GRFormation F)
{
    return "[" $ F.Id $ "," $ F.Strength $ "," $ War.Ready(F.Id) $ "," $ F.Losses $ "]";
}

static function Publish()
{
    local GRWarState War;
    local GRWarState.GRRegion R;
    local GRWarState.GRSector S;
    local string Message;
    local int I;
    if(!default.bExportToGameLog) return;
    War=FindWar();
    if(War==none || War.SchemaVersion!=2 || War.Sectors.Length==0 || War.Sectors.Length!=War.Regions.Length) return;
    if(default.ExportSession=="") default.ExportSession=`FXSLIVE.GetGUID();
    Message="{\"version\":2,\"campaign\":\"" $ War.CampaignKey $ "\",\"session\":\"" $ default.ExportSession $
        "\",\"revision\":" $ War.Revision $ ",\"step\":" $ War.Step $ ",\"capacity\":" $ War.Rules.Capacity $
        ",\"weapon\":" $ class'GRFronts'.static.WeaponTier() $ ",\"armor\":" $ class'GRFronts'.static.ArmorTier() $
        ",\"force_level\":" $ class'GRFronts'.static.ForceLevel() $ ",\"supply_pct\":" $ War.Rate() $ ",\"regions\":[";
    for(I=0;I<War.Regions.Length;++I)
    {
        R=War.Regions[I];
        S=War.Sectors[I];
        if(I>0) Message $= ",";
        Message $= "{\"region\":\"" $ string(R.RegionTemplate) $ "\",";
        if(War.Contact(I))
        {
            Message $= "\"control\":" $ R.Control $ ",\"conflict\":" $ R.ConflictId $ ",\"round\":" $ R.CombatRound $
                ",\"advantage\":" $ R.Advantage $ ",\"forces\":[" $ FormationData(War,R.Resistance) $
                "," $ FormationData(War,S.Militia.Reserve) $ "," $ FormationData(War,R.Advent) $
                "," $ FormationData(War,S.Garrison.Reserve) $ "]}";
        }
        else
        {
            Message $= "\"as_of\":" $ S.IntelStep $ ",\"band\":" $ S.ReportControl $
                ",\"resistance_min\":" $ (S.ReportR/5)*5 $ ",\"advent_min\":" $ (S.ReportA/5)*5 $
                ",\"fighting\":" $ (S.ReportBattle ? "true" : "false") $ "}";
        }
    }
    if(Len(Message)<4090) CHReleaseLog("MARVIN_GR_V2 " $ Message $ "]}",'MarvinGlobalResistance');
}

exec function GRPublish()
{
    Publish();
}

// Stops manual scanning only. Does not advance time or affect flight.
exec function GRTestPause(int ConflictId)
{
    if (default.bTraceAcceptance && default.bExportToGameLog)
    {
        default.TestPauseConflict = Max(0, ConflictId);
        CHReleaseLog("MARVIN_GR_TEST_PAUSE_ARM " $ default.TestPauseConflict, 'MarvinGlobalResistance');
    }
}

exec function GRTestRules()
{
    class'GRWarTests'.static.Run();
}

static event OnPreMission(XComGameState StartGameState, XComGameState_MissionSite MissionState)
{
    if (GRMissionSite(MissionState) != none)
        class'GRDeployment'.static.Prepare(StartGameState, GRMissionSite(MissionState), FindWar());
    else class'GRTrip'.static.Depart(StartGameState,MissionState,FindWar());
}

static event ModifyStrategyStartState(XComGameState StartState)
{
    class'GRTrip'.static.ReturnTrip(StartState);
}

static event OnPostMission()
{
    local GRWarState War;
    War=FindWar();
    default.ReportReady=false;
    default.ReportSite=0;
    if(War!=none && War.Debrief.Battle>0 && War.Debrief.Battle==War.LastResultId &&
        `XCOMHQ!=none && War.Debrief.SiteId==`XCOMHQ.MissionRef.ObjectID)
        default.ReportSite=War.Debrief.SiteId;
    class'GRTrip'.static.Apply(War);
    // A transfer can change the roster at the same six-hour step. As on
    // save load, publish the restored strategy baseline in a fresh session.
    default.MigrationFailed=false;
    default.Opened=false;
    default.TestPauseConflict = 0;
    default.ExportSession = "";
    Publish();
}

static event OnExitPostMissionSequence()
{
    default.ReportReady=default.ReportSite>0;
}

static function bool PresentReport(GRWarState War)
{
    if(!default.ReportReady || War==none) return false;
    default.ReportReady=false;
    if(default.ReportSite!=War.Debrief.SiteId) return false;
    default.ReportSite=0;
    return class'GRDebrief'.static.Display(War);
}
