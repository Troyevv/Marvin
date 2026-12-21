class GRReportLine extends Object;

var UIResistanceReport Host;
var XComLWTuple LossTuple;
var GRReceipt Receipt;
var localized string BeforeRegion, RegionPart, RateSuffix;

function ShowReceipt()
{
    local UIText Line;
    local int Drop, Delta, Bonus;
    local string Value, Detail, Loss;
    local XComGameState_HeadquartersResistance R;
    local GRReceipt Current;
    if (Host == none || Host.bIsRemoved || Host.MC == none ||
        LossTuple == none || LossTuple.Data.Length != 2 ||
        LossTuple.Data[0].Kind != XComLWTVString || LossTuple.Data[1].Kind != XComLWTVString)
        return;
    Current = GRReceipt(`XCOMHISTORY.GetSingleGameStateObjectForClass(class'GRReceipt',true));
    if (Receipt == none || Current != Receipt || !Receipt.ReadAmount(Drop)) return;
    R = XComGameState_HeadquartersResistance(`XCOMHISTORY.GetGameStateForObjectID(Receipt.HQID));
    if (R == none || R.NumMonths != Receipt.Month) return;
    Bonus = R.SupplyDropPercentIncrease;
    FormatCredit(Drop,Delta,Value,Detail);
    Loss = LossTuple.Data[1].s;
    // The original transaction has finished. Update only the rewards card.
    // The clean positive drop replaces the old number. Keep both pairs of
    // bonus/loss strings, including overrides and the original minus prefix.
    Host.MC.BeginFunctionOp("UpdateCouncilReportCardRewards");
    Host.MC.QueueString(Host.m_strSupplyTitle);
    Host.MC.QueueString(Value);
    Host.MC.QueueBoolean(true);
    Host.MC.QueueString(Bonus > 0 ? Host.m_strBonusSupply : "");
    Host.MC.QueueString(Bonus > 0 ? ("+" $ Bonus $ "%") : "");
    Host.MC.QueueString(LossTuple.Data[0].s);
    Host.MC.QueueString(Loss == "" ? "" : ("-" $ Loss));
    Host.MC.EndOp();
    Line = UIText(Host.GetChildByName('GRReceiptLine',false));
    if (Line == none)
    {
        Line = Host.Spawn(class'UIText',Host).InitText('GRReceiptLine');
        Line.DisableNavigation();
        Line.AnchorBottomRight();
        Line.SetPosition(-985,-443);
        Line.SetWidth(880);
    }
    Line.SetHtmlText(class'UIUtilities_Text'.static.GetColoredText(Detail,eUIState_Normal,24,"right"));
    CHReleaseLog("GR verified drop" @ Receipt.Month @ Receipt.BaseNet @ Delta @ Drop,'MarvinGlobalResistance');
    LossTuple = none;
}

function FormatCredit(int Drop,out int Delta,out string Value,out string Detail)
{
    local string Credit, Signed;
    Delta = Drop - Receipt.BaseNet;
    Value = "+" $ class'UIUtilities_Strategy'.default.m_strCreditsPrefix $ Drop;
    Credit = class'UIUtilities_Strategy'.default.m_strCreditsPrefix;
    Signed = (Delta > 0 ? "+" : "") $ string(Delta);
    Detail = BeforeRegion @ (Credit $ Receipt.BaseNet) $ "    /    " $ RegionPart @ Signed;
    if (Receipt.AppliedRate != 0)
        Detail $= "  (" $ RateSuffix @ string(Receipt.AppliedRate) $ "%)";
}
