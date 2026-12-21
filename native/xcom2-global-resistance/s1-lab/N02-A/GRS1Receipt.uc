class GRS1Receipt extends XComGameState_BaseObject;

// Exactly one object in a disposable history, updated inside the monthly change.
var int Month, CacheID, HQID, Before, BaseNet, Predicted, AppliedRate;
var bool Used, Valid;

static function int Total(XComGameState_ResourceCache K)
{
    return K.ResourcesRemainingInCache + K.ResourcesToGiveNextScan;
}

function bool ReadAmount(out int Amount)
{
    local XComGameState G;
    local XComGameState_HeadquartersResistance R;
    local XComGameState_ResourceCache K;
    Amount = 0;
    if (!Valid || !Used || Month <= 0) return false;
    G = GetParentGameState();
    if (G == none || G.HistoryIndex < 0) return false;
    R = XComGameState_HeadquartersResistance(`XCOMHISTORY.GetGameStateForObjectID(HQID));
    if (R == none || R.NumMonths != Month) return false;
    // Use the accepted transaction, never the current balance after scans.
    R = XComGameState_HeadquartersResistance(G.GetGameStateForObjectID(HQID));
    K = XComGameState_ResourceCache(G.GetGameStateForObjectID(CacheID));
    if (R == none || R.NumMonths != Month || K == none ||
        K.NumScansCompleted != 0 || !K.bNeedsScan) return false;
    return class'GRS1Amounts'.static.Reconcile(Before,
        K.ResourcesRemainingInCache, K.ResourcesToGiveNextScan, Predicted, Amount);
}
