class GRS1Trip extends XComGameState_BaseObject;

// One diagnostic attempt per isolated checkpoint. No production state.
var string Campaign;
var int SiteID, RegionID, BattleID, Seed, FacilityDoom;
var bool Returned, Matched, Projected;
var TDateTime Effective, Expires;

// Pure projection. There are deliberately no formation or campaign writes.
function int ReadyAt(int Region, TDateTime When)
{
    if (!Projected || Region != RegionID ||
        class'X2StrategyGameRulesetDataStructures'.static.LessThan(When,Effective) ||
        !class'X2StrategyGameRulesetDataStructures'.static.LessThan(When,Expires)) return 8;
    return 6;
}

static function GRS1Trip Current()
{
    return GRS1Trip(`XCOMHISTORY.GetSingleGameStateObjectForClass(class'GRS1Trip',true));
}

static function string CampaignKey()
{
    local XComGameState_CampaignSettings Settings;
    Settings = XComGameState_CampaignSettings(`XCOMHISTORY.GetSingleGameStateObjectForClass(
        class'XComGameState_CampaignSettings',true));
    if (Settings == none) return "";
    return Settings.StartTime;
}

function bool Matches(XComGameState_BattleData B)
{
    return B != none && B.ObjectID == BattleID && B.m_iMissionID == SiteID &&
        B.iLevelSeed == Seed && Campaign != "" && Campaign == CampaignKey();
}

function bool GoalWon(XComGameState_BattleData B)
{
    local int I;
    if (!Matches(B) || !B.bLocalPlayerWon || B.MapData.ActiveMission.sType != "Sabotage")
        return false;
    for (I=0; I<B.MapData.ActiveMission.MissionObjectives.Length; I++)
    {
        if (B.MapData.ActiveMission.MissionObjectives[I].ObjectiveName == 'DestroyFacility')
            return B.MapData.ActiveMission.MissionObjectives[I].bIsStrategyObjective &&
                   B.MapData.ActiveMission.MissionObjectives[I].bCompleted;
    }
    return false;
}

function Trace(string Phase)
{
    CHReleaseLog("S1-04" @ Phase @ SiteID @ RegionID @ BattleID @ Seed @
        int(Returned) @ int(Matched) @ int(Projected) @ FacilityDoom,'GRS1Facility');
    if (Projected)
        CHReleaseLog("S1-04 local now / at expiry" @ ReadyAt(RegionID,`STRATEGYRULES.GameTime) @
            ReadyAt(RegionID,Expires) @
            class'X2StrategyGameRulesetDataStructures'.static.GetDateString(Expires) @
            class'X2StrategyGameRulesetDataStructures'.static.GetTimeString(Expires),'GRS1Facility');
}
