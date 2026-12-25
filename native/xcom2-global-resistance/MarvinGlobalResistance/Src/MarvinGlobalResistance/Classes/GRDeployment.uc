class GRDeployment extends XComGameState_BaseObject dependson(GRWarState);

// Created only in the tactical start state. Saved with the battle, discarded
// on return. Identity remains strategy-owned even if control changes in combat.
struct GRSlot
{
    var GRWarState.GRMember Member;
    var StateObjectReference UnitRef;
    var bool bAlly;
};

var int SiteId;
var int ConflictId;
var bool bMagnetic;
var int WeaponLevel, ArmorLevel, EnemyLevel;
var array<GRSlot> Slots;
var bool bBound;
// Only newly bound deployments opt in. Loaded A4 battles retain their AI state.
var bool bNativeContact;

// A deployment object alone is not authority to change a tactical battle.
// Match the current battle, the real GR source and the same conflict.
function bool OwnsBattle(XComGameState_BattleData Battle)
{
    local GRMissionSite Site;
    if(Battle==none || SiteId<=0 || ConflictId<=0 || Battle.m_iMissionID!=SiteId) return false;
    Site=GRMissionSite(`XCOMHISTORY.GetGameStateForObjectID(SiteId));
    return Site!=none && Site.Source=='GRIntervention' && Site.ConflictId==ConflictId;
}

static function Prepare(XComGameState StartState, GRMissionSite Site, GRWarState War)
{
    local GRDeployment Deployment;
    local GRWarState.GRRegion Front;
    local GRWarState.GRMember Member;
    local GRSlot Slot;
    local int i;

    if (StartState == none || Site == none || Site.Source != 'GRIntervention' || Site.ConflictId <= 0 || War == none)
        return;
    i = War.Regions.Find('ConflictId', Site.ConflictId);
    if (i == INDEX_NONE || War.Regions[i].Site.ObjectID != Site.ObjectID)
        return;
    Front = War.Regions[i];
    // Carry the existing strategy object into tactical history so the normal
    // reverse transfer sees the latest version with the same ObjectID.
    StartState.ModifyStateObject(class'GRWarState', War.ObjectID);
    Deployment = GRDeployment(StartState.CreateNewStateObject(class'GRDeployment'));
    Deployment.SiteId = Site.ObjectID;
    Deployment.ConflictId = Site.ConflictId;
    Deployment.bMagnetic = Site.bMagnetic;
    Deployment.WeaponLevel=Site.WeaponLevel;
    Deployment.ArmorLevel=Site.ArmorLevel;
    Deployment.EnemyLevel=Site.EnemyLevel;
    foreach War.Roster(Member)
    {
        if (War.SchemaVersion==2 && Member.Wounds>0) continue;
        if (Member.Formation != Front.Resistance.Id && Member.Formation != Front.Advent.Id)
            continue;
        Slot.Member = Member;
        Slot.bAlly = Member.Formation == Front.Resistance.Id;
        Deployment.Slots.AddItem(Slot);
    }
    CHReleaseLog("MARVIN_GR_DEPART " $ Site.ConflictId @ Front.CombatRound @ Site.ResistanceCount @ Site.AdventCount @ int(Site.bMagnetic), 'MarvinGlobalResistance');
}

function bool BindUnit(XComGameState StartState, XComGameState_Unit Unit, bool bAlly)
{
    local XComGameState_Item Weapon;
    local GRWarState.GRMember Member;
    local int i, Health, Aim;
    local name ExpectedWeapon, ExpectedTemplate;

    if (Unit == none)
        return false;
    Weapon = Unit.GetItemInSlot(eInvSlot_PrimaryWeapon, StartState);
    ExpectedWeapon = bAlly ? class'GRWarRules'.static.ResistanceWeapon(bMagnetic) : 'AdvTrooperM1_WPN';
    ExpectedTemplate = bAlly ? class'GRCombat'.static.Fighter(WeaponLevel) : 'AdvTrooperM1';
    if(bAlly && WeaponLevel==2)
    {
        ExpectedWeapon='MilitiaRifle_BM';
    }
    if(!bAlly && EnemyLevel>0)
    {
        ExpectedTemplate=EnemyLevel==2 ? 'AdvTrooperM3' : 'AdvTrooperM2';
        ExpectedWeapon=EnemyLevel==2 ? 'AdvTrooperM3_WPN' : 'AdvTrooperM2_WPN';
    }
    if (Weapon == none || Weapon.GetMyTemplateName() != ExpectedWeapon || Unit.GetMyTemplateName() != ExpectedTemplate)
    {
        CHReleaseLog("MARVIN_GR_LOADOUT_MISMATCH " $ Unit.GetMyTemplateName() @ ExpectedWeapon, 'MarvinGlobalResistance');
        return false;
    }

    for (i = 0; i < Slots.Length; ++i)
    {
        if (Slots[i].bAlly != bAlly || Slots[i].UnitRef.ObjectID != 0)
            continue;
        Member = Slots[i].Member;
        Slots[i].UnitRef = Unit.GetReference();
        if (bAlly && Member.FirstName!="")
        {
            if(Member.bIdentified) Unit.SetTAppearance(Member.Appearance);
            Unit.SetCharacterName(Member.FirstName, Member.LastName, "");
        }
        if (bAlly && class'X2DownloadableContentInfo_MarvinGlobalResistance'.default.bTraceAcceptance)
        {
            CHReleaseLog("MARVIN_GR_IDENTITY " $ ConflictId @ Member.Formation @ Member.Serial @
                Member.Wounds @ Member.Experience @ int(Member.bIdentified) @
                int(Member.bIdentified && Member.Appearance == Unit.kAppearance &&
                    Member.FirstName == Unit.GetFirstName() && Member.LastName == Unit.GetLastName()), 'MarvinGlobalResistance');
        }
        // M2 also doubles default HP. Magnetic research grants a rifle only.
        if (bAlly && (bMagnetic || ArmorLevel>0))
        {
            Health = class'X2CharacterTemplateManager'.static.GetCharacterTemplateManager().FindCharacterTemplate('CivilianMilitia').GetCharacterBaseStat(eStat_HP);
            Unit.SetBaseMaxStat(eStat_HP, Health+ArmorLevel*2);
        }
        Health = Max(1, int(Unit.GetMaxStat(eStat_HP)) - Member.Wounds);
        Unit.SetCurrentStat(eStat_HP, Health);
        Aim = int(Unit.GetBaseStat(eStat_Offense)) + Min(3, Member.Experience / 4);
        Unit.SetBaseMaxStat(eStat_Offense, Aim);
        Unit.SetCurrentStat(eStat_Offense, Aim);
        CHReleaseLog("MARVIN_GR_UNIT " $ ConflictId @ Member.Formation @ Member.Serial @ Unit.ObjectID @ string(Unit.GetTeam()) @ Weapon.GetMyTemplateName() @ Health @ Aim, 'MarvinGlobalResistance');
        return true;
    }
    return false;
}

function Bind(XComGameState StartState)
{
    local XComGameState_AIGroup Group;
    local XComGameState_Unit Unit;
    local StateObjectReference Ref;
    local int Count;
    local GRLanding Layout;
    local bool bValid;
    local XComGameState_BattleData Battle;

    if (StartState==none || bBound) return;
    foreach StartState.IterateByClassType(class'XComGameState_BattleData', Battle) break;
    if (!OwnsBattle(Battle)) return;
    bValid = true;
    foreach StartState.IterateByClassType(class'XComGameState_AIGroup', Group)
    {
        if (!((Group.TeamName == eTeam_Resistance && Group.EncounterID == 'GRMilitia') ||
              (Group.TeamName == eTeam_Alien && Group.EncounterID == 'GRAdvent'))) continue;
        foreach Group.m_arrMembers(Ref)
        {
            Unit = XComGameState_Unit(StartState.GetGameStateForObjectID(Ref.ObjectID));
            if (Unit == none || Unit.GetTeam() != Group.TeamName || !BindUnit(StartState, Unit, Group.TeamName == eTeam_Resistance))
                bValid = false;
            ++Count;
        }
    }
    bBound = bValid && Count == Slots.Length && Count > 0;
    if (bBound)
    {
        // PostAliensSpawned is still building the start state. No load or
        // begin-play callback is allowed to reposition either formation.
        Layout=new class'GRLanding';
        Layout.Arrange(StartState,self,Battle);
        bNativeContact = true;
        foreach StartState.IterateByClassType(class'XComGameState_AIGroup', Group)
        {
            if ((Group.TeamName == eTeam_Resistance && Group.EncounterID == 'GRMilitia') ||
                (Group.TeamName == eTeam_Alien && Group.EncounterID == 'GRAdvent'))
                Group.bProcessedScamper = true;
        }
    }
    CHReleaseLog("MARVIN_GR_BOUND " $ ConflictId @ Count @ Slots.Length @ int(bBound), 'MarvinGlobalResistance');
}

// Before MaxTurrets=0 a map could add a stationary ADVENT turret after
// the two formations were selected. Only accept that precise legacy case.
// Every soldier must already have been bound at spawn. Never rebind or
// alter units during loading, and never forgive an extra mobile combatant.
function bool LegacyTurretOnly()
{
    local XComGameState StartState;
    local XComGameState_AIGroup Group;
    local XComGameState_Unit Unit;
    local StateObjectReference Ref;
    local GRSlot Slot;
    local array<int> Found;
    local int Turrets, Index;
    local bool bMatched;

    Index = `XCOMHISTORY.FindStartStateIndex();
    if (Index < 0 || Slots.Length == 0)
        return false;
    StartState = `XCOMHISTORY.GetGameStateFromHistory(Index, eReturnType_Reference, false);
    if (StartState == none)
        return false;

    foreach StartState.IterateByClassType(class'XComGameState_AIGroup', Group)
    {
        if (Group.TeamName != eTeam_Resistance && Group.TeamName != eTeam_Alien)
            continue;
        foreach Group.m_arrMembers(Ref)
        {
            Unit = XComGameState_Unit(StartState.GetGameStateForObjectID(Ref.ObjectID));
            if (Unit == none || Unit.GetTeam() != Group.TeamName)
                return false;
            if (Group.TeamName == eTeam_Alien && Unit.IsTurret())
            {
                ++Turrets;
                continue;
            }
            if (Found.Find(Ref.ObjectID) != INDEX_NONE)
                return false;
            bMatched = false;
            foreach Slots(Slot)
            {
                if (Slot.UnitRef.ObjectID == Ref.ObjectID && Slot.bAlly == (Group.TeamName == eTeam_Resistance))
                {
                    bMatched = true;
                    break;
                }
            }
            if (!bMatched)
                return false;
            Found.AddItem(Ref.ObjectID);
        }
    }
    if (Turrets == 0 || Found.Length != Slots.Length)
        return false;
    CHReleaseLog("MARVIN_GR_LEGACY_TURRET " $ ConflictId @ Found.Length @ Turrets, 'MarvinGlobalResistance');
    return true;
}

// Highlander #221 records victim references even for non-soldier killers.
// Credit only a unique killer from the original squad or the bound militia.
// Never infer kills from changes to the strength of the opposing formation.
function AttributeLoss(int Victim, XComGameState_HeadquartersXCom HQ, out GRWarState.GRDebriefData Report)
{
    local XComGameState_Unit Killer;
    local array<StateObjectReference> Victims;
    local GRSlot Slot;
    local int SourceId;
    foreach `XCOMHISTORY.IterateByClassType(class'XComGameState_Unit',Killer)
    {
        Victims=Killer.GetKills();
        if(Victims.Find('ObjectID',Victim)==INDEX_NONE) continue;
        if(SourceId!=0) return;
        SourceId=Killer.ObjectID;
    }
    if(SourceId<=0) return;
    foreach Slots(Slot)
    {
        if(Slot.UnitRef.ObjectID!=SourceId) continue;
        if(Slot.bAlly) ++Report.ByMilitia;
        return;
    }
    if(HQ!=none && HQ.Squad.Find('ObjectID',SourceId)!=INDEX_NONE) ++Report.BySquad;
}

function Capture(GRWarState War,GRWarState.GRRegion Front,XComGameState_BattleData Battle)
{
    local GRWarState.GRDebriefData Report;
    local XComGameState_HeadquartersXCom HQ;
    local XComGameState_Unit Unit;
    local GRSlot Slot;
    local int I;
    Report.Battle=ConflictId;
    Report.SiteId=SiteId;
    Report.BeforeR=Front.Resistance.Strength;
    Report.BeforeA=Front.Advent.Strength;
    Report.ReadyR=War.Ready(Front.Resistance.Id);
    Report.ReadyA=War.Ready(Front.Advent.Id);
    Report.InitialEdge=Front.Advantage;
    HQ=XComGameState_HeadquartersXCom(`XCOMHISTORY.GetSingleGameStateObjectForClass(class'XComGameState_HeadquartersXCom',true));
    foreach Slots(Slot)
    {
        if(Slot.bAlly) continue;
        Unit=XComGameState_Unit(`XCOMHISTORY.GetGameStateForObjectID(Slot.UnitRef.ObjectID));
        if(Unit.IsDead()) AttributeLoss(Unit.ObjectID,HQ,Report);
    }
    for(I=0;I<Battle.MapData.ActiveMission.MissionObjectives.Length;++I)
    {
        if(!Battle.MapData.ActiveMission.MissionObjectives[I].bIsStrategyObjective &&
            !Battle.MapData.ActiveMission.MissionObjectives[I].bIsTacticalObjective) continue;
        ++Report.Tasks;
        if(Battle.MapData.ActiveMission.MissionObjectives[I].bCompleted) ++Report.Completed;
    }
    War.Debrief=Report;
}

