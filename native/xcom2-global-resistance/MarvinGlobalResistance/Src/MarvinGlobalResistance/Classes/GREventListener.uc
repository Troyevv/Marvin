class GREventListener extends X2EventListener config(MarvinGlobalResistance);

var config string TraceFixtureType;

static function array<X2DataTemplate> CreateTemplates()
{
    local array<X2DataTemplate> Templates;
    local CHEventListenerTemplate Research, Fixture, Tactical, Selection;

    `CREATE_X2TEMPLATE(class'CHEventListenerTemplate', Research, 'GRResearchListener');
    Research.RegisterInStrategy = true;
    Research.AddCHEvent('ResearchCompleted', OnResearchCompleted, ELD_OnStateSubmitted);
    Templates.AddItem(Research);

    `CREATE_X2TEMPLATE(class'CHEventListenerTemplate', Tactical, 'GRDeploymentListener');
    Tactical.RegisterInTactical = true;
    Tactical.AddCHEvent('PostMissionObjectivesSpawned', AlignInterventionMap, ELD_Immediate);
    Tactical.AddCHEvent('PostAliensSpawned', BindDeployment, ELD_Immediate);
    Tactical.AddCHEvent('OnTacticalBeginPlay', class'GRCombat'.static.Engage, ELD_Immediate);
    Tactical.AddCHEvent('OverrideEnemyFactionsAlertsOutsideVision', class'GRCombat'.static.AllowContact, ELD_Immediate);
    Tactical.AddCHEvent('OnDistributeTacticalGameEndXp', SettleDeployment, ELD_Immediate);
    Templates.AddItem(Tactical);

    `CREATE_X2TEMPLATE(class'CHEventListenerTemplate', Selection, 'GRSelectionListener');
    Selection.RegisterInStrategy = true;
    Selection.AddCHEvent('StrategyMapMissionSiteSelected', SelectSite, ELD_Immediate);
    Templates.AddItem(Selection);

    if (default.TraceFixtureType != "")
    {
        `CREATE_X2TEMPLATE(class'CHEventListenerTemplate', Fixture, 'GRFixtureListener');
        Fixture.RegisterInTactical = true;
        Fixture.AddCHEvent('PostAliensSpawned', TraceFixture, ELD_Immediate);
        Templates.AddItem(Fixture);
    }
    return Templates;
}

static function EventListenerReturn OnResearchCompleted(Object EventData, Object EventSource,
    XComGameState GameState, Name EventID, Object CallbackData)
{
    local XComGameState_Tech Tech;

    Tech = XComGameState_Tech(EventData);
    if (Tech != none && (Tech.GetMyTemplateName()=='MagnetizedWeapons' || Tech.GetMyTemplateName()=='PlasmaRifle' ||
        Tech.GetMyTemplateName()=='PlatedArmor' || Tech.GetMyTemplateName()=='PoweredArmor'))
        class'X2DownloadableContentInfo_MarvinGlobalResistance'.static.Publish();

    return ELR_NoInterrupt;
}


static function EventListenerReturn TraceFixture(Object EventData, Object EventSource,
    XComGameState StartState, Name EventID, Object CallbackData)
{
    local XComGameState_AIGroup Group;
    local XComTacticalMissionManager Manager;

    Manager = `TACTICALMISSIONMGR;
    if (StartState == none || Manager == none || Manager.ActiveMission.sType != default.TraceFixtureType)
        return ELR_NoInterrupt;

    foreach StartState.IterateByClassType(class'XComGameState_AIGroup', Group)
    {
        if (Group.TeamName == eTeam_Resistance || Group.TeamName == eTeam_Alien)
            CHReleaseLog("MARVIN_GR_FIXTURE " $ Manager.ActiveMission.sType @
                string(Group.TeamName) @ string(Group.EncounterID) @ string(Group.PrePlacedEncounterTag) @
                string(Group.m_arrMembers.Length), 'MarvinGlobalResistance');
    }
    return ELR_NoInterrupt;
}

// Seamless travel can leave the parcel manager pointing at a different
// instance of the same BattleData. Phase 4 calls ChooseSoldierSpawn just
// after this event. Its two line-of-play anchors must reach the start
// state that SpawnAllAliens and subsequent tactical saves will read.
static function EventListenerReturn AlignInterventionMap(Object EventData, Object EventSource,
    XComGameState GameState, Name EventID, Object CallbackData)
{
    local XComGameState StartState;
    local GRDeployment Deployment;
    local XComParcelManager Parcels;
    local XComGameState_BattleData Generated, Current;

    StartState = `XCOMHISTORY.GetStartState();
    if (StartState == none)
        return ELR_NoInterrupt;
    foreach StartState.IterateByClassType(class'GRDeployment', Deployment)
        break;
    if (Deployment == none || Deployment.bBound || Deployment.SiteId <= 0)
        return ELR_NoInterrupt;

    Parcels = `PARCELMGR;
    if (Parcels == none)
        return ELR_NoInterrupt;
    Generated = Parcels.BattleDataState;
    if (!Deployment.OwnsBattle(Generated))
        return ELR_NoInterrupt;
    Current = XComGameState_BattleData(StartState.GetGameStateForObjectID(Generated.ObjectID));
    if (Current == none || Current == Generated || Current.m_iMissionID != Deployment.SiteId ||
        Current.iLevelSeed != Generated.iLevelSeed || Current.MapData.PlotMapName != Generated.MapData.PlotMapName)
        return ELR_NoInterrupt;

    // Layer selection runs after the transition. Preserve it for reload
    // without replacing the mission, objectives or the selected schedule.
    Current.MapData.ActiveLayers = Generated.MapData.ActiveLayers;
    Parcels.BattleDataState = Current;
    CHReleaseLog("MARVIN_GR_PARCEL " $ Deployment.ConflictId @ Deployment.SiteId @ Current.iLevelSeed, 'MarvinGlobalResistance');
    return ELR_NoInterrupt;
}

static function EventListenerReturn BindDeployment(Object EventData, Object EventSource,
    XComGameState StartState, Name EventID, Object CallbackData)
{
    local GRDeployment Deployment;

    if (StartState == none) return ELR_NoInterrupt;
    foreach StartState.IterateByClassType(class'GRDeployment', Deployment)
    {
        Deployment.Bind(StartState);
        return ELR_NoInterrupt;
    }
    class'GRTrip'.static.StartChannels(StartState);
    return ELR_NoInterrupt;
}

static function EventListenerReturn SelectSite(Object EventData, Object EventSource,
    XComGameState GameState, Name EventID, Object CallbackData)
{
    if (GRMissionSite(EventSource) != none)
        class'UIMission_GRIntervention'.static.Present(GRMissionSite(EventSource));
    return ELR_NoInterrupt;
}

static function EventListenerReturn SettleDeployment(Object EventData, Object EventSource,
    XComGameState GameState, Name EventID, Object CallbackData)
{
    class'GRDeployment'.static.Settle(GameState);
    return ELR_NoInterrupt;
}
