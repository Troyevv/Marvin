class GRAccess extends UIScreenListener;

event OnInit(UIScreen Screen)
{
    local UIButton B;
    if(!Screen.IsA('UIStrategyMap') && !Screen.IsA('UIFacilityGrid')) return;
    B=Screen.Spawn(class'UIButton',Screen);
    B.InitButton('GRAccess',class'GRCommand'.default.TitleGR,Open);
    B.SetResizeToText(true);
    B.SetFontSize(23);
    B.DisableNavigation();
    B.AnchorTopLeft();
    B.SetPosition(62,202);
    B.Hide();
    Screen.SetTimer(0.75,true,'Refresh',self);
}

event OnLoseFocus(UIScreen Screen)
{
    local UIButton B;
    if(!Screen.IsA('UIStrategyMap') && !Screen.IsA('UIFacilityGrid')) return;
    B=UIButton(Screen.GetChildByName('GRAccess',false));
    if(B!=none) B.Hide();
}

function Refresh()
{
    local UIScreen Screen;
    local UIButton B;
    local GRWarState W;
    local int I,Count;

    if(`HQPRES==none || `XCOMHQ==none) return;
    Screen=`SCREENSTACK.GetCurrentScreen();
    if(Screen==none || (!Screen.IsA('UIStrategyMap') && !Screen.IsA('UIFacilityGrid'))) return;
    B=UIButton(Screen.GetChildByName('GRAccess',false));
    if(B==none) return;
    W=class'X2DownloadableContentInfo_MarvinGlobalResistance'.static.FindWar();
    if(`XCOMHQ.IsCurrentlyInFlight() || `XCOMHQ.bReturningFromMission)
    {
        B.Hide();
        return;
    }
    if(Screen.IsA('UIStrategyMap') && (W==none || W.Sectors.Length==0) &&
        (W!=none || class'X2DownloadableContentInfo_MarvinGlobalResistance'.default.bEnableExistingCampaign) &&
        class'CHHelpers'.static.GeoscapeReadyForUpdate() && class'X2DownloadableContentInfo_MarvinGlobalResistance'.static.CanStart())
    {
        class'X2DownloadableContentInfo_MarvinGlobalResistance'.static.UpdateDLC();
        W=class'X2DownloadableContentInfo_MarvinGlobalResistance'.static.FindWar();
    }
    if(W==none || W.SchemaVersion!=2 || W.Sectors.Length==0 || W.Sectors.Length!=W.Regions.Length) return;
    for(I=0;I<W.Regions.Length;++I)
        if(W.Regions[I].ConflictId>0 && W.Contact(I)) ++Count;
    if(Screen.IsA('UIStrategyMap')) class'GRMapBadge'.static.SyncMap(UIStrategyMap(Screen),W);
    B.SetText(class'GRCommand'.default.TitleGR @ "(" $ Count $ ")");
    B.Show();
    if(Screen.IsA('UIStrategyMap') && class'X2DownloadableContentInfo_MarvinGlobalResistance'.default.bOpenOnMap &&
        !class'X2DownloadableContentInfo_MarvinGlobalResistance'.default.Opened && class'CHHelpers'.static.GeoscapeReadyForUpdate())
    {
        class'X2DownloadableContentInfo_MarvinGlobalResistance'.default.Opened=true;
        class'GRCommand'.static.Display();
    }
}

function Open(UIButton Button)
{
    class'GRCommand'.static.Display();
}
