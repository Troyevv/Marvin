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
    local XComGameState_GameTime ClockState;
    ClockState = XComGameState_GameTime(`XCOMHISTORY.GetSingleGameStateObjectForClass(class'XComGameState_GameTime',true));
    CHReleaseLog("S1-04" @ Phase @ SiteID @ RegionID @ BattleID @ Seed @
        int(Returned) @ int(Matched) @ int(Projected) @ FacilityDoom,'GRS1Facility');
    if (Projected && ClockState != none)
    {
        CHReleaseLog("S1-04 clock" @ ClockState.CurrentTime.m_iYear @ ClockState.CurrentTime.m_iMonth @
            ClockState.CurrentTime.m_iDay @ ClockState.CurrentTime.m_fTime @
            class'X2StrategyGameRulesetDataStructures'.static.DifferenceInSeconds(`STRATEGYRULES.GameTime,ClockState.CurrentTime) @
            class'X2StrategyGameRulesetDataStructures'.static.DifferenceInSeconds(ClockState.CurrentTime,Effective) @
            class'X2StrategyGameRulesetDataStructures'.static.DifferenceInSeconds(Expires,Effective),'GRS1Facility');
        CHReleaseLog("S1-04 local / expiry / neighbor" @ ReadyAt(RegionID,ClockState.CurrentTime) @
            ReadyAt(RegionID,Expires) @ ReadyAt(RegionID+1,ClockState.CurrentTime) @
            Expires.m_iYear @ Expires.m_iMonth @ Expires.m_iDay @ Expires.m_fTime,'GRS1Facility');
    }
}
