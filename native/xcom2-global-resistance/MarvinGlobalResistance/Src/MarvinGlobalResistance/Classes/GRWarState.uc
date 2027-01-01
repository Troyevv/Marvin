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
    var bool Unavailable;
};

var array<GRMember> Roster;

// The original region and member layouts remain intact for in-flight v1 saves.
// Line formations stay in Regions. Each reserve rotates as an entire record.
struct GRWing
{
    var GRFormation Reserve;
    var int LastRotation;
    var int ReplaceLine;
    var int ReplaceReserve;
    var int LineCredit;
    var int ReserveCredit;
};

struct GRSector
{
    var GRWing Militia;
    var GRWing Garrison;
    var int Seed;
    var int IntelStep;
    var int ReportControl;
    var int ReportR;
    var int ReportA;
    var bool ReportBattle;
    var int StartR;
    var int StartA;
    var int DisruptedUntil;
    var int SupportedUntil;
    var int Victories;
    var int Defeats;
    var int DeadR;
    var int DeadA;
    var int LastAttacker;
};

struct GREntry
{
    var int AtStep;
    var int RegionIndex;
    var int Battle;
    var int UnitR;
    var int UnitA;
    var int Outcome;
    var int LostR;
    var int LostA;
    var int Change;
    var int Control;
    var int Kind;
    var int Wounded;
    var int Earned;
    var int Saved;
};

// Single committed intervention snapshot. Zero Battle means pre-A6 or absent.
// Historical rows and the save version are unchanged.
struct GRDebriefData
{
    var int Battle, SiteId;
    var int BeforeR, BeforeA, ReadyR, ReadyA, FitR, FitA;
    var int BySquad, ByMilitia, Tasks, Completed;
    var int InitialEdge, FinalEdge, SupportFrom, SupportTo;
    var bool bContinues;
    var int Victor;
};

struct GRMemorial
{
    var int Formation;
    var int Serial;
    var int Battle;
    var int AtStep;
    var int XP;
    var string Soldier;
};

struct GRDay
{
    var int Signal;
    var bool Observed;
    var int DeadR;
    var int DeadA;
    var int Wins;
    var int Defeats;
};

struct GRProfile
{
    var int Capacity;
    var int Initial;
    var int Minimum;
    var int Cooldown;
    var int Rounds;
    var int ControlDelta;
    var int MaxBattles;
    var int MaxSites;
    var int Fatality;
    var int Bonus;
    var int Penalty;
    var int ReformSteps;
};

// Additive A7 data, keyed by the stable sector index. Never resize or
// reconstruct the saved region, roster, day or journal records.
struct GRDistrict
{
    var int PressureUntil, PressureKind, PressurePct;
    var int LastExpired, NextIntel, HeldSteps;
    var int ContactSaved;
    var int HoldKind, SupportKind;
};
var array<GRDistrict> Districts;
var int IntelReady, ReportRegion, ReportBattle, ReportUntil;
var int FailedRate, EvacuatedRate;

var GRProfile Rules;
var array<GRSector> Sectors;
var array<GREntry> Journal;
var array<GRMemorial> Fallen;
var array<GRDay> Days;
var int NextFormation;
var int Revision;
var int Dominant, Candidate, Held, Below;
var int DayLossR, DayLossA, DayWins, DayDefeats;
var int LastOperationBattle, LastOperationSite, LastOperationSeed;
var int LastResultId;
var GREntry LastResult;
var GRDebriefData Debrief;
var int MigrationStep;

// Opt in at native campaign creation only. Absent (false) in pre-A5 saves.
var bool bOccupiedStart;
var int CellSize, CellReserve, OpeningControl;

function GRDistrict District(int I)
{
    local GRDistrict Empty;
    if(I<0 || I>=Districts.Length) return Empty;
    return Districts[I];
}

function EnsureDistricts()
{
    if(Districts.Length<Sectors.Length) Districts.Length=Sectors.Length;
}

function LogEntry(GREntry Entry)
{
    Entry.AtStep = Step;
    if (Journal.Length >= 512) Journal.Remove(0, Journal.Length - 511);
    Journal.AddItem(Entry);
}

function Memorial(GRMember M, int Battle)
{
    local GRMemorial Entry;
    Entry.Formation=M.Formation;
    Entry.Serial=M.Serial;
    Entry.XP=M.Experience;
    Entry.AtStep=Step;
    Entry.Battle=Battle;
    Entry.Soldier=M.FirstName @ M.LastName;
    if (Fallen.Length >= 384) Fallen.Remove(0, Fallen.Length-383);
    Fallen.AddItem(Entry);
}

function int Ready(int Id, optional out int TotalXP)
{
    local int I, N;
    TotalXP=0;
    for (I=0; I<Roster.Length; ++I)
    {
        if (Roster[I].Formation != Id || Roster[I].Wounds != 0) continue;
        TotalXP += Roster[I].Experience;
        ++N;
    }
    return N;
}

function int FindSector(int RegionId)
{
    local int I;
    for(I=0; I<Regions.Length; ++I)
        if(Regions[I].WorldRegion.ObjectID == RegionId) return I;
    return INDEX_NONE;
}

function bool Contact(int Index)
{
    local XComGameState_WorldRegion Region;
    if(Index<0 || Index>=Regions.Length) return false;
    Region=XComGameState_WorldRegion(`XCOMHISTORY.GetGameStateForObjectID(Regions[Index].WorldRegion.ObjectID));
    return Region!=none && Region.HaveMadeContact();
}

function int SampleDays(out int Sum)
{
    local int I,N;
    Sum=0;
    for(I=Max(0,Days.Length-7); I<Days.Length; ++I)
    {
        if(!Days[I].Observed) continue;
        ++N;
        Sum+=Days[I].Signal;
    }
    return N;
}

function int Rate()
{
    local int Sum;
    if(SampleDays(Sum)<5) return 0;
    return (Sum * (Sum>=0 ? Rules.Bonus : Rules.Penalty)) / 7000;
}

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
