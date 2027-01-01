class GRInfluence extends Object config(MarvinGlobalResistance) dependson(GRWarState);

var config int ContactPct, IntelSharePct, IntelGlobalSteps, IntelLocalSteps;
var config int FailurePct, FailureSteps, EvacPct, EvacSteps, FacilityHoldPct, SabotageHoldPct;
var config bool bLocalChannels;
var config int SignalReliefPct;

// Exactly one operation modifier plus the control signal. Replacements
// still use the existing independent reformation deadline.
static function int ControlRate(int Control)
{
    return Clamp(class'GRFronts'.static.Signal(Control)/40,-20,25);
}

static function int LocalRate(GRWarState W,int I)
{
    local GRWarState.GRDistrict D;
    D=W.District(I);
    if(W.Sectors[I].SupportedUntil>W.Step) return 30;
    return D.PressureUntil>W.Step ? -D.PressurePct : 0;
}

static function bool Offensive(GRWarState W,int I)
{
    return W.Regions[I].ConflictId>0 && !W.Regions[I].bResistanceInitiated;
}

// Only attenuate an existing signal at the daily sampling point.
// No negative signal in a neutral or liberated region and no secondary
// income penalty for a retaliation already handled by WotC.
static function int SupplySignal(GRWarState W,int I)
{
    local int Base;
    Base=class'GRFronts'.static.Signal(W.Regions[I].Control);
    if((Base>0 && Offensive(W,I)) || (Base<0 && W.Sectors[I].DisruptedUntil>W.Step))
        return Base*(100-Clamp(default.SignalReliefPct,0,50))/100;
    return Base;
}

static function bool Network(GRWarState W,int I)
{
    local GRWarState.GRDistrict D;
    if(I<0 || I>=W.Sectors.Length || !W.Contact(I) || Offensive(W,I) || LocalRate(W,I)<0 ||
        W.Ready(W.Regions[I].Resistance.Id)==0) return false;
    D=W.District(I);
    return (W.Regions[I].Control>=25 && D.HeldSteps>=4) ||
        W.Sectors[I].SupportedUntil>W.Step || W.Sectors[I].DisruptedUntil>W.Step;
}

// A victory is the only source of a dispatch. One short-lived opportunity
// survives the tactical transfer. A subsequent local defeat cancels it.
static function Decision(GRWarState W,int I,GRWarState.GREntry E)
{
    W.EnsureDistricts();
    if(E.Outcome<0 && W.ReportRegion==I) W.ReportBattle=0;
    if(E.Outcome<=0 || E.Battle<=0 || !W.Contact(I) ||
       W.Step<W.IntelReady || W.Step<W.Districts[I].NextIntel ||
       (W.ReportBattle>0 && W.Step<W.ReportUntil)) return;
    W.ReportRegion=I;
    W.ReportBattle=E.Battle;
    W.ReportUntil=W.Step+12;
}

static function int Share(GRWarState W,int I)
{
    local int P;
    P=Clamp(default.IntelSharePct,30,60);
    if(W.Regions[I].Control>=25) P+=15;
    if(W.Regions[I].Control<=-25 || Offensive(W,I)) P-=15;
    return Clamp(P,30,60);
}

