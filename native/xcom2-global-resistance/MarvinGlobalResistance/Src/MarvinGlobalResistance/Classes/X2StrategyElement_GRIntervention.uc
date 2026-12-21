class X2StrategyElement_GRIntervention extends X2StrategyElement;

static function array<X2DataTemplate> CreateTemplates()
{
    local array<X2DataTemplate> Templates;
    local X2MissionSourceTemplate Source;

    `CREATE_X2TEMPLATE(class'X2MissionSourceTemplate', Source, 'GRIntervention');
    Source.OverworldMeshPath = "UI_3D.Overwold_Final.SupplyRaid_AdvConvoy";
    Source.MissionImage = "img:///UILibrary_StrategyImages.X2StrategyMap.Alert_Supply_Raid";
    Source.bRequiresSkyrangerTravel = true;
    Source.bSkipRewardsRecap = true;
    Source.bIncreasesForceLevel = false;
    Source.bDisconnectRegionOnFail = false;
    Source.CanLaunchMissionFn = CanLaunch;
    Source.WasMissionSuccessfulFn = Successful;
    Source.OnSuccessFn = Retire;
    Source.OnFailureFn = Retire;
    Templates.AddItem(Source);
    return Templates;
}

static function bool CanLaunch(XComGameState_MissionSite MissionState)
{
    return GRMissionSite(MissionState) != none && GRMissionSite(MissionState).IsLive();
}

static function bool Successful(XComGameState_BattleData BattleDataState)
{
    return !BattleDataState.bMissionAborted && BattleDataState.OneStrategyObjectiveCompleted();
}

static function Retire(XComGameState NewGameState, XComGameState_MissionSite MissionState)
{
    local GRWarState War;
    local int i;

    War = class'X2DownloadableContentInfo_MarvinGlobalResistance'.static.FindWar();
    if (War != none)
    {
        i = War.Regions.Find('LastIntervention', GRMissionSite(MissionState).ConflictId);
        if (i != INDEX_NONE)
            CHReleaseLog("MARVIN_GR_TRANSFER " $ War.Regions[i].LastIntervention @ War.Regions[i].Resistance.Strength @ War.Regions[i].Advent.Strength, 'MarvinGlobalResistance');
        else
            CHReleaseLog("MARVIN_GR_REJECTED " $ GRMissionSite(MissionState).ConflictId @ "strategy", 'MarvinGlobalResistance');
    }
    MissionState.RemoveEntity(NewGameState);
}
