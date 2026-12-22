class GRFronts extends Object config(MarvinGlobalResistance) dependson(GRWarState);

var config int CellStrength, UndergroundReserve, OccupationControl;
var config int FormationCapacity, StartingStrength, MinReady, RegionCooldownSteps;
var config int RoundsPerConflict, ControlDelta, MaxActiveConflicts, MaxVisibleSites;
var config int FatalityPercent, SupplyBonusPct, SupplyPenaltyPct, ReformDelaySteps;

static function Pin(GRWarState W)
{
    W.Rules.Capacity=Clamp(default.FormationCapacity,8,12);
    W.Rules.Initial=Clamp(default.StartingStrength,4,W.Rules.Capacity);
    W.Rules.Minimum=Clamp(default.MinReady,3,W.Rules.Initial);
    if (W.bOccupiedStart)
    {
        W.CellSize = Clamp(default.CellStrength, 3, W.Rules.Initial - 1);
        W.CellReserve = Clamp(default.UndergroundReserve, 1, W.CellSize);
        W.OpeningControl = Clamp(default.OccupationControl, -100, -25);
        W.Rules.Minimum = Min(W.CellSize, W.Rules.Minimum);
    }
    W.Rules.Cooldown=Clamp(default.RegionCooldownSteps,4,32);
    W.Rules.Rounds=Clamp(default.RoundsPerConflict,2,6);
    W.Rules.ControlDelta=Clamp(default.ControlDelta,5,30);
    W.Rules.MaxBattles=Clamp(default.MaxActiveConflicts,1,16);
    W.Rules.MaxSites=Clamp(default.MaxVisibleSites,0,3);
    W.Rules.Fatality=Clamp(default.FatalityPercent,15,60);
    W.Rules.Bonus=Clamp(default.SupplyBonusPct,0,35);
    W.Rules.Penalty=Clamp(default.SupplyPenaltyPct,0,35);
    W.Rules.ReformSteps=Clamp(default.ReformDelaySteps,8,40);
}

static function int WeaponTier(optional TDateTime AsOf)
{
    if(Researched('PlasmaRifle',AsOf)) return 2;
    return Researched('MagnetizedWeapons',AsOf) ? 1 : 0;
}

static function int ArmorTier(optional TDateTime AsOf)
{
    if(Researched('PoweredArmor',AsOf)) return 2;
    return Researched('PlatedArmor',AsOf) ? 1 : 0;
}

static function bool Researched(name Key,TDateTime AsOf)
{
    local StateObjectReference Ref;
    local XComGameState_Tech Tech;
    if(`XCOMHQ==none || !`XCOMHQ.IsTechResearched(Key)) return false;
    if(AsOf.m_iYear==0) return true;
    foreach `XCOMHQ.TechsResearched(Ref)
    {
        Tech=XComGameState_Tech(`XCOMHISTORY.GetGameStateForObjectID(Ref.ObjectID));
        if(Tech!=none && Tech.GetMyTemplateName()==Key)
            return !class'X2StrategyGameRulesetDataStructures'.static.LessThan(AsOf,Tech.CompletionTime);
    }
    return false;
}