// Same deterministic basis as Reward_Intel, including difficulty, time and
// Spy Ring. No GenerateReward, randomized roll or repeated mission payout.
static function int IntelValue(int Pct)
{
    local XComGameState_HeadquartersResistance HQ;
    local TDateTime Since,Now;
    local int Base,Interval,Age;
    HQ=XComGameState_HeadquartersResistance(`XCOMHISTORY.GetSingleGameStateObjectForClass(class'XComGameState_HeadquartersResistance',true));
    if(HQ==none) return 0;
    Base=class'X2StrategyElement_DefaultRewards'.static.GetIntelBaseReward();
    Interval=class'X2StrategyElement_DefaultRewards'.static.GetIntelInterval();
    if(Interval<=0 || Base<=0) return 0;
    class'X2StrategyGameRulesetDataStructures'.static.SetTime(Since,0,0,0,
        class'X2StrategyGameRulesetDataStructures'.default.START_MONTH,
        class'X2StrategyGameRulesetDataStructures'.default.START_DAY,
        class'X2StrategyGameRulesetDataStructures'.default.START_YEAR);
    Now=class'XComGameState_GeoscapeEntity'.static.GetCurrentTime();
    Age=Max(0,class'X2StrategyGameRulesetDataStructures'.static.DifferenceInHours(Now,Since));
    Base+=(Age/Interval)*class'X2StrategyElement_DefaultRewards'.static.GetIntelRewardIncrease();
    Base+=Round(Base*(HQ.IntelRewardPercentIncrease/100.0));
    return Max(0,Round(Base*(Pct/100.0)));
}

static function Deliver(XComGameState G,GRWarState W)
{
    local XComGameState_HeadquartersXCom HQ;
    local XComGameState_Item Stock,Updated;
    local GRWarState.GREntry E;
    local int I;
    if(W.ReportBattle<=0) return;
    I=W.ReportRegion;
    if(W.Step>=W.ReportUntil || I<0 || I>=W.Districts.Length || !W.Contact(I))
    {
        W.ReportBattle=0;
        return;
    }
    if(W.Step<W.IntelReady || W.Step<W.Districts[I].NextIntel || Offensive(W,I) ||
        class'GRFronts'.static.Locked() || `XCOMHQ==none || G.GetGameStateForObjectID(`XCOMHQ.ObjectID)!=none) return;
    Stock=`XCOMHQ.GetItemByName('Intel');
    if(Stock==none || G.GetGameStateForObjectID(Stock.ObjectID)!=none) return;
    E.RegionIndex=I;
    E.Kind=8;
    E.Battle=W.ReportBattle;
    E.Control=W.Regions[I].Control;
    E.Outcome=1;
    E.Earned=IntelValue(Share(W,I));
    if(E.Earned<=0) return;
    HQ=XComGameState_HeadquartersXCom(G.ModifyStateObject(class'XComGameState_HeadquartersXCom',`XCOMHQ.ObjectID));
    if(HQ==none) return;
    W.ReportBattle=0;
    W.IntelReady=W.Step+Clamp(default.IntelGlobalSteps,28,112);
    W.Districts[I].NextIntel=W.Step+Clamp(default.IntelLocalSteps,56,224);
    HQ.AddResource(G,'Intel',E.Earned);
    // Record the actual committed delta if a resource listener adjusted it.
    Updated=XComGameState_Item(G.GetGameStateForObjectID(Stock.ObjectID));
    if(Updated==none || Updated.Quantity<=Stock.Quantity) return;
    E.Earned=Updated.Quantity-Stock.Quantity;
    W.LogEntry(E);
}

static function int Sponsor(GRWarState W,XComGameState_WorldRegion Target)
{
    local StateObjectReference Link;
    local int I;
    local GRWarState.GRDistrict D;
    if(Target==none || Target.HaveMadeContact() || Target.bScanForContactEventTriggered ||
       Target.bCanScanForOutpost || W.FindSector(Target.ObjectID)<0) return -1;
    D=W.District(W.FindSector(Target.ObjectID));
    if(D.ContactSaved>0) return -1;
    foreach Target.LinkedRegions(Link)
    {
        I=W.FindSector(Link.ObjectID);
        if(Network(W,I)) return I;
    }
    return -1;
}

static function int ContactHours(int Amount)
{
    return int(Amount*((100-Clamp(default.ContactPct,20,35))/100.0));
}

// WotC passes its mutable scan site before StartScan. Do not reset the
// random scan duration, touch the paid cost, or discount a resumed scan.
static function EventListenerReturn ContactScan(Object Data,Object Source,XComGameState G,name EventID,Object Callback)
{
    local XComGameState_WorldRegion Target;
    local GRWarState W;
    local GRWarState.GREntry E;
    local int I,Before;
    Target=XComGameState_WorldRegion(Data);
    if(Target==none || G==none || !Target.bCanScanForContact ||
        G.GetGameStateForObjectID(Target.ObjectID)!=Target || class'GRFronts'.static.Locked()) return ELR_NoInterrupt;
    W=class'X2DownloadableContentInfo_MarvinGlobalResistance'.static.FindWar();
    if(W==none || W.SchemaVersion!=2 || W.Sectors.Length!=W.Regions.Length ||
        G.GetGameStateForObjectID(W.ObjectID)!=none || Sponsor(W,Target)<0) return ELR_NoInterrupt;
    Before=Target.GetNumScanHoursRemaining();
    if(Before<4 || Target.TotalScanHours!=Before || ContactHours(Before)<1) return ELR_NoInterrupt;
    I=W.FindSector(Target.ObjectID);
    W=GRWarState(G.ModifyStateObject(class'GRWarState',W.ObjectID));
    W.EnsureDistricts();
    Target.ModifyRemainingScanTime((100-Clamp(default.ContactPct,20,35))/100.0);
    E.Kind=9;
    E.RegionIndex=I;
    E.Outcome=1;
    E.Earned=Before-Target.GetNumScanHoursRemaining();
    W.Districts[I].ContactSaved=E.Earned;
    W.LogEntry(E);
    ++W.Revision;
    return ELR_NoInterrupt;
}

static function Pressure(GRWarState W,int I,out GRWarState.GREntry E)
{
    local bool Withdrawal;
    W.EnsureDistricts();
    if(W.Sectors[I].SupportedUntil>W.Step ||
        (W.Districts[I].PressureUntil>0 && W.Step<W.Districts[I].PressureUntil+8)) return;
    Withdrawal=E.Outcome==0;
    E.Earned=Withdrawal ? Clamp(default.EvacSteps,4,16) : Clamp(default.FailureSteps,16,28);
    if(W.FailedRate==0) W.FailedRate=Clamp(default.FailurePct,15,25);
    if(W.EvacuatedRate==0) W.EvacuatedRate=Clamp(default.EvacPct,10,20);
    W.Districts[I].PressurePct=Withdrawal ? W.EvacuatedRate : W.FailedRate;
    W.Districts[I].PressureKind=E.Kind;
    W.Districts[I].PressureUntil=W.Step+E.Earned;
}

// WotC records a single expired offer on Resistance HQ in this transaction.
// Unselected guerrilla alternatives and strategic intervention sites do not count.
static function EventListenerReturn Expired(Object Data,Object Source,XComGameState G,name EventID,Object Callback)
{
    local XComGameState_HeadquartersResistance HQ;
    local XComGameState_MissionSite M,Removed;
    local GRWarState W;
    local GRWarState.GREntry E;
    local GRWarState.GRDistrict D;
    local int I;
    if(G==none || class'GRFronts'.static.Locked()) return ELR_NoInterrupt;
    foreach G.IterateByClassType(class'XComGameState_HeadquartersResistance',HQ) break;
    if(HQ==none || HQ.ExpiredMission.ObjectID<=0) return ELR_NoInterrupt;
    Removed=XComGameState_MissionSite(G.GetGameStateForObjectID(HQ.ExpiredMission.ObjectID));
    if(Removed==none || !Removed.bRemoved) return ELR_NoInterrupt;
    M=XComGameState_MissionSite(`XCOMHISTORY.GetGameStateForObjectID(Removed.ObjectID));
    if(class'GRTrip'.static.ForSite(M)!=4) return ELR_NoInterrupt;
    W=class'X2DownloadableContentInfo_MarvinGlobalResistance'.static.FindWar();
    if(W==none || W.SchemaVersion!=2 || G.GetGameStateForObjectID(W.ObjectID)!=none) return ELR_NoInterrupt;
    I=W.FindSector(M.Region.ObjectID);
    if(I<0 || I>=W.Sectors.Length) return ELR_NoInterrupt;
    D=W.District(I);
    if(D.LastExpired==M.ObjectID) return ELR_NoInterrupt;
    W=GRWarState(G.ModifyStateObject(class'GRWarState',W.ObjectID));
    E.Kind=7;
    E.RegionIndex=I;
    E.Control=W.Regions[I].Control;
    E.Outcome=-1;
    Pressure(W,I,E);
    W.Districts[I].LastExpired=M.ObjectID;
    W.LogEntry(E);
    ++W.Revision;
    return ELR_NoInterrupt;
}
