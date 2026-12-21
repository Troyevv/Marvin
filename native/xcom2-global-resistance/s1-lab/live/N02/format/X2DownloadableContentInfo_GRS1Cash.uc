class X2DownloadableContentInfo_GRS1Cash extends X2DownloadableContentInfo;

// Cold-load observation only. No submit, no monthly event, no resource changes.
static event OnLoadedSavedGameToStrategy()
{
    local GRS1ReportLine View;
    local int Drop,Delta,I;
    local string Value,Detail;
    local XComGameState_HeadquartersResistance R;
    class'GRS1Monthly'.static.Observe(none,none,none,'S1ColdLoad',none);
    View = new class'GRS1ReportLine';
    View.Receipt = GRS1Receipt(`XCOMHISTORY.GetSingleGameStateObjectForClass(class'GRS1Receipt',true));
    if(View.Receipt==none) return;
    R=XComGameState_HeadquartersResistance(`XCOMHISTORY.GetGameStateForObjectID(View.Receipt.HQID));
    if(R==none) return;
    for(I=0;I<2;I++)
    {
        if(!View.Receipt.ReadAmount(Drop)) return;
        View.FormatCredit(Drop,Delta,Value,Detail);
        `log("S1B text" @ R.GetSuppliesReward(true) @ Drop @ Delta @ Value @ int(InStr(Detail,"135")!=-1 && InStr(Detail,"+46")!=-1 && InStr(Detail,"35%")!=-1) @ Len(View.BeforeRegion) @ Len(View.RegionPart) @ Len(View.RateSuffix) @ `XCOMHQ.GetSupplies());
    }
}
