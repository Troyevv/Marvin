class GRWarState extends XComGameState_BaseObject;

struct GRFormation
{
    var int Id;
    var int Strength;
    var int Experience;
    var int Losses;
    var int Recruits;
};

struct GRRegion
{
    var StateObjectReference WorldRegion;
    var name RegionTemplate;
    var int Control;
    var GRFormation Resistance;
    var GRFormation Advent;
    var int ConflictId;
    var int CombatRound;
    var int Advantage;
    var bool bResistanceInitiated;
    var int EligibleStep;
    var int LastConflictId;
    var int LastWinner;
    var StateObjectReference Site;
    var int LastIntervention;
};

var int SchemaVersion;
var string CampaignKey;
var TDateTime NextStepTime;
var int Step;
var int RandomState;
var int NextConflictId;
var array<GRRegion> Regions;

// A stable key is (formation, serial). No tactical ObjectID survives the transfer.
struct GRMember
{
    var int Formation;
    var int Serial;
    var int Experience;
    var int Wounds;
    var bool bIdentified;
    var TAppearance Appearance;
    var string FirstName;
    var string LastName;
};

var array<GRMember> Roster;

function int MemberIndex(int Formation, int Serial)
{
    local int i;

    for (i = 0; i < Roster.Length; ++i)
        if (Roster[i].Formation == Formation && Roster[i].Serial == Serial)
            return i;
    return INDEX_NONE;
}

// Bootstrap an earlier strategy save once. Autonomous casualties remove the
// last living slots. A replacement always gets a new serial, never a dead ID.
function SyncForce(GRFormation Force, bool bFought, bool bRecover)
{
    local int i, Count;
    local GRMember Member;

    for (i = 0; i < Roster.Length; ++i)
    {
        if (Roster[i].Formation != Force.Id)
            continue;
        if (Count >= Force.Strength)
        {
            Roster.Remove(i, 1);
            --i;
            continue;
        }
        if (bFought)
            ++Roster[i].Experience;
        if (bRecover && Roster[i].Wounds > 0)
            --Roster[i].Wounds;
        ++Count;
    }
    while (Count < Force.Strength)
    {
        Member.Formation = Force.Id;
        Member.Serial = Force.Losses + Count + 1;
        Roster.AddItem(Member);
        ++Count;
    }
}

function SyncRoster()
{
    local int i;

    for (i = 0; i < Regions.Length; ++i)
    {
        SyncForce(Regions[i].Resistance, false, false);
        SyncForce(Regions[i].Advent, false, false);
    }
}