static function int ForceLevel()
{
    local XComGameState_HeadquartersAlien A;
    A=XComGameState_HeadquartersAlien(`XCOMHISTORY.GetSingleGameStateObjectForClass(class'XComGameState_HeadquartersAlien',true));
    return A==none ? 1 : A.GetForceLevel();
}

static function int EnemyTier()
{
    local int Level;
    Level=ForceLevel();
    return Level>=13 ? 2 : (Level>=7 ? 1 : 0);
}

static function bool Locked()
{
    local XComGameState_HeadquartersAlien A;
    A=XComGameState_HeadquartersAlien(`XCOMHISTORY.GetSingleGameStateObjectForClass(class'XComGameState_HeadquartersAlien',true));
    return A==none || A.bAcceleratingDoom || A.bAlienFullGameVictory || `XCOMHQ.bXComFullGameVictory;
}

static function Identify(out GRWarState.GRMember M,bool Ally)
{
    local array<string> Calls, Names;
    local int N;
    if(M.FirstName!="" || M.LastName!="") return;
    if(!Ally)
    {
        M.FirstName="ADVENT";
        M.LastName=string(M.Formation)$"-"$M.Serial;
        return;
    }
    Calls=SplitString("Ana|Ken|Alex|Luz|Uma|Jin|Vera|Omar|Sam|Ari|Kai|Ada|Noor|Ines|Tom|Ira","|");
    Names=SplitString("Cruz|Kim|Rao|Ali|Santos|Petrov|Tran|Kato|Neri|Shah|Park|Diaz|Adam|Wei|Costa|Silva|Chen|Roy|Amin","|");
    N=M.Formation*37+M.Serial;
    M.FirstName=Calls[N%Calls.Length];
    M.LastName=Names[(N/3+M.Serial*3)%Names.Length];
}

static function AddMember(GRWarState W,out GRWarState.GRFormation F,bool Ally)
{
    local GRWarState.GRMember M;
    M.Formation=F.Id;
    M.Serial=F.Losses+F.Strength+1;
    Identify(M,Ally);
    W.Roster.AddItem(M);
    ++F.Strength;
}

static function GRWarState.GRFormation NewForce(GRWarState W,bool Ally,int Count)
{
    local GRWarState.GRFormation F;
    F.Id=W.NextFormation;
    ++W.NextFormation;
    while(F.Strength<Count) AddMember(W,F,Ally);
    return F;
}

static function bool ValidFormation(GRWarState W,GRWarState.GRFormation F)
{
    local int N,I;
    if(F.Losses<0 || F.Strength<0) return false;
    for(I=0;I<W.Roster.Length;++I)
    {
        if(W.Roster[I].Formation!=F.Id) continue;
        if(W.Roster[I].Serial>F.Losses+F.Strength) return false;
        ++N;
    }
    return N==F.Strength;
}

static function CollectRegion(out array<int> Ids, XComGameState_WorldRegion World)
{
    local int I;
    if(World.bRemoved || World.GetMyTemplate()==none || World.LinkedRegions.Length==0) return;
    while(I<Ids.Length && Ids[I]<World.ObjectID) ++I;
    Ids.InsertItem(I,World.ObjectID);
}

// InstallNewCampaign can run with a pending strategy state (including tutorial).
// Never mix references from that state with the shell's or a previous campaign's history.
static function bool Bootstrap(GRWarState W,TDateTime Now, optional XComGameState StartState)
{
    local XComGameState_WorldRegion World;
    local XComGameState_HeadquartersXCom HQ;
    local array<int> Ids, Used;
    local GRWarState.GRRegion R;
    local GRWarState.GRSector S;
    local GRWarState.GRMember M;
    local int I,J,K,OldCount,Side,Highest;
    local bool Ally;
    if(W.CampaignKey=="" || W.SchemaVersion<1 || W.SchemaVersion>2 || W.Sectors.Length!=0) return false;
    if(StartState!=none)
    {
        foreach StartState.IterateByClassType(class'XComGameState_HeadquartersXCom',HQ) break;
        foreach StartState.IterateByClassType(class'XComGameState_WorldRegion',World)
            CollectRegion(Ids,World);
    }
    else
    {
        HQ=`XCOMHQ;
        foreach `XCOMHISTORY.IterateByClassType(class'XComGameState_WorldRegion',World)
            CollectRegion(Ids,World);
    }
    if(HQ==none || Ids.Find(HQ.StartingRegion.ObjectID)==INDEX_NONE) return false;
    OldCount=W.Regions.Length;
    if(Ids.Length==0 || OldCount>2 || Ids.Length>32) return false;
    if (OldCount > 0 || W.SchemaVersion != 2) W.bOccupiedStart = false;
    Pin(W);
    W.NextFormation=1;
    W.NextConflictId=Max(1,W.NextConflictId);
    for(I=0;I<OldCount;++I)
    {
        R=W.Regions[I];
        if(Ids.Find(R.WorldRegion.ObjectID)<0 || W.FindSector(R.WorldRegion.ObjectID)!=I ||
            Abs(R.Control)>100 || R.Resistance.Strength<0 || R.Advent.Strength<0 ||
            R.Resistance.Strength>12 || R.Advent.Strength>12) return false;
        W.Rules.Capacity=Max(W.Rules.Capacity,Max(R.Resistance.Strength,R.Advent.Strength));
        for(Side=0;Side<2;++Side)
        {
            K=Side==0 ? R.Resistance.Id : R.Advent.Id;
            if(K<=0 || Used.Find(K)>=0) return false;
            Used.AddItem(K);
            W.NextFormation=Max(W.NextFormation,K+1);
        }
        Highest=Max(R.LastIntervention,Max(R.LastConflictId,R.ConflictId));
        W.NextConflictId=Max(W.NextConflictId,Highest+1);
    }
    if(OldCount>0 && W.Roster.Length==0) W.SyncRoster();
    for(I=0;I<W.Roster.Length;++I)
    {
        M=W.Roster[I];
        J=Used.Find(M.Formation);
        if(J<0 || M.Serial<=0 || W.MemberIndex(M.Formation,M.Serial)!=I) return false;
        Ally=J%2==0;
        Identify(M,Ally);
        if(M.Wounds>0) M.Wounds=M.Wounds<=2 ? 4 : (M.Wounds<=4 ? 8 : 16);
        W.Roster[I]=M;
    }
    for(I=0;I<OldCount;++I)
    {
        R=W.Regions[I];
        if(!ValidFormation(W,R.Resistance) || !ValidFormation(W,R.Advent)) return false;
    }
    if(OldCount==0)
    {
        W.RandomState=HQ.StartingRegion.ObjectID%65536;
        W.NextStepTime=Now;
        class'X2StrategyGameRulesetDataStructures'.static.AddHours(W.NextStepTime,6);
    }
    foreach Ids(K)
    {
        if(W.FindSector(K)>=0) continue;
        if(StartState!=none) World=XComGameState_WorldRegion(StartState.GetGameStateForObjectID(K));
        else World=XComGameState_WorldRegion(`XCOMHISTORY.GetGameStateForObjectID(K));
        R=class'GRWarRules'.static.CreateRegion(World.GetReference(),World.GetMyTemplateName(),0);
        R.Resistance=NewForce(W,true,W.bOccupiedStart ? W.CellSize : W.Rules.Initial);
        R.Advent=NewForce(W,false,W.Rules.Initial);
        if (W.bOccupiedStart) R.Control = W.OpeningControl;
        else R.Control = K == HQ.StartingRegion.ObjectID ? 30 : (K%5-2)*15;
        R.EligibleStep=W.Step+1+W.Regions.Length%8;
        W.Regions.AddItem(R);
    }
    for(I=0;I<W.Regions.Length;++I)
    {
        R=W.Regions[I];
        S.Militia.Reserve=NewForce(W,true,W.bOccupiedStart ? W.CellReserve : W.Rules.Initial);
        S.Garrison.Reserve=NewForce(W,false,W.Rules.Initial);
        S.Seed=(W.RandomState+R.WorldRegion.ObjectID*397)%65536;
        S.StartR=R.Resistance.Strength;
        S.StartA=R.Advent.Strength;
        S.ReportControl=Clamp(R.Control/25,-1,1);
        S.ReportR=R.Resistance.Strength+S.Militia.Reserve.Strength;
        S.ReportA=R.Advent.Strength+S.Garrison.Reserve.Strength;
        S.ReportBattle=R.ConflictId>0;
        S.IntelStep=W.Step;
        W.Sectors.AddItem(S);
    }
    W.MigrationStep=W.Step;
    W.SchemaVersion=2;
    ++W.Revision;
    return true;
}

