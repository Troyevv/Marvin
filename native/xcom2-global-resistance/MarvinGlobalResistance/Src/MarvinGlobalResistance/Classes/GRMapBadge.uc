class GRMapBadge extends GRVisual dependson(GRWarState);

// Attach to the game's region label. Its native zoom, occlusion and lifetime
// govern visibility. No extra geoscape entity or world material is created.
var string LastStamp;

static function SyncMap(UIStrategyMap Globe,GRWarState War)
{
    local int I;
    local UIStrategyMapItem_Region Pin;
    local GRMapBadge MarkGR;
    for(I=0;I<War.Regions.Length;++I)
    {
        Pin=UIStrategyMapItem_Region(`XCOMHISTORY.GetVisualizer(War.Regions[I].WorldRegion.ObjectID));
        if(Pin==none || Pin.bIsRemoved || !Pin.bIsVisible || Pin.Screen!=Globe) continue;
        MarkGR=GRMapBadge(Pin.GetChildByName('GRFrontBadge',false));
        if(MarkGR==none)
        {
            MarkGR=Pin.Spawn(class'GRMapBadge',Pin);
            MarkGR.Setup('GRFrontBadge');
        }
        MarkGR.DrawRegion(War,I,Pin.bOverrideZoomHide || Globe.SelectedMapItem==Pin);
    }
}

simulated function DrawRegion(GRWarState War,int I,bool Detailed)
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
    Block(-62,-50,124,32,InkGR,95);
    PrintGR(-61,-49,122,TextGR,21,ToneGR,"center");
    Block(-62,-19,124,4,ToneGR);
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
