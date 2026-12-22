class GRMissionSite extends XComGameState_MissionSite dependson(GRWarState);

var int ConflictId;
var int ResistanceCount;
var int AdventCount;
var bool bMagnetic;
var bool MilitiaAttacks;
var int WeaponLevel, ArmorLevel, EnemyLevel;

static function SyncSites(XComGameState Pending, GRWarState War)
{
    local XComGameState_WorldRegion World;
    local X2StrategyElementTemplateManager Manager;
    local X2MissionSourceTemplate MissionSource;
    local X2RewardTemplate Reward;
    local array<XComGameState_Reward> EmptyRewards;
    local GRMissionSite Site;
    local GRWarState.GRRegion Front;
    local int i, Visible;
    local bool Allowed, Blocked;

    Blocked=class'GRFronts'.static.Locked();

    // Reserve capacity for live map markers before adding new ones.
    for(i=0;i<War.Regions.Length;++i)
    {
        Front=War.Regions[i];
        if(Front.Site.ObjectID==0) continue;
        Site=GRMissionSite(`XCOMHISTORY.GetGameStateForObjectID(Front.Site.ObjectID));
        if(Site!=none && Site.ConflictId==Front.ConflictId && Front.ConflictId>0) ++Visible;
    }
    Manager = class'X2StrategyElementTemplateManager'.static.GetStrategyElementTemplateManager();
    MissionSource = X2MissionSourceTemplate(Manager.FindStrategyElementTemplate('GRIntervention'));
    Reward = X2RewardTemplate(Manager.FindStrategyElementTemplate('Reward_None'));
    for (i = 0; i < War.Regions.Length; ++i)
    {
        Front = War.Regions[i];
        Site = GRMissionSite(`XCOMHISTORY.GetGameStateForObjectID(Front.Site.ObjectID));
        Allowed=!Blocked && War.Contact(i) && Front.ConflictId>0 &&
            Front.LastIntervention!=Front.ConflictId && War.Ready(Front.Resistance.Id)>0 &&
            War.Ready(Front.Advent.Id)>0;
        if (Site != none && (Site.ConflictId != Front.ConflictId || !Allowed))
        {
            Site = GRMissionSite(Pending.ModifyStateObject(class'GRMissionSite', Site.ObjectID));
            // Flight completion dereferences SelectedDestination. Keep the
            // expired target alive until the Skyranger has turned around.
            if (`XCOMHQ.SelectedDestination.ObjectID == Site.ObjectID)
            {
                Site.Available = false;
                continue;
            }
            Site.RemoveEntity(Pending);
            Site = none;
        }
        if (Site == none)
        {
            War.Regions[i].Site.ObjectID = 0;
            if (!Allowed || Visible>=War.Rules.MaxSites) continue;
            ++Visible;
            World = XComGameState_WorldRegion(`XCOMHISTORY.GetGameStateForObjectID(Front.WorldRegion.ObjectID));
            EmptyRewards.Length = 0;
            EmptyRewards.AddItem(Reward.CreateInstanceFromTemplate(Pending));
            Site = GRMissionSite(Pending.CreateNewStateObject(class'GRMissionSite'));
            Site.ConflictId = Front.ConflictId;
            Site.ManualDifficultySetting = 2;
            Site.bForceNoSitRep = true;
            Site.BuildMission(MissionSource, World.GetRandom2DLocationInRegion(), Front.WorldRegion, EmptyRewards);
            Site.GeneratedMission.Mission.MissionSchedules.Length = 0;
            Site.GeneratedMission.Mission.MissionSchedules.AddItem('GRContact');
            War.Regions[i].Site = Site.GetReference();
            CHReleaseLog("MARVIN_GR_SITE " $ Site.ObjectID @ Front.ConflictId @ Site.GeneratedMission.Mission.sType, 'MarvinGlobalResistance');
        }
        else
            Site = GRMissionSite(Pending.ModifyStateObject(class'GRMissionSite', Site.ObjectID));
        Site.Available=true;
        Site.Refresh(Front,War);
    }
}

function Refresh(GRWarState.GRRegion Front, GRWarState War)
{
    MilitiaAttacks = Front.bResistanceInitiated;
    ResistanceCount = War.Ready(Front.Resistance.Id);
    AdventCount = War.Ready(Front.Advent.Id);
    WeaponLevel = class'GRFronts'.static.WeaponTier();
    ArmorLevel = class'GRFronts'.static.ArmorTier();
    EnemyLevel = class'GRFronts'.static.EnemyTier();
    bMagnetic = WeaponLevel>0;
    SelectedMissionData.SelectedMissionScheduleName = '';
    UpdateSelectedMissionData();
}

