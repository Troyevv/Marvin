class GRS1Monthly extends X2EventListener config(GRS1Cash) dependson(X2EventManager);

// Stand-in for a signed regional contribution. No new front simulation.
var config int RegionalPercent;

static function array<X2DataTemplate> CreateTemplates()
{
    local array<X2DataTemplate> T;
    local CHEventListenerTemplate L;
    `CREATE_X2TEMPLATE(class'CHEventListenerTemplate',L,'GRS1CashMonthly');
    L.RegisterInStrategy = true;
    L.AddCHEvent('PreEndOfMonth',BeginMonth,ELD_Immediate);
    L.AddCHEvent('OverrideSupplyDrop',Contribute,ELD_Immediate,20);
    L.AddCHEvent('PreEndOfMonth',Observe,ELD_OnStateSubmitted);
    L.AddCHEvent('ResourceCacheSupplies',Observe,ELD_OnStateSubmitted);
    T.AddItem(L);
    return T;
}

static function EventListenerReturn BeginMonth(Object D,Object S,XComGameState G,name E,Object C)
{
    local GRS1Receipt P;
    local XComGameState_ResourceCache K;
    local XComGameState_HeadquartersResistance R;
    if (G == none || XComGameState_HeadquartersResistance(S) == none) return ELR_NoInterrupt;
    R = XComGameState_HeadquartersResistance(G.GetGameStateForObjectID(
        XComGameState_HeadquartersResistance(S).ObjectID));
    K = XComGameState_ResourceCache(`XCOMHISTORY.GetSingleGameStateObjectForClass(
        class'XComGameState_ResourceCache',true));
    if (R == none || K == none || G.GetGameStateForObjectID(K.ObjectID) != none)
        return ELR_NoInterrupt;
    foreach G.IterateByClassType(class'GRS1Receipt',P) return ELR_NoInterrupt;
    P = GRS1Receipt(`XCOMHISTORY.GetSingleGameStateObjectForClass(class'GRS1Receipt',true));
    if (P == none) P = GRS1Receipt(G.CreateNewStateObject(class'GRS1Receipt'));
    else
    {
        if (P.Month >= R.NumMonths + 1) return ELR_NoInterrupt;
        P = GRS1Receipt(G.ModifyStateObject(class'GRS1Receipt',P.ObjectID));
    }
    P.HQID = R.ObjectID;
    P.Month = R.NumMonths + 1;
    P.CacheID = K.ObjectID;
    P.Before = class'GRS1Receipt'.static.Total(K);
    P.Valid = false;
    P.Used = false;
    return ELR_NoInterrupt;
}

static function bool LastContributor()
{
    local name Key;
    local EventListener L;
    local int N;
    N = 0;
    foreach `XEVENTMGR.IterateEventByName(Key,L,'OverrideSupplyDrop')
    {
        if (L.Deferral != ELD_Immediate) continue;
        if (L.Priority < 20) return false;
        if (L.Priority == 20) N++;
    }
    return N == 1;
}

static function EventListenerReturn Contribute(Object D,Object S,XComGameState G,name E,Object C)
{
    local GRS1Receipt P;
    local XComLWTuple A;
    local XComGameState_HeadquartersResistance R;
    local XComGameState_WorldRegion W;
    local int Raw, Bonus, Adjustment;
    local float Loss;
    if (G == none) return ELR_NoInterrupt;
    foreach G.IterateByClassType(class'GRS1Receipt',P) break;
    if (P == none || P.Used) return ELR_NoInterrupt;
    P.Used = true;
    A = XComLWTuple(D);
    R = XComGameState_HeadquartersResistance(G.GetGameStateForObjectID(P.HQID));
    if (R == none || XComGameState_HeadquartersResistance(S) == none ||
        XComGameState_HeadquartersResistance(S).ObjectID != R.ObjectID ||
        R.NumMonths + 1 != P.Month || A == none || A.Id != E || A.Data.Length != 2 ||
        A.Data[0].Kind != XComLWTVBool || A.Data[1].Kind != XComLWTVInt ||
        A.Data[0].b || !LastContributor()) return ELR_NoInterrupt;
    Raw = A.Data[1].i;
    foreach `XCOMHISTORY.IterateByClassType(class'XComGameState_WorldRegion',W)
        Raw += W.GetSupplyDropReward();
    Raw -= `XCOMHQ.GetFacilityUpkeepCost();
    Bonus = R.SupplyDropPercentIncrease;
    Loss = R.SupplyDropPercentDecrease;
    P.BaseNet = class'GRS1Amounts'.static.Net(Raw,Bonus,Loss);
    if (P.BaseNet <= 0 || Abs(default.RegionalPercent) > 35) return ELR_NoInterrupt;
    P.AppliedRate = default.RegionalPercent;
    Adjustment = class'GRS1Amounts'.static.InputFor(Raw,Bonus,Loss,P.AppliedRate,false);
    P.Predicted = class'GRS1Amounts'.static.Net(Raw+Adjustment,Bonus,Loss);
    P.Valid = true;
    A.Data[1].i += Adjustment;
    CHReleaseLog("S1A input" @ Raw @ Bonus @ Loss @ P.BaseNet @ Adjustment @ P.Predicted,'GRS1Cash');
    return ELR_NoInterrupt;
}

static function EventListenerReturn Observe(Object D,Object S,XComGameState G,name E,Object C)
{
    local GRS1Receipt P;
    local XComGameState_ResourceCache K;
    local int Amount;
    local bool Verified;
    P = GRS1Receipt(`XCOMHISTORY.GetSingleGameStateObjectForClass(class'GRS1Receipt',true));
    if (P == none) return ELR_NoInterrupt;
    K = XComGameState_ResourceCache(`XCOMHISTORY.GetGameStateForObjectID(P.CacheID));
    if (K == none) return ELR_NoInterrupt;
    Verified = P.ReadAmount(Amount);
    CHReleaseLog("S1A" @ E @ P.Month @ P.Before @ int(Verified) @ Amount @
        K.ResourcesRemainingInCache @ K.ResourcesToGiveNextScan @ K.NumScansCompleted @
        `XCOMHQ.GetSupplies(),'GRS1Cash');
    return ELR_NoInterrupt;
}
