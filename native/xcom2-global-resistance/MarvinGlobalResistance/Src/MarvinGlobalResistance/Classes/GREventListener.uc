class GREventListener extends X2EventListener config(MarvinGlobalResistance);

var config string TraceFixtureType;

static function array<X2DataTemplate> CreateTemplates()
{
    local array<X2DataTemplate> Templates;
    local CHEventListenerTemplate Research, Fixture;

    `CREATE_X2TEMPLATE(class'CHEventListenerTemplate', Research, 'GRResearchListener');
    Research.RegisterInStrategy = true;
    Research.AddCHEvent('ResearchCompleted', OnResearchCompleted, ELD_OnStateSubmitted);
    Templates.AddItem(Research);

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
    if (Tech != none && Tech.GetMyTemplateName() == 'MagnetizedWeapons')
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