// Keep the stock schedule selector and spawn manager. Trim the six
// preplaced groups to the exact remaining strength before map generation.
function bool CacheSelectedMissionData(int ForceLevel, int AlertLevel)
{
    local int i, j, Count, RemainingR, RemainingA, Pods;
    local bool bAlly;
    local X2SelectedEncounterData Entry;

    if (!super.CacheSelectedMissionData(ForceLevel, AlertLevel))
        return false;

    RemainingR = ResistanceCount;
    RemainingA = AdventCount;
    for (i = SelectedMissionData.SelectedEncounters.Length - 1; i >= 0; --i)
    {
        Entry = SelectedMissionData.SelectedEncounters[i];
        bAlly = Entry.SelectedEncounterName == 'GRMilitia';
        Pods = i / 2 + 1;
        Count = (bAlly ? RemainingR : RemainingA) / Pods;
        if (bAlly)
            RemainingR -= Count;
        else
            RemainingA -= Count;
        if (Count == 0)
        {
            SelectedMissionData.SelectedEncounters.Remove(i, 1);
            continue;
        }
        // Keep the three lanes and the stock spawn search. Bring the attacker
        // towards the defender's line, without moving the XCOM insertion.
        if (bAlly == MilitiaAttacks)
            Entry.EncounterSpawnInfo.EncounterZoneOffsetAlongLOP += bAlly ? -3.0 : 3.0;
        Entry.EncounterSpawnInfo.MaxGroupSize = Count;
        Entry.EncounterSpawnInfo.SelectedCharacterTemplateNames.Length = Count;
        for (j = 0; j < Count; ++j)
            Entry.EncounterSpawnInfo.SelectedCharacterTemplateNames[j] =
                bAlly ? class'GRCombat'.static.Fighter(WeaponLevel) :
                (EnemyLevel==2 ? 'AdvTrooperM3' : (EnemyLevel==1 ? 'AdvTrooperM2' : 'AdvTrooperM1'));
        SelectedMissionData.SelectedEncounters[i] = Entry;
    }
    return true;
}

function bool IsLive()
{
    local GRWarState War;
    local int i;

    War = class'X2DownloadableContentInfo_MarvinGlobalResistance'.static.FindWar();
    if (War == none || bRemoved || !Available || ConflictId == 0)
        return false;
    i = War.Regions.Find('ConflictId', ConflictId);
    return i != INDEX_NONE && War.SchemaVersion==2 && War.Contact(i) && !class'GRFronts'.static.Locked() &&
        War.Ready(War.Regions[i].Resistance.Id)>0 && War.Ready(War.Regions[i].Advent.Id)>0 && War.Regions[i].Site.ObjectID == ObjectID &&
        War.Regions[i].LastIntervention != ConflictId;
}

function string GetMissionTypeString()
{
    return GetMissionSource().MissionPinLabel;
}

// Direct map interactions come through DisplaySelectionPrompt. The Highlander
// listener also covers HQ shortcuts that call OnMissionSelected themselves.
function MissionSelected()
{
    class'UIMission_GRIntervention'.static.Present(self);
}

function DestinationReached()
{
    if (!IsLive())
    {
        CHReleaseLog("MARVIN_GR_EXPIRED " $ ConflictId, 'MarvinGlobalResistance');
        BeginInteraction();
        CancelMission();
        return;
    }
    super.DestinationReached();
}

function ConfirmMission()
{
    local GRWarState War;
    local XComGameState Pending;
    local GRMissionSite Current;

    if (!IsLive())
    {
        CancelMission();
        return;
    }
    War = class'X2DownloadableContentInfo_MarvinGlobalResistance'.static.FindWar();
    Pending = class'XComGameStateContext_ChangeContainer'.static.CreateChangeState("GR: arrival roster");
    Current = GRMissionSite(Pending.ModifyStateObject(class'GRMissionSite', ObjectID));
    Current.Refresh(War.Regions[War.Regions.Find('ConflictId', ConflictId)],War);
    `GAMERULES.SubmitGameState(Pending);
    super.ConfirmMission();
}

// The mission strip and controller tooltips distinguish both directions
// even when the rotating globe has hidden a region label.
simulated function int FrontDirection()
{
    local GRWarState War;
    local int I;
    War=class'X2DownloadableContentInfo_MarvinGlobalResistance'.static.FindWar();
    if(War==none || ConflictId<=0) return 0;
    I=War.Regions.Find('ConflictId',ConflictId);
    if(I<0 || !War.Contact(I)) return 0;
    return War.Regions[I].bResistanceInitiated ? 1 : -1;
}

function string GetUIButtonIcon()
{
    local int DirectionGR;
    local string PathGR;
    DirectionGR=FrontDirection();
    if(DirectionGR==0) return super.GetUIButtonIcon();
    PathGR=DirectionGR>0 ? class'UIUtilities_Image'.const.MissionIcon_GOPS : "img:///UILibrary_StrategyImages.X2StrategyMap.MissionIcon_Retaliation";
    TriggerOverrideMissionSiteIconImage(PathGR);
    return PathGR;
}

simulated function string GetUIButtonTooltipTitle()
{
    local int DirectionGR;
    DirectionGR=FrontDirection();
    if(DirectionGR==0) return super.GetUIButtonTooltipTitle();
    return DirectionGR>0 ? class'UIMission_GRIntervention'.default.Offensive : class'UIMission_GRIntervention'.default.Defensive;
}