// A soft recruiting limit, never a roster trim. Progress accrues through
// local victories, research and support, with a slow independent floor.
static function int Muster(GRWarState W, GRWarState.GRRegion R, GRWarState.GRSector S, int Tech, int Liberated)
{
    local int Limit;
    if (!W.bOccupiedStart) return W.Rules.Capacity;
    Limit = W.CellSize + Min(2, W.Step / 40) + Tech + Min(2, S.Victories / 2);
    if (Liberated > 0) ++Limit;
    if (R.Control >= 25) ++Limit;
    if (Max(S.SupportedUntil,S.DisruptedUntil) > W.Step) ++Limit;
    return Clamp(Limit, W.Rules.Minimum, W.Rules.Capacity);
}

static function int LiberatedCount(GRWarState W)
{
    local int I, N;
    if (W.bOccupiedStart)
        for (I=0; I<W.Regions.Length; ++I)
            if (W.Regions[I].Control >= 25) ++N;
    return N;
}

static function Recover(GRWarState W,out GRWarState.GRFormation F,bool Ally,out int Credit,out int ReplaceAt,int Rate,int Limit)
{
    if(F.Strength==0)
    {
        if(ReplaceAt==0) ReplaceAt=W.Step+W.Rules.ReformSteps;
        if(W.Step>=ReplaceAt)
        {
            F=NewForce(W,Ally,W.Rules.Minimum);
            ReplaceAt=0;
        }
        Credit=0;
        return;
    }
    if(F.Strength>=Limit)
    {
        Credit=0;
        return;
    }
    Credit+=Rate;
    if(Credit>=600)
    {
        Credit-=600;
        AddMember(W,F,Ally);
        ++F.Recruits;
    }
}

