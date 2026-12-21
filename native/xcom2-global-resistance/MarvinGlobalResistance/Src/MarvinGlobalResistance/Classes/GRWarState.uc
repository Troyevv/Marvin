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
};

var int SchemaVersion;
var string CampaignKey;
var TDateTime NextStepTime;
var int Step;
var int RandomState;
var int NextConflictId;
var array<GRRegion> Regions;
