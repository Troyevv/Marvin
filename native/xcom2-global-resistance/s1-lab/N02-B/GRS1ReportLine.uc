class GRS1ReportLine extends Object;

var UIResistanceReport Host;
var XComLWTuple LossTuple;
var GRS1Receipt Receipt;
var localized string BeforeRegion, RegionPart, RateSuffix;

function ShowReceipt()
{
    local UIText Line;
    local int Drop, Delta, Bonus;
    local string Credit, Detail, Signed, Loss;
    local XComGameState_HeadquartersResistance R;
    local GRS1Receipt Current;
    if (Host == none || Host.bIsRemoved || Host.MC == none ||
        LossTuple == none || LossTuple.Data.Length != 2 ||
        LossTuple.Data[0].Kind != XComLWTVString || LossTuple.Data[1].Kind != XComLWTVString)
        return;
    Current = GRS1Receipt(`XCOMHISTORY.GetSingleGameStateObjectForClass(class'GRS1Receipt',true));
    if (Receipt == none || Current != Receipt || !Receipt.ReadAmount(Drop)) return;
    R = XComGameState_HeadquartersResistance(`XCOMHISTORY.GetGameStateForObjectID(Receipt.HQID));
    if (R == none || R.NumMonths != Receipt.Month) return;
    Delta = Drop - Receipt.BaseNet;
    Bonus = R.SupplyDropPercentIncrease;
    Credit = class'UIUtilities_Strategy'.default.m_strCreditsPrefix;
    Signed = (Delta > 0 ? "+" : "") $ string(Delta);
    Detail = BeforeRegion @ (Credit $ Receipt.BaseNet) $ "    /    " $ RegionPart @ Signed;
    if (Receipt.AppliedRate != 0)
        Detail $= "  (" $ RateSuffix @ string(Receipt.AppliedRate) $ "%)";
    Loss = LossTuple.Data[1].s;
    // The original transaction has finished. Update only the rewards card.
    // The clean positive drop replaces the old number. Keep both pairs of
    // bonus/loss strings, including overrides and the original minus prefix.
    Host.MC.BeginFunctionOp("UpdateCouncilReportCardRewards");
    Host.MC.QueueString(Host.m_strSupplyTitle);
    Host.MC.QueueString("+" $ Credit $ Drop);
    Host.MC.QueueBoolean(true);
    Host.MC.QueueString(Bonus > 0 ? Host.m_strBonusSupply : "");
    Host.MC.QueueString(Bonus > 0 ? ("+" $ Bonus $ "%") : "");
    Host.MC.QueueString(LossTuple.Data[0].s);
    Host.MC.QueueString(Loss == "" ? "" : ("-" $ Loss));
    Host.MC.EndOp();
    Line = UIText(Host.GetChildByName('GRS1ReceiptLine',false));
    if (Line == none)
    {
        Line = Host.Spawn(class'UIText',Host).InitText('GRS1ReceiptLine');
        Line.DisableNavigation();
        Line.AnchorBottomRight();
        Line.SetPosition(-985,-443);
        Line.SetWidth(880);
    }
    Line.SetHtmlText(class'UIUtilities_Text'.static.GetColoredText(Detail,eUIState_Normal,24,"right"));
    CHReleaseLog("S1B report" @ Receipt.Month @ Receipt.BaseNet @ Delta @ Drop,'GRS1Cash');
    LossTuple = none;
}