static function Rotate(GRWarState W,out GRWarState.GRFormation F,out GRWarState.GRWing Wing,bool Ally,bool Free,int Modifier,int Limit)
{
    local GRWarState.GRFormation Temp;
    local int N;
    Recover(W,Wing.Reserve,Ally,Wing.ReserveCredit,Wing.ReplaceReserve,Clamp(100+Modifier,70,150),Limit);
    if(!Free) return;
    Recover(W,F,Ally,Wing.LineCredit,Wing.ReplaceLine,Clamp(100+Modifier,70,150),Limit);
    N=W.Ready(Wing.Reserve.Id);
    if(N<W.Rules.Minimum || (N<=W.Ready(F.Id) && W.Step-Wing.LastRotation<16)) return;
    Temp=F;
    F=Wing.Reserve;
    Wing.Reserve=Temp;
    N=Wing.ReplaceLine;
    Wing.ReplaceLine=Wing.ReplaceReserve;
    Wing.ReplaceReserve=N;
    N=Wing.LineCredit;
    Wing.LineCredit=Wing.ReserveCredit;
    Wing.ReserveCredit=N;
    Wing.LastRotation=W.Step;
}

static function int Power(GRWarState W,int Id,int Weapon,int Armor)
{
    local int N,XP;
    N=W.Ready(Id,XP);
    if(N==0) return 0;
    return N+Min(3,XP/(4*N))+(Weapon==2 ? 5 : 3*Weapon)+Armor;
}

// In occupied territory small cells fight harassment actions against
// detachments, not a simultaneous exchange with the entire garrison.
// No stat changes or artificial losses are applied to tactical units.
static function int Margin(GRWarState W, GRWarState.GRRegion R, int Weapon, int Armor, int Enemy)
{
    local int D;
    D = Power(W,R.Resistance.Id,Weapon,Armor) - Power(W,R.Advent.Id,Enemy,Enemy);
    if (!W.bOccupiedStart) return D;
    if (Weapon == 0 && Enemy == 0) --D; // conventional vs ADVENT magnetic rifles
    if (R.Control <= -25 && W.Ready(R.Resistance.Id) < 6)
        D = Max(-2,D) + (R.bResistanceInitiated ? 2 : 1);
    else D += R.bResistanceInitiated ? 1 : -1;
    // Overextension makes a counterstroke possible in either direction.
    D = Clamp(D,-2,2);
    if (R.Control <= -65) D = Max(0,D) + 1;
    if (R.Control >= 65) D = Min(0,D) - 1;
    return D;
}

// Read the same forecast in the regional dossier and the stock mission blades.
// Never advance the battle or its random stream when previewing a deployment.
static function int Outlook(GRWarState W,GRWarState.GRRegion R)
{
    local int Enemy;
    Enemy=EnemyTier();
    return Margin(W,R,WeaponTier(),ArmorTier(),Enemy)+R.Advantage;
}

static function int HoursLeft(GRWarState W)
{
    return Clamp(FCeil(float(class'X2StrategyGameRulesetDataStructures'.static.DifferenceInSeconds(W.NextStepTime,
        class'XComGameState_GeoscapeEntity'.static.GetCurrentTime()))/3600.0),0,6);
}

static function int WindowHours(GRWarState W,GRWarState.GRRegion R)
{
    return HoursLeft(W)+6*Max(0,W.Rules.Rounds-R.CombatRound-1);
}

