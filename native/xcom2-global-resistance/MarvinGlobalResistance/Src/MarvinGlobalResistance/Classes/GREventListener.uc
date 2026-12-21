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
    Tactical.AddCHEvent('PostAliensSpawned', BindDeployment, ELD_Immediate);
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

static function EventListenerReturn BindDeployment(Object EventData, Object EventSource,
    XComGameState StartState, Name EventID, Object CallbackData)
{
    local GRDeployment Deployment;

    foreach StartState.IterateByClassType(class'GRDeployment', Deployment)
        Deployment.Bind(StartState);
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
