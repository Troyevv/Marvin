class GRCombat extends Object dependson(XComGameState_AIUnitData);

static function name Fighter(int Tier)
{
    return Tier == 2 ? 'GRFighterM3' : (Tier == 1 ? 'GRFighterM2' : 'GRFighter');
}

static function RegisterFighter(name SourceName, name FighterName)
{
    local X2CharacterTemplateManager Manager;
    local X2CharacterTemplate Source, Variant;
    local int I;

    Manager = class'X2CharacterTemplateManager'.static.GetCharacterTemplateManager();
    Source = Manager.FindCharacterTemplate(SourceName);
    if (Source == none || Manager.FindCharacterTemplate(FighterName) != none)
        return;

    Variant = new(None, string(FighterName)) class'X2CharacterTemplate'(Source);
    Variant.SetTemplateName(FighterName);
    Variant.CharacterGroupName = Source.CharacterGroupName;
    Variant.strCharacterName = Source.strCharacterName;
    for (I = 0; I < eStat_MAX; ++I)
        Variant.CharacterBaseStats[I] = Source.CharacterBaseStats[I];
    // Generic target selectors filter out civilians. Do not retain the
    // civilian hit modifier or rely on dynamic ::CharacterRoot resolution
    // for a template with a different name. Use the existing militia tree.
    Variant.bIsCivilian = false;
    Variant.Abilities.RemoveItem('CivilianEasyToHit');
    Variant.strBehaviorTree = "GRMilitiaRoot";
    Manager.AddCharacterTemplate(Variant);
}

static function GRDeployment Active()
{
    local GRDeployment Deployment;
    local XComGameState_BattleData Battle;
    Deployment = GRDeployment(`XCOMHISTORY.GetSingleGameStateObjectForClass(class'GRDeployment', true));
    if (Deployment == none || !Deployment.bBound || !Deployment.bNativeContact || Deployment.SiteId <= 0)
        return none;
    Battle = XComGameState_BattleData(`XCOMHISTORY.GetSingleGameStateObjectForClass(class'XComGameState_BattleData', true));
    if (Battle == none || Battle.m_iMissionID != Deployment.SiteId)
        return none;
    return Deployment;
}

// CHL #1036 has no unit parameter. Limit the change to sight alerts in a
// bound intervention. The engine still checks hostility, LOS and concealment.
static function EventListenerReturn AllowContact(Object Data, Object Source, XComGameState State, Name EventID, Object Callback)
{
    local XComLWTuple Tuple;
    Tuple = XComLWTuple(Data);
    if (Tuple != none && Tuple.Data.Length == 2 && Tuple.Data[0].i == eAC_SeesSpottedUnit && Active() != none)
        Tuple.Data[1].b = true;
    return ELR_NoInterrupt;
}

// Seed native AI memory once. No fabricated sighting through cover and
// no alert about the player's squad. The AI retains its own target choice.
static function EventListenerReturn Engage(Object Data, Object Source, XComGameState State, Name EventID, Object Callback)
{
    local GRDeployment Deployment;
    local int I;
    local XComGameState_Unit Unit, Enemy;
    local XComGameState_AIUnitData Brain;
    local XComGameState_BattleData Battle;
    local GRMissionSite Site;
    local StateObjectReference Ref;
    local array<StateObjectReference> Visible;
    local AlertAbilityInfo Info;
    local int BrainID, Contacts, Orders;
    local vector Axis, Rally;

    Deployment = Active();
    if (Deployment == none || State == none)
        return ELR_NoInterrupt;
    Site = GRMissionSite(`XCOMHISTORY.GetGameStateForObjectID(Deployment.SiteId));
    if (Site == none || Site.ConflictId != Deployment.ConflictId)
        return ELR_NoInterrupt;
    Battle = XComGameState_BattleData(`XCOMHISTORY.GetSingleGameStateObjectForClass(class'XComGameState_BattleData'));
    Axis = Normal(Battle.MapData.SoldierSpawnLocation - Battle.MapData.ObjectiveLocation) *
        class'XComWorldData'.const.WORLD_StepSize;

    for (I = 0; I < Deployment.Slots.Length; ++I)
    {
        Unit = XComGameState_Unit(`XCOMHISTORY.GetGameStateForObjectID(Deployment.Slots[I].UnitRef.ObjectID));
        if (Unit == none || !Unit.IsAlive() || (Deployment.Slots[I].bAlly ? Unit.GetTeam() != eTeam_Resistance : Unit.GetTeam() != eTeam_Alien))
            continue;
        BrainID = Unit.GetAIUnitDataID();
        if (BrainID <= 0)
            continue;
        Brain = XComGameState_AIUnitData(State.ModifyStateObject(class'XComGameState_AIUnitData', BrainID));
        Info.AnalyzingHistoryIndex = `XCOMHISTORY.GetCurrentHistoryIndex();
        Info.AlertUnitSourceID = 0;
        Visible.Length = 0;
        class'X2TacticalVisibilityHelpers'.static.GetAllVisibleEnemyUnitsForUnit(Unit.ObjectID, Visible,
            class'X2TacticalVisibilityHelpers'.default.GameplayVisibleFilter);
        foreach Visible(Ref)
        {
            Enemy = XComGameState_Unit(`XCOMHISTORY.GetGameStateForObjectID(Ref.ObjectID));
            if (Enemy == none || (Deployment.Slots[I].bAlly ? Enemy.GetTeam() != eTeam_Alien : Enemy.GetTeam() != eTeam_Resistance) ||
                !Enemy.IsAlive() || Enemy.IsConcealed() || !Unit.IsEnemyUnit(Enemy))
                continue;
            Info.AlertTileLocation = Enemy.TileLocation;
            Info.AlertUnitSourceID = Enemy.ObjectID;
            if (Brain.AddAlertData(Unit.ObjectID, eAC_SeesSpottedUnit, Info, State))
                ++Contacts;
            break;
        }
        if (Info.AlertUnitSourceID == 0)
        {
            // With no visible opponent the attacker investigates the opposing
            // line. Defenders get a rally point on their own side of the front.
            Rally = Battle.MapData.ObjectiveLocation +
                Axis * (Site.MilitiaAttacks ? 2.0 : 9.0);
            Info.AlertTileLocation = `XWORLD.GetTileCoordinatesFromPosition(Rally);
            if (Brain.AddAlertData(Unit.ObjectID, eAC_MapwideAlert_Hostile, Info, State))
                ++Orders;
        }
    }
    CHReleaseLog("MARVIN_GR_CONTACT " $ Deployment.ConflictId @ Contacts @ Orders @ Deployment.Slots.Length, 'MarvinGlobalResistance');
    return ELR_NoInterrupt;
}
