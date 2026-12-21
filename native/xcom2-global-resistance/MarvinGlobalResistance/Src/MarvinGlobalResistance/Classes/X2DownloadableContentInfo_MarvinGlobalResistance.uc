class X2DownloadableContentInfo_MarvinGlobalResistance extends X2DownloadableContentInfo
    config(MarvinGlobalResistance)
    dependson(GRWarState);

const SaveVersion = 1;
const StepHours = 6;
const MaxStepsPerUpdate = 4;

var config bool bExportToGameLog;
var config bool bTraceAcceptance;
// Mutable class default for this runtime only. Reset on campaign start and load. Never call SaveConfig.
var private config string ExportSession;
// Transient test request, cleared on every load. Never written to the ini.
var private config int TestPauseConflict;

static function GRWarState FindWar()
{
    return GRWarState(`XCOMHISTORY.GetSingleGameStateObjectForClass(class'GRWarState', true));
}

static event InstallNewCampaign(XComGameState StartState)
{
    local GRWarState War;

    War = GRWarState(StartState.CreateNewStateObject(class'GRWarState'));
    War.SchemaVersion = SaveVersion;
    War.CampaignKey = `FXSLIVE.GetGUID();
    War.NextConflictId = 1;
    default.TestPauseConflict = 0;
    default.ExportSession = "";
}

static function bool CanStart()
{
    return class'XComGameState_HeadquartersXCom'.static.IsObjectiveCompleted('T0_M7_WelcomeToGeoscape');
}

static function bool InitializeRegions(GRWarState War, TDateTime Now)
{
    local XComGameState_HeadquartersXCom HQ;
    local XComGameState_WorldRegion First, Candidate, Neighbor;
    local StateObjectReference Link;

    HQ = `XCOMHQ;
    if (HQ == none)
        return false;

    First = XComGameState_WorldRegion(`XCOMHISTORY.GetGameStateForObjectID(HQ.StartingRegion.ObjectID));
    if (First == none)
        return false;

    // Stable ordering even when the map provides its adjacency list in a different order.
    foreach First.LinkedRegions(Link)
    {
        Candidate = XComGameState_WorldRegion(`XCOMHISTORY.GetGameStateForObjectID(Link.ObjectID));
        if (Candidate != none && Candidate.ObjectID != First.ObjectID &&
            (Neighbor == none || Candidate.ObjectID < Neighbor.ObjectID))
            Neighbor = Candidate;
    }
    if (Neighbor == none)
        return false;

    War.RandomState = First.ObjectID % 65536;
    War.Regions.AddItem(class'GRWarRules'.static.CreateRegion(First.GetReference(), First.GetMyTemplateName(), 0));
    War.Regions.AddItem(class'GRWarRules'.static.CreateRegion(Neighbor.GetReference(), Neighbor.GetMyTemplateName(), 1));
    War.NextStepTime = Now;
    class'X2StrategyGameRulesetDataStructures'.static.AddHours(War.NextStepTime, StepHours);
    return true;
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

static event UpdateDLC()
{
    local GRWarState War;
    local XComGameState Pending;
    local TDateTime Now;
    local int Steps;
    local XComGameState_Tech Research;

    War = FindWar();
    if (War == none || War.SchemaVersion != SaveVersion)
        return;

    Now = class'XComGameState_GeoscapeEntity'.static.GetCurrentTime();
    if (default.bTraceAcceptance && default.TestPauseConflict > 0 &&
        class'GRWarTests'.static.PauseBeforeFinalRound(War, Now, default.TestPauseConflict))
        default.TestPauseConflict = 0;
    if (War.Regions.Length == 0)
    {
        if (!CanStart())
            return;
    }
    else if (!IsDue(War.NextStepTime, Now) && War.Roster.Length > 0)
        return;

    Pending = class'XComGameStateContext_ChangeContainer'.static.CreateChangeState("Global Resistance: advance war");
    War = GRWarState(Pending.ModifyStateObject(class'GRWarState', War.ObjectID));
    if (War.Regions.Length == 0 && !InitializeRegions(War, Now))
    {
        `XCOMHISTORY.CleanupPendingGameState(Pending);
        return;
    }

    War.SyncRoster();
    Research = MagneticResearch();
    while (Steps < MaxStepsPerUpdate && IsDue(War.NextStepTime, Now))
    {
        // A queued step before the actual WotC completion date still uses legacy equipment.
        class'GRWarRules'.static.Tick(War,
            Research != none && IsDue(Research.CompletionTime, War.NextStepTime));
        class'X2StrategyGameRulesetDataStructures'.static.AddHours(War.NextStepTime, StepHours);
        ++Steps;
    }

    class'GRMissionSite'.static.SyncSites(Pending, War);
    `GAMERULES.SubmitGameState(Pending);
    Publish();
}

static event OnLoadedSavedGameToStrategy()
{
    default.TestPauseConflict = 0;
    default.ExportSession = "";
    Publish();
}

static event OnLoadedSavedGameToTactical()
{
    local GRDeployment Deployment;
    local XComGameState_BattleData Battle;

    // A tactical rewind can return to strategy without a strategy load callback.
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

static function Publish()
{
    local GRWarState War;
    local GRWarState.GRRegion Region;
    local string Message;
    local bool bMagnetic;
    local int i;

    if (!default.bExportToGameLog)
        return;

    War = FindWar();
    if (War == none || War.SchemaVersion != SaveVersion || War.Regions.Length != 2)
        return;

    if (default.ExportSession == "")
        default.ExportSession = `FXSLIVE.GetGUID();

    if (default.bTraceAcceptance)
        class'GRWarTests'.static.TraceStrategy(War);
    bMagnetic = MagneticResearch() != none;
    Message = "{\"version\":1,\"campaign\":\"" $ War.CampaignKey $
        "\",\"session\":\"" $ default.ExportSession $ "\",\"step\":" $ War.Step $
        ",\"magnetic\":" $ (bMagnetic ? "true" : "false") $ ",\"regions\":[";
    for (i = 0; i < War.Regions.Length; ++i)
    {
        Region = War.Regions[i];
        if (i > 0)
            Message $= ",";
        Message $= "{\"region\":\"" $ string(Region.RegionTemplate) $ "\",\"control\":" $ Region.Control $
            ",\"conflict\":" $ Region.ConflictId $ ",\"round\":" $ Region.CombatRound $
            ",\"advantage\":" $ Region.Advantage $ ",\"resistance_initiated\":" $
            (Region.bResistanceInitiated ? "true" : "false") $ ",\"last_conflict\":" $ Region.LastConflictId $
            ",\"last_winner\":" $ Region.LastWinner $ ",\"resistance\":" $ FormationJson(Region.Resistance) $
            ",\"advent\":" $ FormationJson(Region.Advent) $ "}";
    }
    CHReleaseLog("MARVIN_GR_V1 " $ Message $ "]}", 'MarvinGlobalResistance');
}

static function string FormationJson(GRWarState.GRFormation Formation)
{
    return "{\"id\":" $ Formation.Id $ ",\"strength\":" $ Formation.Strength $
        ",\"experience\":" $ Formation.Experience $ ",\"losses\":" $ Formation.Losses $
        ",\"recruits\":" $ Formation.Recruits $ "}";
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
}

static event OnPostMission()
{
    // A transfer can change the roster at the same six-hour step. As on
    // save load, publish the restored strategy baseline in a fresh session.
    default.TestPauseConflict = 0;
    default.ExportSession = "";
    Publish();
}
