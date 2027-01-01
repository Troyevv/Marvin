class GRMapBadge extends GRVisual dependson(GRWarState);

// WotC's controller tooltip uses this same projection. Keep the labels
// independent of the contact buttons, which hide at several zoom levels.
var string LastStamp;
var vector WorldGR;
var bool BattleGR,PriorityGR;
var array<GRMapBadge> LabelsGR;
var array<int> Occupied;

static function SyncMap(UIStrategyMap Globe,GRWarState War)
{
    local GRMapBadge TheaterGR;
    TheaterGR=GRMapBadge(Globe.GetChildByName('GRTheater',false));
    if(TheaterGR==none)
    {
        TheaterGR=Globe.Spawn(class'GRMapBadge',Globe);
        TheaterGR.Setup('GRTheater');
        TheaterGR.AnchorTopLeft();
        TheaterGR.Movie.Pres.SubscribeToUIUpdate(TheaterGR.ProjectGR);
    }
    TheaterGR.RefreshPins(Globe,War);
}

simulated function RefreshPins(UIStrategyMap Globe,GRWarState War)
{
    local int I;
    local UIStrategyMapItem Pin;
    local GRMapBadge MarkGR;
    local XComGameState_WorldRegion Reg;
    local GRMissionSite Site;
    local bool Detailed;
    for(I=0;I<War.Regions.Length;++I)
    {
        if(I==LabelsGR.Length)
        {
            MarkGR=Spawn(class'GRMapBadge',self);
            MarkGR.Setup();
            LabelsGR.AddItem(MarkGR);
        }
        MarkGR=LabelsGR[I];
        Reg=XComGameState_WorldRegion(`XCOMHISTORY.GetGameStateForObjectID(War.Regions[I].WorldRegion.ObjectID));
        Pin=UIStrategyMapItem(Reg.GetVisualizer());
        Detailed=Pin!=none && (Pin.bOverrideZoomHide || Globe.SelectedMapItem==Pin);
        MarkGR.WorldGR=`EARTH.ConvertEarthToWorld(Reg.Get2DLocation());
        Site=none;
        if(War.Contact(I) && War.Regions[I].Site.ObjectID>0)
            Site=GRMissionSite(`XCOMHISTORY.GetGameStateForObjectID(War.Regions[I].Site.ObjectID));
        if(Site!=none && Site.Available && Site.ConflictId==War.Regions[I].ConflictId)
        {
            MarkGR.WorldGR=`EARTH.ConvertEarthToWorld(Site.Get2DLocation());
            Pin=UIStrategyMapItem(Site.GetVisualizer());
            if(Pin!=none && (Pin.bOverrideZoomHide || Globe.SelectedMapItem==Pin)) Detailed=true;
        }
        MarkGR.PriorityGR=Site!=none && Site.Available && Site.ConflictId==War.Regions[I].ConflictId;
        MarkGR.DrawRegion(War,I,Detailed,Reg.GetDisplayName());
    }
    Show();
    ProjectGR();
}

simulated function ProjectGR()
{
    local int I,J,Pass;
    local GRMapBadge MarkGR,Other;
    local Vector2D Pos;
    local vector WrapGR;
    local bool DrawGR;
    if(bIsRemoved || !bIsVisible || Screen==none || Screen.bIsRemoved) return;
    if(`HQPRES==none || `SCREENSTACK.GetCurrentScreen()!=Screen || `XCOMHQ==none ||
        `XCOMHQ.IsCurrentlyInFlight() || UIStrategyMap(Screen).m_eUIState==eSMS_Flight)
    {
        Hide();
        return;
    }
    WrapGR.X=`EARTH.GetWidth();
    Occupied.Length=0;
    for(Pass=0;Pass<3;++Pass)
    {
        for(I=0;I<LabelsGR.Length;++I)
        {
            MarkGR=LabelsGR[I];
            if((MarkGR.PriorityGR ? 0 : (MarkGR.BattleGR ? 1 : 2))!=Pass) continue;
            DrawGR=class'UIUtilities'.static.IsOnScreen(MarkGR.WorldGR,Pos,0) ||
                   class'UIUtilities'.static.IsOnScreen(MarkGR.WorldGR+WrapGR,Pos,0) ||
                   class'UIUtilities'.static.IsOnScreen(MarkGR.WorldGR-WrapGR,Pos,0);
            if(DrawGR)
            {
                Pos=Movie.ConvertNormalizedScreenCoordsToUICoords(Pos.X,Pos.Y,true,0);
                Pos.Y-=MarkGR.BattleGR ? 94 : 70;
                DrawGR=Pos.Y>188 && Pos.Y<Movie.UI_RES_Y-74 && Pos.X>135 && Pos.X<Movie.UI_RES_X-135;
                for(J=0;J<Occupied.Length && DrawGR;++J)
                {
                    Other=LabelsGR[Occupied[J]];
                    if(Abs(Other.X-Pos.X)<268 && Abs(Other.Y-Pos.Y)<114) DrawGR=false;
                }
            }
            if(!DrawGR) { MarkGR.Hide(); continue; }
            MarkGR.SetPosition(int(Pos.X),int(Pos.Y));
            MarkGR.Show();
            Occupied.AddItem(I);
        }
    }
}

simulated event Removed()
{
    if(MCName=='GRTheater' && Movie!=none && Movie.Pres!=none) Movie.Pres.UnsubscribeToUIUpdate(ProjectGR);
    super.Removed();
}

simulated function DrawRegion(GRWarState War,int I,bool Detailed,string AreaGR)
{
    local bool Known,Busy;
    local int V;
    local string ToneGR,TextGR,Stamp,IconGR,Units;
    local GRWarState.GRRegion R;
    local GRWarState.GRSector S;
    Known=War.Contact(I);
    Stamp=War.Revision $ "/" $ War.Step $ "/" $ int(Known) $ "/" $ int(Detailed);
    if(LastStamp==Stamp) return;
    LastStamp=Stamp;
    R=War.Regions[I];
    S=War.Sectors[I];
    V=Known ? R.Control : S.ReportControl*25;
    Busy=Known ? R.ConflictId>0 : S.ReportBattle;
    BattleGR=Busy;
    ToneGR=Tint(V,25);
    TextGR=V>=25 ? class'GRCommand'.default.TagRF : (V<=-25 ? class'GRCommand'.default.TagAD : class'GRCommand'.default.TagNone);
    if(Known) TextGR @= (V>0 ? "+" : "") $ V;
    else TextGR="~ " $ TextGR;
    StartDraw();
    if(Busy)
    {
        IconGR=Known ? TaskIcon(R.bResistanceInitiated) : class'UIUtilities_Image'.const.MissionIcon_GOPS;
        Block(-108,-86,216,36,InkGR,95);
        Badge(-102,-84,32,IconGR,GoldGR);
        PrintGR(-69,-83,171,Known ? (R.bResistanceInitiated ? class'GRCommand'.default.PushGR : class'GRCommand'.default.HoldGR) : class'GRCommand'.default.Fighting,22,GoldGR,"center");
    }
    Block(-128,-50,256,32,InkGR,94);
    PrintGR(-126,-48,252,AreaGR @ " / " @ TextGR,Len(AreaGR)>12 ? 17 : 20,ToneGR,"center");
    Block(-128,-19,256,4,ToneGR);
    if(PriorityGR) Block(-1,-15,2,64,ToneGR,85);
    if(Detailed)
    {
        if(Known)
            Units=class'GRCommand'.default.Live @ War.Ready(R.Resistance.Id) $ " / " $ War.Ready(R.Advent.Id);
        else
            Units="~" $ string(S.ReportR/5*5) $ "-" $ (S.ReportR/5*5+4) $ " / " $ string(S.ReportA/5*5) $ "-" $ (S.ReportA/5*5+4);
        Block(-125,-125,250,37,InkGR,96);
        PrintGR(-124,-122,248,Units,22,IceGR,"center");
    }
    FinishDraw();
}
