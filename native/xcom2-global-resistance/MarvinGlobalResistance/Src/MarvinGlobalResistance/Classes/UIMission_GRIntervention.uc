class UIMission_GRIntervention extends UIMission_SupplyRaid dependson(GRWarState);

// Keep WotC's Alert_SupplyRaidBlades, camera, sound, navigation and both buttons.
// The native FindMission skips its source search when MissionRef is already set.
var localized string Offensive, Defensive, AttackGoal, DefenseGoal;
var localized string ForecastLabel, FavoredR, FavoredA, EvenOdds, TimeLimit;
var int BattleID;
var string ObjectiveGR, BriefGR;
var bool bLeaving;

static function Present(GRMissionSite Selected)
{
    local UIMission_GRIntervention Blades;
    local GRMissionSite Current;
    local GRWarState War;
    local int Index;

    // A selected pin can put the globe in its flight UI state before takeoff.
    // Block actual travel and modal screens, not that transient map state.
    if(Selected==none || `HQPRES==none || UIStrategyMap(`SCREENSTACK.GetCurrentScreen())==none ||
        !AircraftReady()) return;
    Current=GRMissionSite(`XCOMHISTORY.GetGameStateForObjectID(Selected.ObjectID));
    if(Current==none || Current.ConflictId!=Selected.ConflictId || !Current.IsLive()) return;
    War=class'X2DownloadableContentInfo_MarvinGlobalResistance'.static.FindWar();
    Index=War.Regions.Find('ConflictId',Current.ConflictId);
    if(Index==INDEX_NONE || Index>=War.Sectors.Length) return;

    Blades=`HQPRES.Spawn(class'UIMission_GRIntervention',`HQPRES);
    Blades.MissionRef=Current.GetReference();
    Blades.Describe(War,War.Regions[Index]);
    `SCREENSTACK.Push(Blades);
    if(`GAME.GetGeoscape().IsScanning())
        `HQPRES.StrategyMap2D.ToggleScan();
}

static function bool AircraftReady()
{
    local XComGameState_Skyranger Transport;
    if(`XCOMHQ==none || `XCOMHQ.bReturningFromMission || `XCOMHQ.IsCurrentlyInFlight()) return false;
    Transport=`XCOMHQ.GetSkyranger();
    return Transport==none || !Transport.IsCurrentlyInFlight();
}

simulated function Describe(GRWarState War,GRWarState.GRRegion Front)
{
    local int Allies,Enemies,Divisor,Trend,Remaining;
    local string Odds;
    BattleID=Front.ConflictId;
    m_strSupplyMission=Front.bResistanceInitiated ? Offensive : Defensive;
    ObjectiveGR=Front.bResistanceInitiated ? AttackGoal : DefenseGoal;
    Allies=War.Ready(Front.Resistance.Id);
    Enemies=War.Ready(Front.Advent.Id);
    Divisor=Max(1,Min(Allies,Enemies));
    while(Divisor>1 && (Allies%Divisor!=0 || Enemies%Divisor!=0)) --Divisor;
    Trend=class'GRFronts'.static.Outlook(War,Front);
    Odds=Trend>1 ? FavoredR : (Trend< -1 ? FavoredA : EvenOdds);
    Remaining=class'GRFronts'.static.WindowHours(War,Front);
    BriefGR=class'GRCommand'.default.Friend @ Allies $ "  /  ADVENT " $ Enemies;
    BriefGR $= "  (" $ (Allies/Divisor) $ ":" $ (Enemies/Divisor) $ ")";
    BriefGR $= "<br>" $ ForecastLabel @ Odds;
    BriefGR $= "<br>" $ TimeLimit @ Remaining @ class'GRCommand'.default.Hours;
}

simulated function string GetObjectiveString()
{
    return ObjectiveGR;
}

simulated function string GetRaidDesc()
{
    return BriefGR;
}

// The existing GR deployment owns both groups. A preview must not roll a new
// schedule, add Chosen spawn tags or report militia as Shadow Chamber enemies.
simulated function UpdateData()
{
    ShadowChamber.Hide();
    SitrepPanel.Hide();
    ChosenPanel.Hide();
}

simulated function RemoveMissionTacticalTags()
{
    // Paired with the read-only UpdateData above.
}

simulated function bool CanTakeMission()
{
    local GRMissionSite Site;
    Site=GRMissionSite(GetMission());
    return Site!=none && Site.ConflictId==BattleID && Site.IsLive() && AircraftReady();
}

simulated public function OnLaunchClicked(UIButton Button)
{
    if(bLeaving || bIsRemoved || `SCREENSTACK.GetCurrentScreen()!=self) return;
    bLeaving=true;
    if(!CanTakeMission())
    {
        CloseScreen();
        return;
    }
    // Includes WotC's cross-region travel check, squad selection and arrival.
    super.OnLaunchClicked(Button);
}
