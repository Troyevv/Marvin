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
    // The first geoscape may be paused before any Actor timers have run.
    Present(Screen,B,class'X2DownloadableContentInfo_MarvinGlobalResistance'.static.FindWar());
    Screen.SetTimer(0.75,true,'Refresh',self);
}

event OnReceiveFocus(UIScreen Screen)
{
    local UIButton B;
    if(!Screen.IsA('UIStrategyMap') && !Screen.IsA('UIFacilityGrid')) return;
    B=UIButton(Screen.GetChildByName('GRAccess',false));
    if(B!=none) Present(Screen,B,class'X2DownloadableContentInfo_MarvinGlobalResistance'.static.FindWar());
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

    if(`HQPRES==none || `XCOMHQ==none) return;
    Screen=`SCREENSTACK.GetCurrentScreen();
    if(Screen==none || (!Screen.IsA('UIStrategyMap') && !Screen.IsA('UIFacilityGrid'))) return;
    B=UIButton(Screen.GetChildByName('GRAccess',false));
    if(B==none) return;
    W=class'X2DownloadableContentInfo_MarvinGlobalResistance'.static.FindWar();
    if(`XCOMHQ.IsCurrentlyInFlight())
    {
        B.Hide();
        return;
    }
    // A loaded game can be several ticks behind even when time is paused.
    // Use the same due-time check and bounded transaction as XGGeoscape.
    if(Screen.IsA('UIStrategyMap') && (W==none || W.Sectors.Length==0 ||
        class'X2DownloadableContentInfo_MarvinGlobalResistance'.static.IsDue(W.NextStepTime,
            class'XComGameState_GeoscapeEntity'.static.GetCurrentTime())) &&
        (W!=none || class'X2DownloadableContentInfo_MarvinGlobalResistance'.default.bEnableExistingCampaign) &&
        class'X2DownloadableContentInfo_MarvinGlobalResistance'.static.SafeToStart())
    {
        class'X2DownloadableContentInfo_MarvinGlobalResistance'.static.UpdateDLC();
        W=class'X2DownloadableContentInfo_MarvinGlobalResistance'.static.FindWar();
    }
    if(!Present(Screen,B,W)) return;
    if(class'X2DownloadableContentInfo_MarvinGlobalResistance'.static.PresentReport(W)) return;
    if(Screen.IsA('UIStrategyMap')) class'GRMapBadge'.static.SyncMap(UIStrategyMap(Screen),W);
    if(Screen.IsA('UIStrategyMap') && class'X2DownloadableContentInfo_MarvinGlobalResistance'.default.bOpenOnMap &&
        !class'X2DownloadableContentInfo_MarvinGlobalResistance'.default.Opened && class'CHHelpers'.static.GeoscapeReadyForUpdate())
    {
        class'X2DownloadableContentInfo_MarvinGlobalResistance'.default.Opened=true;
        class'GRCommand'.static.Display();
    }
}

// Read-only entry point. The HQ return flag belongs to mission settlement,
// not to the visibility of the command button on a stationary map.
function bool Present(UIScreen Screen, UIButton B, GRWarState W)
{
    local int I,Count;
    local bool WasVisible;
    if(W==none || W.SchemaVersion!=2 || W.Sectors.Length==0 || W.Sectors.Length!=W.Regions.Length ||
        `XCOMHQ==none || `XCOMHQ.IsCurrentlyInFlight() ||
        (Screen.IsA('UIStrategyMap') && UIStrategyMap(Screen).m_eUIState==eSMS_Flight))
    {
        B.Hide();
        return false;
    }
    for(I=0;I<W.Regions.Length;++I)
        if(W.Regions[I].ConflictId>0 && W.Contact(I)) ++Count;
    WasVisible=B.bIsVisible;
    B.SetText(class'GRCommand'.default.TitleGR @ "(" $ Count $ ")");
    B.Show();
    if(!WasVisible && Screen.IsA('UIStrategyMap'))
        CHReleaseLog("MARVIN_GR_MAP " $ W.ObjectID @ W.Sectors.Length, 'MarvinGlobalResistance');
    return true;
}

function Open(UIButton Button)
{
    class'GRCommand'.static.Display();
}