static function Hit(GRWarState W,out GRWarState.GRFormation F,int Armor,int Battle,out int Seed)
{
    local int I,N;
    N=W.Ready(F.Id);
    if(N==0) return;
    N=class'GRWarRules'.static.Roll(Seed,N);
    for(I=0;I<W.Roster.Length;++I)
    {
        if(W.Roster[I].Formation!=F.Id || W.Roster[I].Wounds!=0) continue;
        if(N>0)
        {
            --N;
            continue;
        }
        if(class'GRWarRules'.static.Roll(Seed,100)<W.Rules.Fatality-5*Armor)
        {
            --W.Roster[I].Experience;
            W.Memorial(W.Roster[I],Battle);
            W.Roster.Remove(I,1);
            class'GRWarRules'.static.LoseMember(F);
        }
        else
        {
            N=class'GRWarRules'.static.Roll(Seed,3);
            W.Roster[I].Wounds=N==2 ? 16 : (N==1 ? 8 : 4);
        }
        return;
    }
}

static function Resolve(GRWarState W,int I,out GRWarState.GRRegion R,out GRWarState.GRSector S)
{
    local GRWarState.GREntry E;
    local int N,M,Delta;
    N=W.Ready(R.Resistance.Id);
    M=W.Ready(R.Advent.Id);
    if(N>0 && M>0 && R.CombatRound<W.Rules.Rounds) return;
    E.RegionIndex=I;
    E.Battle=R.ConflictId;
    E.UnitR=R.Resistance.Id;
    E.UnitA=R.Advent.Id;
    E.LostR=Max(0,S.StartR-R.Resistance.Strength);
    E.LostA=Max(0,S.StartA-R.Advent.Strength);
    E.Outcome=Clamp(R.Advantage,-1,1);
    if(N==0 || M==0) E.Outcome=Clamp(N-M,-1,1);
    if(E.Outcome>0)
    {
        ++S.Victories;
        ++W.DayWins;
    }
    else if(E.Outcome<0)
    {
        ++S.Defeats;
        ++W.DayDefeats;
    }
    Delta = W.Rules.ControlDelta;
    // Defeating a small cell yields little additional control in an
    // occupied region. The same applies to a depleted ADVENT remnant.
    if (W.bOccupiedStart && ((E.Outcome < 0 && R.Control <= -25 && S.StartR < 6) ||
        (E.Outcome > 0 && R.Control >= 25 && S.StartA < 6)))
        Delta = Max(1, Delta / 2);
    E.Control=Clamp(R.Control+E.Outcome*Delta,-100,100);
    E.Change=E.Control-R.Control;
    R.Control=E.Control;
    class'GRInfluence'.static.Decision(W,I,E);
    R.LastWinner=E.Outcome;
    R.LastConflictId=R.ConflictId;
    R.ConflictId=0;
    R.EligibleStep=W.Step+W.Rules.Cooldown;
    R.CombatRound=0;
    R.Advantage=0;
    W.LogEntry(E);
}

static function RecordLoss(GRWarState W,out GRWarState.GRSector S,int DR,int DA)
{
    W.DayLossR+=DR;
    W.DayLossA+=DA;
    S.DeadR+=DR;
    S.DeadA+=DA;
}

static function Intervention(GRWarState W,int I,out GRWarState.GRRegion R,int Outcome,int Injured,int XP)
{
    local GRWarState.GREntry E;
    local GRWarState.GRSector S;
    S=W.Sectors[I];
    E.RegionIndex=I;
    E.AtStep=W.Step;
    E.Battle=R.ConflictId;
    E.UnitR=R.Resistance.Id;
    E.UnitA=R.Advent.Id;
    E.Kind=1;
    E.Outcome=Outcome;
    E.LostR=W.Regions[I].Resistance.Strength-R.Resistance.Strength;
    E.LostA=W.Regions[I].Advent.Strength-R.Advent.Strength;
    E.Wounded=Injured;
    E.Saved=W.Ready(R.Resistance.Id)+Injured;
    E.Earned=XP;
    RecordLoss(W,S,E.LostR,E.LostA);
    R.LastIntervention=R.ConflictId;
    R.Advantage+=3*Outcome;
    // Use the existing local recovery modifier for one day. A longer
    // settlement defence bonus is never shortened or added a second time.
    W.Debrief.SupportFrom=Max(0,S.SupportedUntil-W.Step);
    if(Outcome>0 && E.Saved>0 && (W.Debrief.BySquad>0 || W.Debrief.Completed>0))
    {
        W.EnsureDistricts();
        W.Districts[I].PressureUntil=0;
        if(S.SupportedUntil<W.Step+4) W.Districts[I].SupportKind=1;
        S.SupportedUntil=Max(S.SupportedUntil,W.Step+4);
    }
    W.Debrief.SupportTo=Max(0,S.SupportedUntil-W.Step);
    W.Debrief.FitR=W.Ready(R.Resistance.Id);
    W.Debrief.FitA=W.Ready(R.Advent.Id);
    E.Control=R.Control;
    Resolve(W,I,R,S);
    W.Debrief.bContinues=(R.ConflictId==E.Battle);
    W.Debrief.FinalEdge=R.Advantage;
    if(!W.Debrief.bContinues) W.Debrief.Victor=R.LastWinner;
    E.Change=R.Control-E.Control;
    E.Control=R.Control;
    W.Sectors[I]=S;
    W.LastResult=E;
    W.LastResultId=E.Battle;
    W.LogEntry(E);
    ++W.Revision;
}

