class GRMonthly extends X2EventListener config(MarvinGlobalResistance) dependson(X2EventManager);


static function array<X2DataTemplate> CreateTemplates()
{
    local array<X2DataTemplate> T;
    local CHEventListenerTemplate L;
    `CREATE_X2TEMPLATE(class'CHEventListenerTemplate',L,'MarvinGlobalResistanceMonthly');
    L.RegisterInStrategy = true;
    L.AddCHEvent('ScanStarted',class'GRInfluence'.static.ContactScan,ELD_Immediate);
    L.AddCHEvent('MissionExpired',class'GRInfluence'.static.Expired,ELD_Immediate);
    L.AddCHEvent('PreEndOfMonth',BeginMonth,ELD_Immediate);
    L.AddCHEvent('OverrideSupplyDrop',Contribute,ELD_Immediate,20);
    T.AddItem(L);
    return T;
}

static function EventListenerReturn BeginMonth(Object D,Object S,XComGameState G,name E,Object C)
{
    local GRWarState War;
    local GRReceipt P;
    local XComGameState_ResourceCache K;
    local XComGameState_HeadquartersResistance R;
    War=class'X2DownloadableContentInfo_MarvinGlobalResistance'.static.FindWar();
    if(War==none || War.SchemaVersion!=2 || War.Sectors.Length==0 || class'GRFronts'.static.Locked())
        return ELR_NoInterrupt;
    if (G == none || XComGameState_HeadquartersResistance(S) == none) return ELR_NoInterrupt;
    R = XComGameState_HeadquartersResistance(G.GetGameStateForObjectID(
        XComGameState_HeadquartersResistance(S).ObjectID));
    K = XComGameState_ResourceCache(`XCOMHISTORY.GetSingleGameStateObjectForClass(
        class'XComGameState_ResourceCache',true));
    if (R == none || K == none || G.GetGameStateForObjectID(K.ObjectID) != none)
        return ELR_NoInterrupt;
    foreach G.IterateByClassType(class'GRReceipt',P) return ELR_NoInterrupt;
    P = GRReceipt(`XCOMHISTORY.GetSingleGameStateObjectForClass(class'GRReceipt',true));
    if (P == none) P = GRReceipt(G.CreateNewStateObject(class'GRReceipt'));
    else
    {
        if (P.Month >= R.NumMonths + 1) return ELR_NoInterrupt;
        P = GRReceipt(G.ModifyStateObject(class'GRReceipt',P.ObjectID));
    }
    P.HQID = R.ObjectID;
    P.Month = R.NumMonths + 1;
    P.CacheID = K.ObjectID;
    P.Before = class'GRReceipt'.static.Total(K);
    P.AppliedRate=War.Rate();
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
    local GRReceipt P;
    local XComLWTuple A;
    local XComGameState_HeadquartersResistance R;
    local XComGameState_WorldRegion W;
    local int Raw, Bonus, Adjustment;
    local float Loss;
    if (G == none || class'GRFronts'.static.Locked()) return ELR_NoInterrupt;
    foreach G.IterateByClassType(class'GRReceipt',P) break;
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
    P.BaseNet = class'GRAmounts'.static.Net(Raw,Bonus,Loss);
    if (P.BaseNet <= 0 || Abs(P.AppliedRate) > 35) return ELR_NoInterrupt;
    Adjustment = class'GRAmounts'.static.InputFor(Raw,Bonus,Loss,P.AppliedRate,false);
    P.Predicted = class'GRAmounts'.static.Net(Raw+Adjustment,Bonus,Loss);
    P.Valid = true;
    A.Data[1].i += Adjustment;
    CHReleaseLog("GR supply" @ Raw @ Bonus @ Loss @ P.BaseNet @ Adjustment @ P.Predicted,'MarvinGlobalResistance');
    return ELR_NoInterrupt;
}