function bool Collect(XComGameState_BattleData Battle,out GRWarState.GRRegion Front, GRWarState War, out int Hurt, out int Earned)
{
    local GRSlot Slot;
    local XComGameState_Unit Unit;
    local GRWarState.GRMember Member;
    local int i, Kills;
    local array<int> Seen;

    if ((!bBound && !LegacyTurretOnly()) || ConflictId != Front.ConflictId || Front.LastIntervention == ConflictId ||
        SiteId != Front.Site.ObjectID || Slots.Length != (War.SchemaVersion==2 ? War.Ready(Front.Resistance.Id)+War.Ready(Front.Advent.Id) : Front.Resistance.Strength + Front.Advent.Strength))
        return false;

    // Validate the entire transfer before touching the strategic roster.
    foreach Slots(Slot)
    {
        if (Seen.Find(Slot.UnitRef.ObjectID) != INDEX_NONE ||
            War.MemberIndex(Slot.Member.Formation, Slot.Member.Serial) == INDEX_NONE ||
            XComGameState_Unit(`XCOMHISTORY.GetGameStateForObjectID(Slot.UnitRef.ObjectID)) == none)
            return false;
        Seen.AddItem(Slot.UnitRef.ObjectID);
    }

    if(War.SchemaVersion==2) Capture(War,Front,Battle);
    foreach Slots(Slot)
    {
        Unit = XComGameState_Unit(`XCOMHISTORY.GetGameStateForObjectID(Slot.UnitRef.ObjectID));
        i = War.MemberIndex(Slot.Member.Formation, Slot.Member.Serial);
        Kills = Unit.GetNumKills();
        if (Slot.bAlly)
            Front.Resistance.Experience += Kills;
        else
            Front.Advent.Experience += Kills;
        if (Unit.IsDead())
        {
            if (Slot.bAlly)
                class'GRWarRules'.static.LoseMember(Front.Resistance);
            else
                class'GRWarRules'.static.LoseMember(Front.Advent);
            if(War.SchemaVersion==2) War.Memorial(War.Roster[i],ConflictId);
            War.Roster.Remove(i, 1);
            continue;
        }

        Member = War.Roster[i];
        Member.Wounds = Max(0, int(Unit.GetMaxStat(eStat_HP) - Unit.GetCurrentStat(eStat_HP)));
        if(War.SchemaVersion==2 && Member.Wounds>0)
        {
            Member.Wounds=Member.Wounds<=2 ? 4 : (Member.Wounds<=4 ? 8 : 16);
            if(Slot.bAlly) ++Hurt;
        }
        if(Slot.bAlly) Earned+=1+Kills;
        Member.Experience += 1 + Kills;
        if (Slot.bAlly)
        {
            Member.Appearance = Unit.kAppearance;
            Member.FirstName = Unit.GetFirstName();
            Member.LastName = Unit.GetLastName();
            Member.bIdentified = true;
        }
        War.Roster[i] = Member;
    }
    ++Front.Resistance.Experience;
    ++Front.Advent.Experience;
    return true;
}

// The XP event supplies the mutable cleanup transaction, before EndTacticalPlay.
// No nested submission and no second award from strategy mission delegates.
static function Settle(XComGameState Pending)
{
    local int Hurt, Earned;
    local XComGameStateHistory History;
    local XComGameState Archive;
    local GRDeployment Deployment;
    local GRWarState War;
    local XComGameState_BattleData Battle;
    local GRWarState.GRRegion Front;
    local int i;

    History = `XCOMHISTORY;
    Deployment = GRDeployment(History.GetSingleGameStateObjectForClass(class'GRDeployment', true));
    Battle = XComGameState_BattleData(History.GetSingleGameStateObjectForClass(class'XComGameState_BattleData', true));
    if (Battle == none)
        return;
    if (Deployment == none)
    {
        if (GRMissionSite(History.GetGameStateForObjectID(Battle.m_iMissionID)) != none)
            CHReleaseLog("MARVIN_GR_REJECTED missing deployment " $ Battle.m_iMissionID, 'MarvinGlobalResistance');
        return;
    }
    CHReleaseLog("MARVIN_GR_SETTLE " $ Deployment.ConflictId @ Deployment.SiteId @ Battle.m_iMissionID @ int(Deployment.bBound) @ Deployment.Slots.Length, 'MarvinGlobalResistance');
    if (!Deployment.OwnsBattle(Battle))
        return;

    War = GRWarState(History.GetSingleGameStateObjectForClass(class'GRWarState', true));
    if (War == none)
    {
        // The first native build saved only GRDeployment in tactical.
        // Look up that save's pre-mission object exactly as WotC does on return.
        Archive = History.GetGameStateFromHistory(History.FindStartStateIndex() - 1, eReturnType_Copy, false);
        if (Archive != none)
        {
            foreach Archive.IterateByClassType(class'GRWarState', War)
                break;
        }
    }
    if (War == none)
    {
        CHReleaseLog("MARVIN_GR_REJECTED missing strategy", 'MarvinGlobalResistance');
        return;
    }
    if (Pending.GetGameStateForObjectID(War.ObjectID)!=none)
        War=GRWarState(Pending.GetGameStateForObjectID(War.ObjectID));
    else
        War=GRWarState(Pending.ModifyStateObject(class'GRWarState', War.ObjectID));
    if (War == none)
    {
        CHReleaseLog("MARVIN_GR_REJECTED missing mutable war", 'MarvinGlobalResistance');
        return;
    }
    i = War.Regions.Find('ConflictId', Deployment.ConflictId);
    if (i == INDEX_NONE || War.Regions[i].LastIntervention == Deployment.ConflictId)
        return;
    Front = War.Regions[i];
    if (!Deployment.Collect(Battle,Front, War, Hurt, Earned))
    {
        CHReleaseLog("MARVIN_GR_REJECTED " $ Deployment.ConflictId @ Front.Site.ObjectID @ Front.Resistance.Strength @ Front.Advent.Strength, 'MarvinGlobalResistance');
        return;
    }
    if(War.SchemaVersion==2)
        class'GRFronts'.static.Intervention(War,i,Front,Battle.bMissionAborted ? 0 : (Battle.bLocalPlayerWon ? 1 : -1),Hurt,Earned);
    else class'GRWarRules'.static.FinishIntervention(Front, War.Step);
    War.Regions[i] = Front;
    CHReleaseLog("MARVIN_GR_RETURN " $ Deployment.ConflictId @ int(Battle.bMissionAborted) @ int(Battle.bLocalPlayerWon) @ Front.Resistance.Strength @ Front.Advent.Strength @ Front.ConflictId, 'MarvinGlobalResistance');
}
