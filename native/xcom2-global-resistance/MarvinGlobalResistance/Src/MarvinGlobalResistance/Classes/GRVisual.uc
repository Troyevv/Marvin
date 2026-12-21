class GRVisual extends UIPanel;

// Separate ordered layers. A page refresh reuses the maximum visible set of
// primitives, never appending new Flash clips per frame or history entry.
const GreenGR="6CE698";
const RedGR="FF746B";
const GoldGR="FFDA67";
const IceGR="BAEEEE";
const InkGR="071920";
const DimGR="77ACB3";
const TrackGR="22434C";

var private UIPanel Underlay,Lettering;
var private array<UIBGBox> Blocks;
var private array<UIText> Labels;
var private array<UIImage> Badges;
var private int NB,NL,NI;

simulated function GRVisual Setup(optional name Key)
{
    InitPanel(Key);
    DisableNavigation();
    DisableMouseHit();
    Underlay=Spawn(class'UIPanel',self).InitPanel();
    Lettering=Spawn(class'UIPanel',self).InitPanel();
    Underlay.DisableNavigation();
    Lettering.DisableNavigation();
    return self;
}

static function string Side(bool Ally)
{
    return Ally ? GreenGR : RedGR;
}

static function string Tint(int Value,optional int Threshold=1)
{
    return Value>=Threshold ? GreenGR : (Value<=-Threshold ? RedGR : GoldGR);
}

static function string Crest(bool Ally)
{
    return Ally ? class'UIUtilities_Image'.const.EventQueue_Resistance : class'UIUtilities_Image'.const.EventQueue_Advent;
}

static function string TaskIcon(bool Offensive)
{
    return Offensive ? class'UIUtilities_Image'.const.MissionObjective_DestroyAlienFacility : class'UIUtilities_Image'.const.MissionObjective_ProtectDevice;
}

simulated function StartDraw()
{
    NB=0;
    NL=0;
    NI=0;
}

simulated function FinishDraw(optional bool Fade)
{
    local int I;
    for(I=NB;I<Blocks.Length;++I) Blocks[I].Hide();
    for(I=NL;I<Labels.Length;++I) Labels[I].Hide();
    for(I=NI;I<Badges.Length;++I) Badges[I].Hide();
    if(Fade)
    {
        RemoveTweens();
        AddTweenBetween("_alpha",48,100,0.19);
    }
}

simulated function Block(int PX,int PY,int DX,int DY,string Hex,optional int Opacity=100)
{
    local UIBGBox BG;
    if(DX<=0 || DY<=0) return;
    if(NB==Blocks.Length)
    {
        BG=Spawn(class'UIBGBox',Underlay);
        BG.bAnimateOnInit=false;
        BG.InitBG();
        BG.bHighlightOnMouseEvent=false;
        Blocks.AddItem(BG);
    }
    BG=Blocks[NB++];
    BG.SetPosition(PX,PY);
    BG.SetSize(DX,DY);
    BG.SetOutline(false,Hex);
    BG.SetAlpha(Opacity);
    BG.Show();
}

simulated function PrintGR(int PX,int PY,int Span,string Value,optional int Points=23,optional string Hex="BAEEEE",optional string AlignGR="left")
{
    local UIText T;
    if(Value=="") return;
    if(NL==Labels.Length)
    {
        T=Spawn(class'UIText',Lettering);
        T.bAnimateOnInit=false;
        T.InitText();
        T.DisableNavigation();
        Labels.AddItem(T);
    }
    T=Labels[NL++];
    T.SetPosition(PX,PY);
    T.SetWidth(Span);
    T.SetHTMLText("<p align='"$AlignGR$"'><font size='"$Points$"' color='#"$Hex$"'>"$Value$"</font></p>");
    T.Show();
}

simulated function Badge(int PX,int PY,int Extent,string PathGR,optional string Hex="BAEEEE")
{
    local UIImage Pic;
    if(PathGR=="") return;
    if(NI==Badges.Length)
    {
        Pic=Spawn(class'UIImage',Lettering);
        Pic.bAnimateOnInit=false;
        Pic.InitImage();
        Pic.DisableNavigation();
        Badges.AddItem(Pic);
    }
    Pic=Badges[NI++];
    Pic.SetPosition(PX,PY);
    Pic.SetSize(Extent,Extent);
    Pic.LoadImage(PathGR);
    // A Scaleform color transform flattens multitone rank and faction art.
    // Keep the original texture and tint only the small baseline below it.
    Block(PX+Extent/5,PY+Extent-1,Extent*3/5,2,Hex);
    Pic.Show();
}

simulated function Meter(int PX,int PY,int Span,int Current,int Limit,string Hex,optional int DepthGR=10)
{
    Block(PX,PY,Span,DepthGR,TrackGR);
    if(Limit>0) Block(PX,PY,Span*Clamp(Current,0,Limit)/Limit,DepthGR,Hex);
}

simulated function SplitBar(int PX,int PY,int Span,int Allies,int Enemies,optional int Neutral=0,optional int DepthGR=16)
{
    local int N,A,B;
    N=Allies+Enemies+Neutral;
    if(N<=0) { Block(PX,PY,Span,DepthGR,TrackGR); return; }
    A=Span*Allies/N;
    B=Span*(Allies+Neutral)/N;
    Block(PX,PY,A,DepthGR,GreenGR);
    Block(PX+A,PY,B-A,DepthGR,GoldGR);
    Block(PX+B,PY,Span-B,DepthGR,RedGR);
    if(A>0 && A<Span) Block(PX+A-1,PY,2,DepthGR,InkGR);
    if(B>A && B<Span) Block(PX+B-1,PY,2,DepthGR,InkGR);
}

// Control is a signed score. The pointer is a score, never a territory percentage.
simulated function Territory(int PX,int PY,int Span,int ScoreGR)
{
    SplitBar(PX,PY,Span,75,75,50,12);
    Block(PX+Span*(100-Clamp(ScoreGR,-100,100))/200-3,PY-6,7,24,"FFFFFF");
}

defaultproperties
{
    bAnimateOnInit=false
    bIsNavigable=false
}
