class GRWarRules extends Object dependson(GRWarState);

const MaxStrength = 12;
const ReserveStrength = 10;
const RoundsPerConflict = 4;
const MagneticBonus = 3;

static function GRWarState.GRRegion CreateRegion(StateObjectReference RegionRef, name TemplateName, int Slot)
{
    local GRWarState.GRRegion Region;

    Region.WorldRegion = RegionRef;
    Region.RegionTemplate = TemplateName;
    Region.Resistance.Id = Slot * 2 + 1;
    Region.Advent.Id = Slot * 2 + 2;
    Region.Resistance.Strength = 10;
    Region.Advent.Strength = 10;
    Region.Control = 15 - Slot * 30;
    Region.EligibleStep = 1 + Slot;

    return Region;
}

static function int Roll(out int Seed, int Bound)
{
    // Seed and multiplication stay inside signed UnrealScript int.
    Seed = (Seed * 25173 + 13849) % 65536;
    return (Seed / 256) % Bound;
}

static function int Power(GRWarState.GRFormation Formation, bool bMagnetic)
{
    if (Formation.Strength <= 0)
        return 0;

    return Formation.Strength + Min(Formation.Experience / 4, 3) + (bMagnetic ? MagneticBonus : 0);
}

static function name ResistanceWeapon(bool bMagnetic)
{
    return bMagnetic ? 'MilitiaRifle_MG' : 'MilitiaRifle_CV';
}

static function Recover(out GRWarState.GRFormation Formation)
{
    if (Formation.Strength < MaxStrength)
    {
        ++Formation.Strength;
        ++Formation.Recruits;
    }
}

static function LoseMember(out GRWarState.GRFormation Formation)
{
    if (Formation.Strength > 0)
    {
        --Formation.Strength;
        ++Formation.Losses;
    }
}

static function CompleteConflict(out GRWarState.GRRegion Region, int Winner, int Step)
{
    Region.LastConflictId = Region.ConflictId;
    Region.LastWinner = Winner;
    Region.Control = Clamp(Region.Control + Winner * 20, -100, 100);
    Region.EligibleStep = Step + 4;
    Region.ConflictId = 0;
    Region.CombatRound = 0;
    Region.Advantage = 0;
    Region.bResistanceInitiated = false;
}

static function Advance(out GRWarState.GRRegion Region, int Step, bool bMagnetic, out int RandomState, out int NextConflictId)
{
    local int Margin, Winner;

    if (Region.ConflictId == 0)
    {
        // Restore a depleted formation faster during its downtime. Above
        // reserve strength, replacing losses takes longer for either side.
        if (Region.Resistance.Strength < ReserveStrength || Step % 2 == 0)
            Recover(Region.Resistance);
        if (Region.Advent.Strength < ReserveStrength || Step % 2 == 0)
            Recover(Region.Advent);

        if (Step < Region.EligibleStep || Region.Resistance.Strength < 4 || Region.Advent.Strength < 4)
            return;

        Region.bResistanceInitiated = Region.Control <= 0;
        Region.ConflictId = NextConflictId;
        ++NextConflictId;
        return;
    }

    Margin = Power(Region.Resistance, bMagnetic) - Power(Region.Advent, false);
    Margin += Roll(RandomState, 11) - 5;
    Margin += Region.bResistanceInitiated ? 1 : -1;
    Region.Advantage += Clamp(Margin, -6, 6);
    ++Region.CombatRound;

    if (Margin >= 0)
        LoseMember(Region.Advent);
    if (Margin <= 0)
        LoseMember(Region.Resistance);

    ++Region.Resistance.Experience;
    ++Region.Advent.Experience;

    if (Region.CombatRound < RoundsPerConflict && Region.Resistance.Strength > 0 && Region.Advent.Strength > 0)
        return;

    if (Region.Resistance.Strength != Region.Advent.Strength &&
        (Region.Resistance.Strength == 0 || Region.Advent.Strength == 0))
        Winner = Region.Resistance.Strength > 0 ? 1 : -1;
    else if (Region.Advantage != 0)
        Winner = Region.Advantage > 0 ? 1 : -1;

    CompleteConflict(Region, Winner, Step);
}

static function Tick(GRWarState War, bool bMagnetic)
{
    local int i;
    local GRWarState.GRRegion Region;

    War.SyncRoster();
    ++War.Step;
    for (i = 0; i < War.Regions.Length; ++i)
    {
        Region = War.Regions[i];
        Advance(Region, War.Step, bMagnetic, War.RandomState, War.NextConflictId);
        War.SyncForce(Region.Resistance, War.Regions[i].ConflictId > 0, War.Regions[i].ConflictId == 0);
        War.SyncForce(Region.Advent, War.Regions[i].ConflictId > 0, War.Regions[i].ConflictId == 0);
        War.Regions[i] = Region;
    }
}

static function FinishIntervention(out GRWarState.GRRegion Front, int Step)
{
    Front.LastIntervention = Front.ConflictId;
    Front.Site.ObjectID = 0;
    // Evacuating the squad or losing crates says nothing about which
    // formation controls the field. Survivors keep fighting on the next tick.
    if (Front.Advent.Strength == 0 || Front.Resistance.Strength == 0)
        CompleteConflict(Front, Clamp(Front.Resistance.Strength - Front.Advent.Strength, -1, 1), Step);
}