static function Fight(GRWarState W,int I,out GRWarState.GRRegion R,out GRWarState.GRSector S,int Weapon,int Armor,int Enemy)
{
    local int J,D,DR,DA;
    DR=R.Resistance.Strength;
    DA=R.Advent.Strength;
    D=Margin(W,R,Weapon,Armor,Enemy);
    if (!W.bOccupiedStart) D += R.bResistanceInitiated ? 1 : -1;
    D=Clamp(D+class'GRWarRules'.static.Roll(S.Seed,9)-4,-6,6);
    R.Advantage+=Clamp(D,-1,1);
    ++R.CombatRound;
    for(J=0;J<W.Roster.Length;++J)
        if((W.Roster[J].Formation==R.Resistance.Id || W.Roster[J].Formation==R.Advent.Id) && W.Roster[J].Wounds==0)
            ++W.Roster[J].Experience;
    if(D>=0) Hit(W,R.Advent,Enemy,R.ConflictId,S.Seed);
    if(D<=0) Hit(W,R.Resistance,Armor,R.ConflictId,S.Seed);
    if(Abs(D)==6 && class'GRWarRules'.static.Roll(S.Seed,4)==0)
    {
        if(D<0) Hit(W,R.Resistance,Armor,R.ConflictId,S.Seed);
        else Hit(W,R.Advent,Enemy,R.ConflictId,S.Seed);
    }
    RecordLoss(W,S,DR-R.Resistance.Strength,DA-R.Advent.Strength);
    Resolve(W,I,R,S);
}

static function int Signal(int Control)
{
    return Clamp(Abs(Control)-25,0,45)*1000/45*(Control<0 ? -1 : 1);
}

// The globe can report activity outside the contact network without revealing
// an encounter ID, the attacker, exact strengths or an intervention site.
static function RefreshIntel(GRWarState W)
{
    local int I;
    for(I=0;I<W.Regions.Length;++I)
    {
        W.Sectors[I].ReportControl=Clamp(W.Regions[I].Control/25,-1,1);
        W.Sectors[I].ReportR=W.Regions[I].Resistance.Strength+W.Sectors[I].Militia.Reserve.Strength;
        W.Sectors[I].ReportA=W.Regions[I].Advent.Strength+W.Sectors[I].Garrison.Reserve.Strength;
        W.Sectors[I].ReportBattle=W.Regions[I].ConflictId>0;
        W.Sectors[I].IntelStep=W.Step;
    }
}

