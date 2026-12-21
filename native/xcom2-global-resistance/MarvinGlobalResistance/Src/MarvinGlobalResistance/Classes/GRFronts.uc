class GRFronts extends Object config(MarvinGlobalResistance) dependson(GRWarState);

var config int FormationCapacity, StartingStrength, MinReady, RegionCooldownSteps;
var config int RoundsPerConflict, ControlDelta, MaxActiveConflicts, MaxVisibleSites;
var config int FatalityPercent, SupplyBonusPct, SupplyPenaltyPct, ReformDelaySteps;

static function Pin(GRWarState W)
{
    W.Rules.Capacity=Clamp(default.FormationCapacity,8,12);
    W.Rules.Initial=Clamp(default.StartingStrength,4,W.Rules.Capacity);
    W.Rules.Minimum=Clamp(default.MinReady,3,W.Rules.Initial);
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

static function bool Bootstrap(GRWarState W,TDateTime Now)
{
    local XComGameState_WorldRegion World;
    local array<int> Ids, Used;
    local GRWarState.GRRegion R;
    local GRWarState.GRSector S;
    local GRWarState.GRMember M;
    local int I,J,K,OldCount,Side,Highest;
    local bool Ally;
    if(W.CampaignKey=="" || W.SchemaVersion<1 || W.SchemaVersion>2 || W.Sectors.Length!=0) return false;
    foreach `XCOMHISTORY.IterateByClassType(class'XComGameState_WorldRegion',World)
    {
        if(World.bRemoved || World.GetMyTemplate()==none || World.LinkedRegions.Length==0) continue;
        I=0;
        while(I<Ids.Length && Ids[I]<World.ObjectID) ++I;
        Ids.InsertItem(I,World.ObjectID);
    }
    OldCount=W.Regions.Length;
    if(Ids.Length==0 || OldCount>2 || Ids.Length>32) return false;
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
        W.RandomState=`XCOMHQ.StartingRegion.ObjectID%65536;
        W.NextStepTime=Now;
        class'X2StrategyGameRulesetDataStructures'.static.AddHours(W.NextStepTime,6);
    }
    foreach Ids(K)
    {
        if(W.FindSector(K)>=0) continue;
        World=XComGameState_WorldRegion(`XCOMHISTORY.GetGameStateForObjectID(K));
        R=class'GRWarRules'.static.CreateRegion(World.GetReference(),World.GetMyTemplateName(),0);
        R.Resistance=NewForce(W,true,W.Rules.Initial);
        R.Advent=NewForce(W,false,W.Rules.Initial);
        R.Control=(K%5-2)*15;
        if(K==`XCOMHQ.StartingRegion.ObjectID) R.Control=30;
        R.EligibleStep=W.Step+1+W.Regions.Length%8;
        W.Regions.AddItem(R);
    }
    for(I=0;I<W.Regions.Length;++I)
    {
        R=W.Regions[I];
        S.Militia.Reserve=NewForce(W,true,W.Rules.Initial);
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

static function Recover(GRWarState W,out GRWarState.GRFormation F,bool Ally,out int Credit,out int ReplaceAt,int Rate)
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
    if(F.Strength>=W.Rules.Capacity)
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

static function Rotate(GRWarState W,out GRWarState.GRFormation F,out GRWarState.GRWing Wing,bool Ally,bool Free,int Modifier)
{
    local GRWarState.GRFormation Temp;
    local int N;
    Recover(W,Wing.Reserve,Ally,Wing.ReserveCredit,Wing.ReplaceReserve,100);
    if(!Free) return;
    Recover(W,F,Ally,Wing.LineCredit,Wing.ReplaceLine,Clamp(100+Modifier,70,145));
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

// Read the same forecast in the regional dossier and the stock mission blades.
// Never advance the battle or its random stream when previewing a deployment.
static function int Outlook(GRWarState W,GRWarState.GRRegion R)
{
    local int Enemy;
    Enemy=EnemyTier();
    return Power(W,R.Resistance.Id,WeaponTier(),ArmorTier())-Power(W,R.Advent.Id,Enemy,Enemy)+R.Advantage;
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
    local int N,M;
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
    E.Control=Clamp(R.Control+E.Outcome*W.Rules.ControlDelta,-100,100);
    E.Change=E.Control-R.Control;
    R.Control=E.Control;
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
    E.Control=R.Control;
    Resolve(W,I,R,S);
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
    D=Power(W,R.Resistance.Id,Weapon,Armor)-Power(W,R.Advent.Id,Enemy,Enemy);
    D=Clamp(D+class'GRWarRules'.static.Roll(S.Seed,9)-4+(R.bResistanceInitiated ? 1 : -1),-6,6);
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

static function Day(GRWarState W)
{
    local GRWarState.GRDay D;
    local XComGameState_WorldRegion World;
    local int I,Weight,Sum,Total;
    for(I=0;I<W.Regions.Length;++I)
    {
        W.Sectors[I].ReportControl=Clamp(W.Regions[I].Control/25,-1,1);
        W.Sectors[I].ReportR=W.Regions[I].Resistance.Strength+W.Sectors[I].Militia.Reserve.Strength;
        W.Sectors[I].ReportA=W.Regions[I].Advent.Strength+W.Sectors[I].Garrison.Reserve.Strength;
        W.Sectors[I].ReportBattle=W.Regions[I].ConflictId>0;
        W.Sectors[I].IntelStep=W.Step;
        if(!W.Contact(I)) continue;
        World=XComGameState_WorldRegion(`XCOMHISTORY.GetGameStateForObjectID(W.Regions[I].WorldRegion.ObjectID));
        Weight=Clamp(World.GetSupplyDropReward(),0,30000);
        Sum+=Weight*Signal(W.Regions[I].Control);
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
    local int I,J,N,A,B,D,Weapon,Armor,Enemy,Busy,Candidate;
    local GRWarState.GRRegion R;
    local GRWarState.GRSector S;
    local bool Free;
    ++W.Step;
    ++W.Revision;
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
    for(I=0;I<N;++I)
    {
        R=W.Regions[I];
        S=W.Sectors[I];
        Free=R.ConflictId==0;
        D=Signal(R.Control)/40;
        Rotate(W,R.Resistance,S.Militia,true,Free,D+(S.SupportedUntil>W.Step ? 30 : 0));
        Rotate(W,R.Advent,S.Garrison,false,Free,-D);
        if(!Free) Fight(W,I,R,S,Weapon,Armor,Enemy);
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
        D=A-B-R.Control/25+class'GRWarRules'.static.Roll(S.Seed,5)-2;
        R.bResistanceInitiated=D==0 ? S.LastAttacker<=0 : D>0;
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
    if((W.Step-W.MigrationStep)%4==0) Day(W);
}
