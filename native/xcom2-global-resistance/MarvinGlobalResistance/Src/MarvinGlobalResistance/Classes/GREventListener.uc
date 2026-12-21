class GREventListener extends X2EventListener;

static function array<X2DataTemplate> CreateTemplates()
{
    local array<X2DataTemplate> Templates;
    local CHEventListenerTemplate Research;

    `CREATE_X2TEMPLATE(class'CHEventListenerTemplate', Research, 'GRResearchListener');
    Research.RegisterInStrategy = true;
    Research.AddCHEvent('ResearchCompleted', OnResearchCompleted, ELD_OnStateSubmitted);
    Templates.AddItem(Research);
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
