class GRDebrief extends UIScreen dependson(GRWarState);

// Read only. The history view and the return from the Skyranger use the
// same frozen snapshot even if several strategic rounds have since elapsed.
var localized string Review, TitleA6, PersonnelGR, ActiveGR, Prior, Subsequent;
var localized string EnemyLoss, SquadGR, Unattributed, TasksGR, NoData, FieldGR;
var localized string HelpGR, RegionGR, TransferGR, HeldGR, XpGR, OutcomeGR;
var GRWarState.GRDebriefData D;
var GRWarState.GREntry E;
var string PlaceGR;
var GRVisual Art;

const Ice="BAEEEE";
const MutedGR="86B6C0";
const CyanGR="59DBFF";
const Leaf="6CE698";
const DangerGR="FF746B";
const YellowGR="FFDA67";

static function bool Display(GRWarState W)
{
    local XComGameState_WorldRegion Reg;
    local GRDebrief Panel;
    local int I;
    if(W==none || `HQPRES==none || W.LastResultId<=0 || W.LastResult.Kind!=1 ||
        W.Debrief.Battle!=W.LastResultId || W.LastResult.Battle!=W.LastResultId ||
        `SCREENSTACK.GetCurrentScreen().IsA('GRDebrief')) return false;
    I=W.LastResult.RegionIndex;
    if(I<0 || I>=W.Regions.Length) return false;
    Reg=XComGameState_WorldRegion(`XCOMHISTORY.GetGameStateForObjectID(W.Regions[I].WorldRegion.ObjectID));
    Panel=`HQPRES.Spawn(class'GRDebrief',`HQPRES);
    Panel.D=W.Debrief;
    Panel.E=W.LastResult;
    Panel.PlaceGR=Reg==none ? class'GRCommand'.default.Unknown : Reg.GetDisplayName();
    `SCREENSTACK.Push(Panel);
    return true;
}

simulated function string SignedGR(int V)
{
    return (V>0 ? "+" : "") $ V;
}

simulated function string OwnerGR(int V)
{
    if(V>=25) return class'GRCommand'.default.Friend;
    if(V<=-25) return class'GRCommand'.default.Opposition;
    return class'GRCommand'.default.DisputedGR;
}

simulated function Readout(int PX,int PY,int Span,string Key,string Value,string Hue)
{
    Art.PrintGR(PX,PY,Span*2/3,Key,23,MutedGR);
    Art.PrintGR(PX+Span/2,PY-3,Span/2,Value,26,Hue,"right");
}

simulated function Comparison(int PX,int PY,string Key,int OldN,int NewN,int Cap,string Hue)
{
    Art.PrintGR(PX,PY,207,Key,24,Ice);
    Art.PrintGR(PX+204,PY,60,string(OldN),25,MutedGR,"right");
    Art.PrintGR(PX+282,PY,60,string(NewN),25,Hue,"right");
    Art.Meter(PX+370,PY+6,236,OldN,Cap,MutedGR,6);
    Art.Meter(PX+370,PY+17,236,NewN,Cap,Hue,10);
    Art.PrintGR(PX+615,PY,70,SignedGR(NewN-OldN),25,NewN==OldN ? MutedGR : Hue,"right");
}

simulated function Formation(int PX,bool Ally)
{
    local array<string> Calls;
    local int Id,Cap,Lost;
    local string Hue,TeamGR,LabelGR;
    Id=Ally ? E.UnitR : E.UnitA;
    Hue=class'GRVisual'.static.Side(Ally);
    TeamGR=Ally ? class'GRCommand'.default.Friend : class'GRCommand'.default.Opposition;
    Calls=SplitString(Ally ? class'GRCommand'.default.AllyNames : class'GRCommand'.default.FoeNames,",");
    if(Calls.Length>0 && Id>0) LabelGR=Calls[(Id-1)%Calls.Length] @ (1+(Id-1)/Calls.Length);
    Cap=Ally ? D.BeforeR : D.BeforeA;
    Lost=Ally ? E.LostR : E.LostA;
    Art.Block(PX,-332,751,236,"102831");
    Art.Block(PX,-332,751,3,Hue);
    Art.Badge(PX+29,-310,53,class'GRVisual'.static.Crest(Ally),Hue);
    Art.PrintGR(PX+99,-314,432,TeamGR @ "/" @ LabelGR,26,Hue);
    Art.PrintGR(PX+510,-314,209,class'GRCommand'.default.Losses @ Lost,25,Hue,"right");
    Art.PrintGR(PX+203,-267,93,Prior,18,MutedGR,"right");
    Art.PrintGR(PX+301,-267,98,Subsequent,18,Hue,"right");
    Comparison(PX+30,-226,PersonnelGR,Cap,Cap-Lost,Cap,Hue);
    Comparison(PX+30,-166,ActiveGR,Ally ? D.ReadyR : D.ReadyA,Ally ? D.FitR : D.FitA,Cap,Hue);
}

simulated function Breakdown()
{
    local int SquadBar,R;
    Art.Block(-770,-74,751,211,"0D222B");
    Art.PrintGR(-739,-57,550,EnemyLoss,27,DangerGR);
    Art.PrintGR(-171,-65,117,string(E.LostA),38,DangerGR,"right");
    Art.Block(-738,-6,684,18,"24444D");
    if(E.LostA>0)
    {
        SquadBar=684*D.BySquad/E.LostA;
        R=684*(D.BySquad+D.ByMilitia)/E.LostA;
        Art.Block(-738,-6,SquadBar,18,CyanGR);
        Art.Block(-738+SquadBar,-6,R-SquadBar,18,Leaf);
        Art.Block(-738+R,-6,684-R,18,MutedGR);
    }
    Readout(-737,24,313,SquadGR,string(D.BySquad),CyanGR);
    Readout(-382,24,322,class'GRCommand'.default.Friend,string(D.ByMilitia),Leaf);
    Readout(-737,76,679,Unattributed,string(E.LostA-D.BySquad-D.ByMilitia),MutedGR);
    Art.Block(19,-74,751,211,"0D222B");
    Art.PrintGR(50,-57,660,FieldGR,27,Ice);
    Readout(50,-10,683,TasksGR,D.Tasks>0 ? string(D.Completed) @ "/" @ D.Tasks : NoData,CyanGR);
    Readout(50,34,683,class'GRCommand'.default.Survived,string(E.Saved) @ "/" @ D.ReadyR,Leaf);
    Readout(50,79,307,class'GRCommand'.default.Wounds,string(E.Wounded),YellowGR);
    Readout(383,79,350,XpGR,SignedGR(E.Earned),Leaf);
}

simulated function RegionLine(int PY,int V,string CaptionGR)
{
    local string Hue;
    Hue=class'GRVisual'.static.Tint(V,25);
    Art.PrintGR(-738,PY,110,CaptionGR,22,MutedGR);
    Art.Territory(-620,PY+9,301,V);
    Art.PrintGR(-310,PY,75,SignedGR(V),23,Hue,"right");
    Art.PrintGR(-226,PY,175,OwnerGR(V),21,Hue,"right");
}

simulated function Consequences()
{
    local string Winner;
    Art.Block(-770,159,1540,213,"102831");
    Art.Block(0,177,1,175,"34565F");
    Art.PrintGR(-738,177,384,RegionGR @ "/" @ SignedGR(E.Change),26,class'GRVisual'.static.Tint(E.Change));
    Art.PrintGR(-354,180,302,E.Change==0 ? HeldGR : TransferGR,21,MutedGR,"right");
    RegionLine(242,E.Control-E.Change,Prior);
    RegionLine(306,E.Control,Subsequent);
    Art.PrintGR(50,177,688,D.bContinues ? class'GRCommand'.default.Follow : class'GRCommand'.default.Finished,27,Ice);
    if(D.bContinues)
        Readout(50,242,680,class'GRCommand'.default.Score,SignedGR(D.InitialEdge) @ ">" @ SignedGR(D.FinalEdge),class'GRVisual'.static.Tint(D.FinalEdge));
    else
    {
        Winner=D.Victor==0 ? class'GRCommand'.default.Draw : (D.Victor>0 ? class'GRCommand'.default.Friend : class'GRCommand'.default.Opposition);
        Readout(50,242,680,OutcomeGR,Winner,class'GRVisual'.static.Tint(D.Victor));
    }
    Readout(50,306,680,HelpGR,string(6*D.SupportFrom) @ ">" @ (6*D.SupportTo) @ class'GRCommand'.default.Hours,Leaf);
}

simulated function InitScreen(XComPlayerController InitController,UIMovie InitMovie,optional name InitName)
{
    local UIButton LeaveGR;
    local UIX2PanelHeader HeaderGR;
    local string OutcomeText,Hue;
    super.InitScreen(InitController,InitMovie,InitName);
    Art=Spawn(class'GRVisual',self).Setup('GRDebriefArt');
    Art.AnchorCenter();
    Hue=class'GRVisual'.static.Tint(E.Outcome);
    OutcomeText=E.Outcome==0 ? class'GRCommand'.default.Evac : (E.Outcome>0 ? class'GRCommand'.default.Win : class'GRCommand'.default.Fail);
    Art.Block(-820,-467,1640,934,"030E16",98);
    Art.Block(-820,-467,1640,4,Hue);
    Art.Block(-817,-462,1634,99,"112E38");
    Art.Badge(-773,-446,64,class'UIUtilities_Image'.const.EventQueue_Council,Ice);
    HeaderGR=Spawn(class'UIX2PanelHeader',self).InitPanelHeader('GRDebriefHeader',TitleA6,PlaceGR);
    HeaderGR.AnchorCenter();
    HeaderGR.SetPosition(-685,-449);
    HeaderGR.SetHeaderWidth(948);
    Art.PrintGR(291,-443,474,OutcomeText,40,Hue,"right");
    Formation(-770,true);
    Formation(19,false);
    Breakdown();
    Consequences();
    Art.Block(-770,391,1540,2,"39616C");
    Art.PrintGR(-766,410,1110,class'GRCommand'.default.TitleGR @ "/" @ class'GRCommand'.default.ResultTab,22,MutedGR);
    Art.FinishDraw(true);
    LeaveGR=Spawn(class'UIButton',self);
    LeaveGR.InitButton('CloseReport',class'GRCommand'.default.CloseTab,DoneGR);
    LeaveGR.SetResizeToText(true);
    LeaveGR.SetFontSize(23);
    LeaveGR.AnchorCenter();
    LeaveGR.SetPosition(546,405);
}

simulated function DoneGR(UIButton B)
{
    CloseScreen();
}

simulated function bool OnUnrealCommand(int Cmd,int Arg)
{
    if(!CheckInputIsReleaseOrDirectionRepeat(Cmd,Arg)) return true;
    if(Cmd==class'UIUtilities_Input'.const.FXS_KEY_ESCAPE || Cmd==class'UIUtilities_Input'.const.FXS_BUTTON_B)
    {
        CloseScreen();
        return true;
    }
    return super.OnUnrealCommand(Cmd,Arg);
}

defaultproperties
{
    InputState=eInputState_Consume
    bConsumeMouseEvents=true
    bHideOnLoseFocus=true
}