static function Day(GRWarState W)
{
    local GRWarState.GRDay D;
    local XComGameState_WorldRegion World;
    local int I,Weight,Sum,Total;
    for(I=0;I<W.Regions.Length;++I)
    {
        if(!W.Contact(I)) continue;
        World=XComGameState_WorldRegion(`XCOMHISTORY.GetGameStateForObjectID(W.Regions[I].WorldRegion.ObjectID));
        Weight=Clamp(World.GetSupplyDropReward(),0,30000);
        Sum+=Weight*class'GRInfluence'.static.SupplySignal(W,I);
        Total+=Weight;
    }
    D.Observed=Total>0;
    if(Total>0) D.Signal=Sum/Total;
    D.DeadR=W.DayLossR;
    D.DeadA=W.DayLossA;
    D.Wins=W.DayWins;
    D.Defeats=W.DayDefeats;
    W.DayLossR=0;
    W.DayLossA=0;
    W.DayWins=0;
    W.DayDefeats=0;
    if(W.Days.Length>=180) W.Days.Remove(0,1);
    W.Days.AddItem(D);
}

static function Advance(GRWarState W)
{
    local int I,J,N,A,B,D,Weapon,Armor,Enemy,Busy,Candidate,Liberated,Limit;
    local GRWarState.GRRegion R;
    local GRWarState.GRSector S;
    local bool Free;
    ++W.Step;
    ++W.Revision;
    W.EnsureDistricts();
    Weapon=WeaponTier(W.NextStepTime);
    Armor=ArmorTier(W.NextStepTime);
    Enemy=EnemyTier();
    for(I=0;I<W.Roster.Length;++I)
        if(W.Roster[I].Wounds>0)
        {
            --W.Roster[I].Wounds;
            if(W.Roster[I].Wounds==0) W.Roster[I].Unavailable=false;
        }
    N=W.Regions.Length;
    // Read the previous tick for every region, independent of iteration order.
    Liberated = LiberatedCount(W);
    for(I=0;I<N;++I)
    {
        R=W.Regions[I];
        S=W.Sectors[I];
        Free=R.ConflictId==0;
        D=class'GRInfluence'.static.ControlRate(R.Control);
        Limit=Muster(W,R,S,Weapon+Armor,Liberated);
        Rotate(W,R.Resistance,S.Militia,true,Free,D+class'GRInfluence'.static.LocalRate(W,I),Limit);
        Rotate(W,R.Advent,S.Garrison,false,Free,class'GRInfluence'.static.ControlRate(-R.Control),W.Rules.Capacity);
        if(!Free) Fight(W,I,R,S,Weapon,Armor,Enemy);
        if(R.Control>=25 && (R.ConflictId==0 || R.bResistanceInitiated))
            W.Districts[I].HeldSteps=Min(4,W.Districts[I].HeldSteps+1);
        else W.Districts[I].HeldSteps=0;
        if(R.ConflictId>0) ++Busy;
        if(R.Control>=25) ++A;
        if(R.Control<=-25) ++B;
        W.Regions[I]=R;
        W.Sectors[I]=S;
    }
    Candidate=4*A>=3*N ? 1 : (4*B>=3*N ? -1 : 0);
    if(Candidate!=W.Candidate) W.Held=0;
    W.Candidate=Candidate;
    ++W.Held;
    if(Candidate!=0 && W.Held>=56) W.Dominant=Candidate;
    if(W.Dominant!=Candidate) ++W.Below;
    else W.Below=0;
    if(W.Below>=8) W.Dominant=0;
    for(J=0;J<N && Busy<W.Rules.MaxBattles;++J)
    {
        I=(W.Step+J)%N;
        R=W.Regions[I];
        if(R.ConflictId!=0 || W.Step<R.EligibleStep) continue;
        A=W.Ready(R.Resistance.Id);
        B=W.Ready(R.Advent.Id);
        if(Min(A,B)<W.Rules.Minimum) continue;
        S=W.Sectors[I];
        if (W.bOccupiedStart)
        {
            // A cell may initiate its first raid, but cannot chain
            // offensives or take the fight outside occupied territory.
            D = Clamp(A-B,-2,2) + Clamp(Weapon+Armor-2*Enemy,-1,1) -
                R.Control/40 + class'GRWarRules'.static.Roll(S.Seed,7)-3;
            if (A < 6)
                R.bResistanceInitiated = R.Control <= -25 && S.LastAttacker <= 0 && D >= 0;
            else
                R.bResistanceInitiated = D==0 ? S.LastAttacker<=0 : D>0;
        }
        else
        {
            D=A-B-R.Control/25+class'GRWarRules'.static.Roll(S.Seed,5)-2;
            R.bResistanceInitiated=D==0 ? S.LastAttacker<=0 : D>0;
        }
        S.LastAttacker=R.bResistanceInitiated ? 1 : -1;
        S.StartR=R.Resistance.Strength;
        S.StartA=R.Advent.Strength;
        R.ConflictId=W.NextConflictId;
        ++W.NextConflictId;
        R.CombatRound=0;
        R.Advantage=0;
        W.Regions[I]=R;
        W.Sectors[I]=S;
        ++Busy;
    }
    RefreshIntel(W);
    if((W.Step-W.MigrationStep)%4==0) Day(W);
}
