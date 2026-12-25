class GRCommand extends UIScreen dependson(GRWarState);

// All panels read the same accepted strategy state. No tactical or reward mutations.
var localized string TitleGR;
var localized string MapTab;
var localized string FightTab;
var localized string ArmyTab;
var localized string BookTab;
var localized string ResultTab;
var localized string BackTab;
var localized string CloseTab;
var localized string NextTab;
var localized string PrevTab;
var localized string DetailsTab;
var localized string WarTab;
var localized string Friend;
var localized string Opposition;
var localized string Unclear;
var localized string Fighting;
var localized string Resting;
var localized string Field;
var localized string Intell;
var localized string IntellHint;
var localized string Total;
var localized string Estimate;
var localized string Supply;
var localized string Net;
var localized string Income;
var localized string IndexHint;
var localized string Shift;
var localized string Held;
var localized string LastDays;
var localized string Losses;
var localized string Wounds;
var localized string Win;
var localized string Fail;
var localized string Draw;
var localized string Evac;
var localized string Peace;
var localized string Live;
var localized string Recover;
var localized string Count;
var localized string WaitFor;
var localized string Remain;
var localized string Arrival;
var localized string Hours;
var localized string RoundGR;
var localized string Attack;
var localized string Tech;
var localized string Risk;
var localized string Effects;
var localized string Follow;
var localized string Finished;
var localized string Unknown;
var localized string Archive;
var localized string Before;
var localized string LastOps;
var localized string Inactive;
var localized string Facility;
var localized string Relay;
var localized string Haven;
var localized string NameUnit;
var localized string RankGR;
var localized string Personnel;
var localized string RosterHint;
var localized string W0;
var localized string W1;
var localized string W2;
var localized string A0;
var localized string A1;
var localized string A2;
var localized string Boost;
var localized string AccessHint;
var localized string Fresh;
var localized string Skilled;
var localized string Vet;
var localized string Elite;
var localized string EmptyGR;
var localized string Delay;
var localized string SupplyHint;
var localized string FieldHint;
var localized string TagRF;
var localized string TagAD;
var localized string TagNone;
var localized string LocalHint;
var localized string StatWin;
var localized string Survived;
var localized string DeployClosed;
var localized string HourAgo;
var localized string LastDrop;
var localized string Score;
var localized string BattleRole;
var localized string TotalGR;
var localized string DaysAgo;
var localized string WarTip;

var localized string Verified;
var localized string PushGR;
var localized string HoldGR;
var localized string DisputedGR;
var localized string Replenish;
var localized string BalanceGR;
var localized string TrendGR;
var localized string ChangeGR;
var localized string TotalWorld;
var localized string TeamLog;
var localized string RecordGR;
var localized string WoundedGR;
var localized string FitnessGR;
var localized string FinalGR;
var localized string InMemory;
var localized string NoStack;
var localized string FallGR;
var localized string GainGR;
var localized string LineGR;
var localized string SupportGR;
var localized string StandBy;
var localized string Filled;
var localized string MusterLimitGR;
var localized string RecruitGR;
var localized string PowerGR;
var localized string UniformGR;
var localized string TierGR;
var localized string AllyNames;
var localized string FoeNames;
var localized string StrengthHint;
var localized string RoundLoss;
var localized string RegionGR;
var localized string NoContactGR;
var localized string ArchiveGR;
var localized string ListHint;
var localized string ChangeHint;
var localized string StalledGR;
var localized string HistoryGR;
var localized string ConditionGR;
var localized string TrooperKit;
var localized string NoPersonalGR;
var localized string DeadHint;
var localized string SinceGR;
var localized string FrontGR;
var localized string NextGR;
var localized string DeltaGR;
var localized string CampaignGR, PacketGR, ChannelGR, LiaisonGR, PenaltyGR, UnansweredGR;
var localized string HackGR, RecoveryGR, BlockGR, SampleGR, SourceGR, WindowGR;
var localized string TurnGR, ForecastGR, GrantGR, OneShotGR, TimeSavedGR;
var localized string InfluenceHint, MissionHint, SignalGR, NetworkGR, NetHintGR;
var localized string CoolGR, UnreadyGR, SituationGR, ContactHintGR;
var localized string StandingGR, PointGR, DeadlineGR, ReturnGR, DropRuleGR;
var UIButton CampaignLink;

const Forest="6CE698";
const AlienRed="FF746B";
const AmberGR="FFDA67";
const AquaGR="BAEEEE";
const GrayGR="84B8C0";
const BlueGR="112E38";

struct GRLine
{
    var string Title,Note,IconPath,Tone;
    var int Target,Amount,MaxValue;
};

var GRWarState W;
var int View, RegionIndex, ForceID, OffsetGR, RowCount, ActiveBattle;
var bool OnlyBattles, FromMap, FallenView, AllFallen, FromArmy;
var UIButton Rows[8], Tabs[6], Prev, More, Go, ReturnBtn, Leave;
var UIX2PanelHeader Headline;
var GRVisual FrameGR, RailGR, PageGR;
var array<GRLine> ItemsGR;
var array<string> CallsR,CallsA;
var string HeadingGR,HintGR;
var int SelectedGR;

static function Display()
{
    local GRCommand Panel;
    local UIScreen Host;
    local GRWarState StateGR;
    if(`HQPRES==none || `XCOMHQ==none || `XCOMHQ.IsCurrentlyInFlight()) return;
    Host=`SCREENSTACK.GetCurrentScreen();
    if(Host==none || (!Host.IsA('UIStrategyMap') && !Host.IsA('UIFacilityGrid'))) return;
    StateGR=class'X2DownloadableContentInfo_MarvinGlobalResistance'.static.FindWar();
    if(StateGR==none || StateGR.SchemaVersion!=2 || StateGR.Sectors.Length==0 ||
        StateGR.Regions.Length!=StateGR.Sectors.Length) return;
    Panel=`HQPRES.Spawn(class'GRCommand',`HQPRES);
    Panel.W=StateGR;
    Panel.FromMap=Host.IsA('UIStrategyMap');
    `SCREENSTACK.Push(Panel);
}

simulated function UIButton MakeButton(string LabelGR,int PosX,int PosY)
{
    local UIButton B;
    B=Spawn(class'UIButton',self);
    B.InitButton(name("GRAction"$(PosX+900)$"x"$(PosY+500)),LabelGR,ClickGR);
    B.SetResizeToText(true);
    B.SetFontSize(23);
    B.AnchorCenter();
    B.SetPosition(PosX,PosY);
    return B;
}

simulated function InitScreen(XComPlayerController InitController,UIMovie InitMovie, optional name InitName)
{
    local int I;
    super.InitScreen(InitController,InitMovie,InitName);
    CallsR=SplitString(AllyNames,",");
    CallsA=SplitString(FoeNames,",");
    FrameGR=Spawn(class'GRVisual',self).Setup('GRFrame');
    FrameGR.AnchorCenter();
    FrameGR.Block(-820,-467,1640,934,"030E16",97);
    FrameGR.Block(-820,-467,1640,4,AquaGR);
    FrameGR.Block(-817,-462,1634,88,BlueGR);
    FrameGR.Badge(-782,-450,64,class'GRVisual'.static.Crest(true),Forest);
    FrameGR.Block(-786,-298,624,672,"0D222B");
    FrameGR.Block(-147,-298,933,672,"091D27");
    FrameGR.Block(-786,390,1572,2,"39616C");
    FrameGR.Block(-786,-298,624,3,GrayGR);
    FrameGR.Block(-147,-298,933,3,AquaGR);
    Headline=Spawn(class'UIX2PanelHeader',self).InitPanelHeader('GRHeader',TitleGR,WarTab);
    Headline.AnchorCenter();
    Headline.SetPosition(-700,-452);
    Headline.SetHeaderWidth(1160);
    Headline.DisableNavigation();
    RailGR=Spawn(class'GRVisual',self).Setup('GRRail');
    RailGR.AnchorCenter();
    PageGR=Spawn(class'GRVisual',self).Setup('GRDetails');
    PageGR.AnchorCenter();
    PageGR.SetPosition(-117,-278);
    Tabs[0]=MakeButton(MapTab,-775,-353);
    Tabs[1]=MakeButton(FightTab,-548,-353);
    Tabs[2]=MakeButton(ArmyTab,-306,-353);
    Tabs[3]=MakeButton(BookTab,10,-353);
    Tabs[4]=MakeButton(ResultTab,240,-353);
    Tabs[5]=MakeButton(ArchiveGR,520,-353);
    for(I=0;I<8;++I)
    {
        Rows[I]=MakeButton(" ",-707,-219+I*66);
        Rows[I].SetFontSize(22);
    }
    Prev=MakeButton(PrevTab,-760,318);
    More=MakeButton(NextTab,-350,318);
    Go=MakeButton(DetailsTab,488,410);
    CampaignLink=MakeButton(CampaignGR,-748,142);
    Leave=MakeButton(CloseTab,538,-435);
    ReturnBtn=MakeButton(BackTab,-769,410);
    SelectedGR=-1;
    RenderGR();
}

simulated function string Tone(int Value,optional int Bound=1)
{
    return class'GRVisual'.static.Tint(Value,Bound);
}

simulated function string Team(bool Ally)
{
    return Ally ? Forest : AlienRed;
}

simulated function string Emblem(bool Ally)
{
    return class'GRVisual'.static.Crest(Ally);
}

simulated function string CallGR(int Id,bool Ally)
{
    local int N;
    N=Ally ? CallsR.Length : CallsA.Length;
    if(N==0 || Id<=0) return NameUnit;
    return (Ally ? CallsR[(Id-1)%N] : CallsA[(Id-1)%N]) @ (1+(Id-1)/N);
}

simulated function TitleLine(string Value,optional string TintGR="BAEEEE")
{
    PageGR.PrintGR(0,-2,870,Caps(Value),33,TintGR);
    PageGR.Block(0,47,870,2,"38646B");
}

simulated function BandGR(int PY,string Value,optional string Hex="BAEEEE")
{
    PageGR.Block(0,PY,870,37,BlueGR);
    PageGR.Block(0,PY,5,37,Hex);
    PageGR.PrintGR(16,PY+3,842,Caps(Value),22,Hex);
}

simulated function PairGR(int PY,string Key,string Value,optional string Hex="BAEEEE")
{
    PageGR.PrintGR(0,PY,470,Key,23,GrayGR);
    PageGR.PrintGR(407,PY,462,Value,24,Hex,"right");
}

simulated function AddRow(string Value,int Target,string Note,string IconPath,string Hex,optional int Amount=0,optional int Limit=0)
{
    local GRLine EntryGR;
    EntryGR.Title=Value;
    EntryGR.Target=Target;
    EntryGR.Note=Note;
    EntryGR.IconPath=IconPath;
    EntryGR.Tone=Hex;
    EntryGR.Amount=Amount;
    EntryGR.MaxValue=Limit;
    ItemsGR.AddItem(EntryGR);
}

simulated function string SignGR(int Value)
{
    return (Value>0 ? "+" : "") $ Value;
}

simulated function string LocationGR(int I)
{
    local XComGameState_WorldRegion Reg;
    Reg=XComGameState_WorldRegion(`XCOMHISTORY.GetGameStateForObjectID(W.Regions[I].WorldRegion.ObjectID));
    if(Reg==none) return Unknown;
    return Reg.GetDisplayName();
}

simulated function string Holder(int V)
{
    return V>=25 ? TagRF : (V<=-25 ? TagAD : TagNone);
}

simulated function string Gear()
{
    local int A,B;
    A=class'GRFronts'.static.WeaponTier();
    B=class'GRFronts'.static.ArmorTier();
    return (A==2 ? W2 : (A==1 ? W1 : W0)) $ " / " $ (B==2 ? A2 : (B==1 ? A1 : A0));
}

simulated function string ResultName(int Value,optional bool XCom)
{
    return Value>0 ? Win : (Value<0 ? Fail : (XCom ? Evac : Draw));
}

simulated function string Band(int Value)
{
    return string(Value/5*5) $ "-" $ (Value/5*5+4);
}

simulated function GRWarState.GRFormation ForceAt(int I,int Slot)
{
    if(Slot==0) return W.Regions[I].Resistance;
    if(Slot==1) return W.Sectors[I].Militia.Reserve;
    if(Slot==2) return W.Regions[I].Advent;
    return W.Sectors[I].Garrison.Reserve;
}

simulated function GRMissionSite CurrentSite()
{
    local GRMissionSite Site;
    if(!FromMap || RegionIndex<0 || RegionIndex>=W.Regions.Length || W.Regions[RegionIndex].Site.ObjectID<=0) return none;
    Site=GRMissionSite(`XCOMHISTORY.GetGameStateForObjectID(W.Regions[RegionIndex].Site.ObjectID));
    if(Site!=none && Site.ConflictId==ActiveBattle && Site.IsLive()) return Site;
    return none;
}

simulated function string Reason(GRWarState.GREntry E)
{
    if(E.Kind==10) return ChannelGR;
    if(E.Kind==9) return LiaisonGR;
    if(E.Kind==8) return PacketGR;
    if(E.Kind==7) return UnansweredGR;
    if(E.Kind==6) return RecoveryGR;
    if(E.Kind==5) return HackGR;
    if(E.Kind==4) return Haven;
    if(E.Kind==3) return Relay;
    if(E.Kind==2) return Facility;
    if(E.Kind==1) return BattleRole;
    return ResultName(E.Outcome);
}

simulated function StrengthGR(int PY,int R,int A,optional string LeftGR="",optional string RightGR="")
{
    PageGR.Badge(0,PY,50,Emblem(true),Forest);
    PageGR.Badge(817,PY,50,Emblem(false),AlienRed);
    PageGR.PrintGR(60,PY+6,364,Friend @ (LeftGR=="" ? string(R) : LeftGR),29,Forest);
    PageGR.PrintGR(439,PY+6,367,Opposition @ (RightGR=="" ? string(A) : RightGR),29,AlienRed,"right");
    if(LeftGR=="") PageGR.SplitBar(0,PY+58,868,R,A);
}

simulated function Overview()
{
    local int I,NR,NA,DR,DA,RR,RA,CR,CA,Won,Lost,Amount,Known,Active,LowR,LowA,Spread;
    local int LiveR,LiveA,N,MaxDiff,DX,V;
    local GRWarState.GRRegion R;
    local GRWarState.GRSector S;
    local GRReceipt Receipt;
    local string Note,IconGR,ColorGR;
    local bool Seen,BusyGR;

    for(I=0;I<W.Regions.Length;++I)
    {
        R=W.Regions[I];
        S=W.Sectors[I];
        Seen=W.Contact(I);
        BusyGR=Seen ? R.ConflictId>0 : S.ReportBattle;
        if(Seen)
        {
            ++Known;
            NR+=R.Resistance.Strength+S.Militia.Reserve.Strength;
            NA+=R.Advent.Strength+S.Garrison.Reserve.Strength;
            RR+=S.Militia.Reserve.Strength;
            RA+=S.Garrison.Reserve.Strength;
            LiveR+=W.Ready(R.Resistance.Id)+W.Ready(S.Militia.Reserve.Id);
            LiveA+=W.Ready(R.Advent.Id)+W.Ready(S.Garrison.Reserve.Id);
            if(R.Control>=25) ++CR;
            if(R.Control<=-25) ++CA;
            DR+=S.DeadR;
            DA+=S.DeadA;
            Won+=S.Victories;
            Lost+=S.Defeats;
            V=R.Control;
            Note=(BusyGR ? (R.bResistanceInitiated ? PushGR : HoldGR) : Holder(V)) @ SignGR(V);
        }
        else
        {
            V=S.ReportControl*25;
            Note="~ " $ Holder(V) @ (BusyGR ? Fighting : "");
            LowR+=(S.ReportR/5)*5;
            LowA+=(S.ReportA/5)*5;
            Spread+=4;
        }
        if(BusyGR) ++Active;
        else if(OnlyBattles) continue;
        ColorGR=Tone(V,25);
        IconGR=Abs(V)<25 ? class'UIUtilities_Image'.const.EventQueue_Council : Emblem(V>0);
        if(BusyGR) IconGR=Seen ? class'GRVisual'.static.TaskIcon(R.bResistanceInitiated) : class'UIUtilities_Image'.const.MissionIcon_GOPS;
        AddRow(LocationGR(I),I,Note,IconGR,ColorGR,Seen ? int(Abs(V)) : 0,Seen ? 100 : 0);
    }
    HeadingGR=OnlyBattles ? FightTab : MapTab;
    TitleLine(WarTab @ Known $ "/" $ W.Regions.Length);
    StrengthGR(57,NR,NA);
    PageGR.PrintGR(0,142,402,Live @ LiveR @ "   /   " @ Resting @ RR,23,Forest);
    PageGR.PrintGR(448,142,420,Live @ LiveA @ "   /   " @ Resting @ RA,23,AlienRed,"right");
    PageGR.PrintGR(0,179,423,SinceGR @ DR $ " / " $ DA,22);
    PageGR.PrintGR(424,179,444,StatWin @ Won $ " / " $ Lost,22,AquaGR,"right");
    BandGR(222,Shift @ "  /  " @ LocalHint);
    PageGR.SplitBar(0,277,868,CR,CA,Known-CR-CA,19);
    PageGR.PrintGR(0,302,280,Friend @ CR,23,Forest);
    PageGR.PrintGR(278,302,312,DisputedGR @ (Known-CR-CA),23,AmberGR,"center");
    PageGR.PrintGR(590,302,278,Opposition @ CA,23,AlienRed,"right");
    PageGR.PrintGR(0,351,365,TrendGR,25);
    PageGR.PrintGR(0,388,374,FightTab @ Active,22,Active>0 ? AmberGR : AquaGR);
    PageGR.Block(370,391,496,2,GrayGR);
    N=0;
    MaxDiff=Max(1,W.Rules.ControlDelta);
    for(I=W.Journal.Length-1;I>=0 && N<16;--I)
    {
        if(W.Journal[I].Kind!=0 || !W.Contact(W.Journal[I].RegionIndex)) continue;
        V=W.Journal[I].Change;
        DX=Max(3,Min(33,Abs(V)*33/MaxDiff));
        PageGR.Block(839-N*31,V>0 ? 391-DX : 393,24,DX,Tone(V));
        ++N;
    }
    PageGR.PrintGR(360,431,510,N==0 ? EmptyGR : ChangeHint,20,GrayGR,"right");
    BandGR(468,Supply @ "   /   " @ IndexHint);
    PageGR.PrintGR(0,513,425,SupplyHint,23);
    PageGR.PrintGR(436,506,167,SignGR(W.Rate()) $ "%",32,W.Rate()==0 ? AquaGR : Tone(W.Rate()));
    PageGR.Meter(605,525,260,Abs(W.Rate()),W.Rate()>=0 ? W.Rules.Bonus : W.Rules.Penalty,Tone(W.Rate()));
    Receipt=GRReceipt(`XCOMHISTORY.GetSingleGameStateObjectForClass(class'GRReceipt',true));
    if(Receipt!=none && Receipt.ReadAmount(Amount))
        PairGR(555,LastDrop,Receipt.BaseNet @ SignGR(Amount-Receipt.BaseNet) @ "=" @ Amount);
    else PairGR(555,LastDrop,Unknown,GrayGR);
    if(Spread>0)
        PairGR(596,TotalWorld,"~"$(NR+LowR)$"-"$(NR+LowR+Spread)$"  /  "$(NA+LowA)$"-"$(NA+LowA+Spread),AmberGR);
    else PairGR(596,Held,W.Dominant==0 ? StalledGR : (W.Dominant>0 ? Friend : Opposition),Tone(W.Dominant));
    Go.SetText(CampaignGR);
    Go.Show();
    HintGR=Active==0 ? Peace : LocalHint;
}

simulated function ForceRow(int I,int Slot,optional bool WithPlace)
{
    local GRWarState.GRFormation F;
    local string Duty;
    local int N;
    F=ForceAt(I,Slot);
    N=W.Ready(F.Id);
    Duty=WithPlace ? LocationGR(I) : (Slot%2==0 ? Field : Resting);
    AddRow(CallGR(F.Id,Slot<2),I*4+Slot,Duty @ N$"/"$F.Strength,Emblem(Slot<2),Team(Slot<2),N,W.Rules.Capacity);
}

simulated function RegionPage()
{
    local int I,J,A,B,P,LeftTime;
    local XComGameState_WorldRegion Reg;
    local GRWarState.GRRegion R;
    local GRWarState.GRSector S;
    local GRMissionSite Site;
    local float Distance,Speed;
    I=RegionIndex;
    R=W.Regions[I];
    S=W.Sectors[I];
    HeadingGR=ArmyTab;
    TitleLine(LocationGR(I));
    if(!W.Contact(I))
    {
        HeadingGR=NoContactGR;
        BandGR(79,Intell,AmberGR);
        StrengthGR(142,0,0,"~"$Band(S.ReportR),"~"$Band(S.ReportA));
        PairGR(237,Shift,Holder(S.ReportControl*25),Tone(S.ReportControl));
        PairGR(300,FightTab,S.ReportBattle ? Fighting : Peace,AmberGR);
        PairGR(365,Delay,string((W.Step-S.IntelStep)*6));
        HintGR=IntellHint;
        return;
    }
    Reg=XComGameState_WorldRegion(`XCOMHISTORY.GetGameStateForObjectID(R.WorldRegion.ObjectID));
    for(J=0;J<4;++J) ForceRow(I,J);
    A=W.Ready(R.Resistance.Id);
    B=W.Ready(R.Advent.Id);
    PairGR(59,Verified @ " / " @ Shift,Holder(R.Control) @ SignGR(R.Control),Tone(R.Control,25));
    PageGR.Territory(0,108,868,R.Control);
    PageGR.PrintGR(0,133,285,Friend @ "+100",21,Forest);
    PageGR.PrintGR(293,133,280,Unclear,21,AmberGR,"center");
    PageGR.PrintGR(589,133,279,Opposition @ "-100",21,AlienRed,"right");
    BandGR(183,FrontGR @ "  /  " @ BalanceGR);
    StrengthGR(229,A,B);
    PairGR(315,Resting,S.Militia.Reserve.Strength @ "/" @ S.Garrison.Reserve.Strength);
    if(R.ConflictId>0)
    {
        P=class'GRFronts'.static.Outlook(W,R);
        PageGR.Badge(0,358,43,class'GRVisual'.static.TaskIcon(R.bResistanceInitiated),AmberGR);
        PageGR.PrintGR(55,362,406,(R.bResistanceInitiated ? PushGR : HoldGR) @ "   /   " @ RoundGR @ R.CombatRound $ "/" $ W.Rules.Rounds,24,AmberGR);
        PageGR.PrintGR(462,362,406,RoundLoss @ Max(0,S.StartR-R.Resistance.Strength) @ "/" @ Max(0,S.StartA-R.Advent.Strength),23,AquaGR,"right");
        PairGR(405,Estimate,P>1 ? Friend : (P< -1 ? Opposition : Unknown),Tone(P,2));
        LeftTime=class'GRFronts'.static.WindowHours(W,R);
        PageGR.PrintGR(0,447,474,Remain @ LeftTime @ Hours,22);
        ActiveBattle=R.ConflictId;
        Site=CurrentSite();
        if(Site!=none)
        {
            Speed=`XCOMHQ.MaxSpeedFlying;
            Distance=`XCOMHQ.GetDistance(`XCOMHQ.Get2DLocation(),`XCOMHQ.GetClosestWrappedCoordinate(`XCOMHQ.Get2DLocation(),Site.Get2DLocation()));
            if(Speed>0) PageGR.PrintGR(467,447,399,Arrival @ Max(1,FCeil(1.414*Distance/Speed*`XCOMHQ.InFlightTimeScale/3600.0)) @ Hours,22,AmberGR,"right");
            Go.SetText(DetailsTab);
            Go.Show();
        }
        PageGR.Meter(0,486,868,LeftTime,W.Rules.Rounds*6,AmberGR,7);
        HintGR=Site==none ? (FromMap ? DeployClosed : AccessHint) : Risk;
    }
    else
    {
        BandGR(363,Peace);
        PairGR(418,StatWin,S.Victories @ "/" @ S.Defeats);
        HintGR=StrengthHint;
    }
    PairGR(512,Income,string(Reg.GetSupplyDropReward()));
    P=class'GRInfluence'.static.ControlRate(R.Control);
    PairGR(550,FieldHint,SignGR(Clamp(P+class'GRInfluence'.static.LocalRate(W,I),-30,50)) $ "%  /  " $ SignGR(class'GRInfluence'.static.ControlRate(-R.Control)) $ "%");
    if(S.DisruptedUntil>W.Step) PageGR.PrintGR(0,597,428,Opposition @ Inactive @ (S.DisruptedUntil-W.Step)*6 @ Hours,22,AlienRed);
    if(S.SupportedUntil>W.Step) PageGR.PrintGR(425,597,444,Boost @ (S.SupportedUntil-W.Step)*6 @ Hours,22,Forest,"right");
    else if(class'GRInfluence'.static.LocalRate(W,I)<0)
        PageGR.PrintGR(425,597,444,PenaltyGR @ SignGR(class'GRInfluence'.static.LocalRate(W,I)) $ "%",22,AlienRed,"right");
}
simulated function ArmyPage()
{
    local int I,J,N,A,B,LR,LA;
    local GRWarState.GRFormation F;
    HeadingGR=ArmyTab;
    for(I=0;I<W.Regions.Length;++I)
    {
        if(!W.Contact(I)) continue;
        ++N;
        for(J=0;J<4;++J)
        {
            F=ForceAt(I,J);
            if(J<2) A+=W.Ready(F.Id);
            else B+=W.Ready(F.Id);
            ForceRow(I,J,true);
        }
    }
    TitleLine(ArmyTab @ ItemsGR.Length);
    BandGR(71,BalanceGR);
    StrengthGR(127,A,B);
    PairGR(231,Field,string(N*2));
    PairGR(274,Resting,string(N*2));
    for(I=W.Journal.Length-1;I>=0;--I)
    {
        if(W.Step-W.Journal[I].AtStep>=120) break;
        // A tactical intervention can also close the battle. Only the
        // resolution carries the combined toll, so never add both records.
        if(W.Journal[I].Kind!=0 || !W.Contact(W.Journal[I].RegionIndex)) continue;
        LR+=W.Journal[I].LostR;
        LA+=W.Journal[I].LostA;
    }
    BandGR(336,RoundLoss @ "  /  " @ LastDays);
    PairGR(391,Friend @ LR,Opposition @ LA);
    PageGR.SplitBar(0,438,867,LR,LA);
    BandGR(492,Tech);
    PairGR(546,Friend,Gear(),Forest);
    PairGR(591,PowerGR,string(class'GRFronts'.static.ForceLevel()),AlienRed);
    HintGR=StrengthHint;
}

simulated function string Grade(int XP)
{
    return XP>=12 ? Elite : (XP>=8 ? Vet : (XP>=4 ? Skilled : Fresh));
}

simulated function string StripesGR(int XP)
{
    return class'UIUtilities_Image'.static.GetRankIcon(Clamp(XP/4,0,3),'');
}

simulated function string KitGR(bool Ally)
{
    return Ally ? Gear() : (TrooperKit @ "M" $ (class'GRFronts'.static.EnemyTier()+1));
}

simulated function UnitHistory(int Id,bool Ally,int PY,int Limit)
{
    local int I,N,V;
    local GRWarState.GREntry E;
    BandGR(PY,TeamLog);
    PY+=48;
    for(I=W.Journal.Length-1;I>=0 && N<Limit;--I)
    {
        E=W.Journal[I];
        if(E.Kind!=0 || (E.UnitR!=Id && E.UnitA!=Id)) continue;
        V=Ally ? E.Outcome : -E.Outcome;
        PageGR.Block(0,PY+6,10,19,Tone(V));
        PageGR.PrintGR(24,PY,232,ResultName(V),23,Tone(V));
        PageGR.PrintGR(261,PY,293,RoundLoss @ (Ally ? E.LostR : E.LostA),22);
        PageGR.PrintGR(570,PY,298,(W.Step-E.AtStep)*6 @ HourAgo,22,GrayGR,"right");
        PY+=38;
        ++N;
    }
    if(N==0) PageGR.PrintGR(0,PY,865,EmptyGR,23,GrayGR);
}

simulated function DivisionGR()
{
    local int Slot,Credit,N,K,Limit;
    local bool Ally,ReserveGR;
    local string Duty;
    local GRWarState.GRFormation F;
    local GRWarState.GRWing Wing;
    Slot=ForceID%4;
    Ally=Slot<2;
    ReserveGR=Slot%2==1;
    F=ForceAt(RegionIndex,Slot);
    N=W.Ready(F.Id);
    if(Ally) Wing=W.Sectors[RegionIndex].Militia;
    else Wing=W.Sectors[RegionIndex].Garrison;
    Limit=W.Rules.Capacity;
    if (Ally && W.bOccupiedStart)
        Limit=class'GRFronts'.static.Muster(W,W.Regions[RegionIndex],W.Sectors[RegionIndex],
            class'GRFronts'.static.WeaponTier()+class'GRFronts'.static.ArmorTier(),
            class'GRFronts'.static.LiberatedCount(W));
    Credit=ReserveGR ? Wing.ReserveCredit : Wing.LineCredit;
    Duty=ReserveGR ? SupportGR : LineGR;
    if(!ReserveGR && W.Regions[RegionIndex].ConflictId>0)
        Duty @= " / " @ ((int(W.Regions[RegionIndex].bResistanceInitiated)==int(Ally)) ? PushGR : HoldGR);
    else if(F.Strength==0) Duty @= " / " @ StandBy;
    PageGR.Badge(0,0,96,Emblem(Ally),Team(Ally));
    PageGR.PrintGR(113,0,742,Caps(CallGR(F.Id,Ally)) @ "  /  " @ LocationGR(RegionIndex),32,Team(Ally));
    PageGR.PrintGR(113,52,742,Duty,24);
    PageGR.PrintGR(0,125,410,Count @ F.Strength $ "/" $ W.Rules.Capacity,25);
    PageGR.PrintGR(463,125,401,Live @ N $ "/" $ F.Strength,25,Team(Ally));
    PageGR.Meter(0,169,404,F.Strength,W.Rules.Capacity,AquaGR,15);
    PageGR.Meter(463,169,404,N,F.Strength,Team(Ally),15);
    PairGR(213,Losses @ F.Losses,RecruitGR @ F.Recruits);
    K=F.Strength>=Limit ? 600 : Credit;
    if (Limit < W.Rules.Capacity)
        PageGR.PrintGR(0,263,392,MusterLimitGR @ Limit,23);
    else
        PageGR.PrintGR(0,263,392,F.Strength>=Limit ? Filled : Replenish,23);
    PageGR.Meter(392,274,476,K,600,Team(Ally));
    PairGR(315,UniformGR,KitGR(Ally));
    UnitHistory(F.Id,Ally,381,5);
    HintGR=ListHint;
}

simulated function ShowMember(int Index)
{
    local GRWarState.GRMember M;
    local int RankStep;
    local string StateGR,Hex;
    local bool Ally;
    Ally=ForceID%4<2;
    M=W.Roster[Index];
    RankStep=Min(3,M.Experience/4);
    Hex=Team(Ally);
    TitleLine(RecordGR);
    PageGR.Block(0,77,152,152,BlueGR);
    PageGR.Badge(18,94,116,StripesGR(M.Experience),Hex);
    PageGR.PrintGR(185,74,677,M.FirstName @ M.LastName,37);
    PageGR.PrintGR(185,129,682,Grade(M.Experience) @ "   /   " @ CallGR(M.Formation,Ally),25,Hex);
    PageGR.PrintGR(185,174,681,LocationGR(RegionIndex),23,GrayGR);
    PageGR.PrintGR(0,252,238,M.Experience @ "XP",28,Hex);
    PageGR.PrintGR(212,252,650,RankStep==3 ? FinalGR : (NextGR @ Grade(4*RankStep+4) @ " / " @ (4*RankStep+4) @ "XP"),24,AquaGR,"right");
    PageGR.Meter(0,301,862,RankStep==3 ? 4 : M.Experience%4,4,Hex,14);
    StateGR=M.Wounds==0 ? FitnessGR : ((M.Unavailable ? Inactive : WoundedGR) @ " / " @ M.Wounds*6 @ Hours);
    PairGR(340,ConditionGR,StateGR,M.Wounds>0 ? AmberGR : Forest);
    PairGR(391,UniformGR,KitGR(Ally));
    UnitHistory(M.Formation,Ally,462,3);
    HintGR=NoPersonalGR;
}

simulated function PersonPage()
{
    local int I;
    local GRWarState.GRMember M;
    local GRWarState.GRFormation F;
    F=ForceAt(RegionIndex,ForceID%4);
    Go.SetText(FallenView ? Personnel : ArchiveGR);
    Go.Show();
    if(FallenView) { MemorialGR(); return; }
    HeadingGR=Personnel;
    for(I=0;I<W.Roster.Length;++I)
    {
        M=W.Roster[I];
        if(M.Formation!=F.Id) continue;
        AddRow(M.FirstName @ M.LastName,I,M.Wounds>0 ? ((M.Unavailable ? Inactive : Recover) @ M.Wounds*6 @ Hours) : (Grade(M.Experience) @ M.Experience @ "XP"),
            StripesGR(M.Experience),M.Wounds>0 ? AmberGR : Team(ForceID%4<2),Min(12,M.Experience),12);
    }
    if(SelectedGR>=0 && SelectedGR<W.Roster.Length && W.Roster[SelectedGR].Formation==F.Id) ShowMember(SelectedGR);
    else DivisionGR();
}

// Look up the actual side and region, including formations that no longer
// exist. Never infer ownership from a serial number or expose unknown sectors.
simulated function int LookupGR(int Id,int BattleID,out int Allied)
{
    local int I,J;
    local GRWarState.GREntry E;
    for(I=0;I<W.Regions.Length;++I)
    {
        for(J=0;J<4;++J)
        {
            if(ForceAt(I,J).Id!=Id) continue;
            Allied=int(J<2);
            return I;
        }
    }
    for(I=W.Journal.Length-1;I>=0;--I)
    {
        E=W.Journal[I];
        if(E.Battle!=BattleID || (E.UnitR!=Id && E.UnitA!=Id)) continue;
        Allied=int(E.UnitR==Id);
        return E.RegionIndex;
    }
    return -1;
}

simulated function MemorialGR()
{
    local int I,J,Id;
    local int Allied;
    local GRWarState.GRMemorial K;
    HeadingGR=ArchiveGR;
    if(!AllFallen) Id=ForceAt(RegionIndex,ForceID%4).Id;
    for(I=W.Fallen.Length-1;I>=0;--I)
    {
        K=W.Fallen[I];
        if(!AllFallen && K.Formation!=Id) continue;
        J=LookupGR(K.Formation,K.Battle,Allied);
        if(J<0 || !W.Contact(J)) continue;
        AddRow(K.Soldier,I,CallGR(K.Formation,Allied!=0),StripesGR(K.XP),Team(Allied!=0));
    }
    TitleLine(InMemory,AmberGR);
    HintGR=DeadHint;
    if(ItemsGR.Length==0)
    {
        PageGR.Badge(378,172,114,Emblem(true),AmberGR);
        PageGR.PrintGR(0,339,862,EmptyGR,26,GrayGR,"center");
        return;
    }
    if(SelectedGR<0) SelectedGR=ItemsGR[OffsetGR].Target;
    K=W.Fallen[SelectedGR];
    J=LookupGR(K.Formation,K.Battle,Allied);
    PageGR.Badge(370,87,126,StripesGR(K.XP),AmberGR);
    PageGR.PrintGR(0,245,868,K.Soldier,38,"FFFFFF","center");
    PageGR.PrintGR(0,310,868,Grade(K.XP) @ "  /  " @ K.XP @ "XP",24,AmberGR,"center");
    PageGR.Block(120,387,628,2,GrayGR);
    PageGR.PrintGR(0,429,868,CallGR(K.Formation,Allied!=0) @ "  /  " @ LocationGR(J),26,Team(Allied!=0),"center");
    PageGR.PrintGR(0,492,868,Fighting @ K.Battle @ "   /   " @ (W.Step-K.AtStep)*6 @ HourAgo,23,GrayGR,"center");
}
simulated function string OriginGR(int K)
{
    local GRWarState.GREntry Cause;
    if(K==0) return Unknown;
    Cause.Kind=K;
    return Reason(Cause);
}

simulated function string ClockGR(int Steps)
{
    if(Steps<=0) return "0" @ Hours;
    return string((Steps-1)*6+class'GRFronts'.static.HoursLeft(W)) @ Hours;
}

simulated function OperationGR(GRWarState.GREntry E)
{
    local string Hue,Value;
    local int N,LeftGR;
    Hue=Tone(E.Outcome);
    PageGR.Badge(0,137,71,class'UIUtilities_Image'.const.EventQueue_Council,Hue);
    if(E.Kind>=8)
    {
        if(E.Kind==8) Value=GrantGR @ SignGR(E.Earned);
        if(E.Kind==9) Value=TimeSavedGR @ E.Earned @ Hours;
        if(E.Kind==10) Value=SignGR(E.Earned) @ TurnGR;
        PageGR.PrintGR(99,151,748,Value,31,Forest);
        BandGR(247,E.Kind==10 ? MissionHint : OneShotGR);
        if(E.Kind==8)
        {
            PairGR(317,Fighting,string(E.Battle));
            PairGR(381,Shift,SignGR(E.Control),Tone(E.Control,25));
            PageGR.Territory(0,446,864,E.Control);
        }
        else PairGR(319,SourceGR,E.Kind==9 ? LiaisonGR : NetworkGR);
        return;
    }
    PageGR.PrintGR(99,151,755,E.Kind==7 ? UnansweredGR : ResultName(E.Outcome,true),31,Hue);
    if(E.Earned<=0) { BandGR(247,NoStack,GrayGR); return; }
    if(E.Outcome<=0)
    {
        N=E.Outcome<0 ? W.FailedRate : W.EvacuatedRate;
        Value=PenaltyGR @ SignGR(-N) @ PointGR;
    }
    else if(E.Kind==4 || E.Kind==6) Value=Boost @ "+30" @ PointGR;
    else Value=Opposition @ Inactive @ E.Wounded;
    BandGR(247,Value,Hue);
    PairGR(311,WindowGR,string(E.Earned*6) @ Hours);
    LeftGR=Max(0,E.AtStep+E.Earned-W.Step);
    PairGR(371,DeadlineGR,ClockGR(LeftGR),LeftGR>0 ? Hue : GrayGR);
    PageGR.Meter(0,427,864,LeftGR,E.Earned,Hue,14);
    if(W.Contact(E.RegionIndex))
    {
        PairGR(486,Shift,SignGR(E.Control),Tone(E.Control,25));
        PageGR.Territory(0,545,864,E.Control);
    }
}

// One panel per region, reusing the existing HQ rail and pooled primitives.
simulated function CampaignPage()
{
    local int I,J,N,P,Bonus,WaitSteps,Sum,SponsorID,ScanBase,NetGR;
    local GRWarState.GRRegion R;
    local GRWarState.GRSector S;
    local GRWarState.GRDistrict D;
    local XComGameState_WorldRegion Reg;
    local string Hue,Note,Cause;
    local bool Connected,ReadyGR,EligibleGR;
    I=RegionIndex;
    SelectedGR=I;
    HeadingGR=CampaignGR;
    Go.SetText(ReturnGR);
    Go.Show();
    for(J=0;J<W.Regions.Length;++J)
    {
        Connected=W.Contact(J);
        P=Connected ? W.Regions[J].Control : W.Sectors[J].ReportControl*25;
        Hue=Tone(P,25);
        Note=Connected ? Holder(P) @ SignGR(P) : "~" @ Holder(P);
        if(Connected && class'GRInfluence'.static.Offensive(W,J)) Note=BlockGR;
        else if(Connected && class'GRInfluence'.static.Network(W,J)) Note=NetworkGR;
        AddRow(LocationGR(J),J,Note,class'UIUtilities_Image'.const.EventQueue_Council,Hue);
    }
    TitleLine(LocationGR(I));
    R=W.Regions[I];
    S=W.Sectors[I];
    D=W.District(I);
    Reg=XComGameState_WorldRegion(`XCOMHISTORY.GetGameStateForObjectID(R.WorldRegion.ObjectID));
    HintGR=InfluenceHint;
    if(!W.Contact(I))
    {
        BandGR(70,Intell,AmberGR);
        PairGR(139,Shift,Holder(S.ReportControl*25),Tone(S.ReportControl));
        PairGR(197,FightTab,S.ReportBattle ? Fighting : Peace);
        BandGR(270,LiaisonGR);
        SponsorID=class'GRInfluence'.static.Sponsor(W,Reg);
        if(D.ContactSaved>0) PairGR(337,TimeSavedGR,D.ContactSaved @ Hours,Forest);
        else if(SponsorID>=0 && Reg!=none)
        {
            ScanBase=Reg.GetNumScanHoursRemaining();
            PairGR(337,SourceGR,LocationGR(SponsorID),Forest);
            if(ScanBase>=4 && ScanBase==Reg.TotalScanHours)
                PairGR(402,ForecastGR,ScanBase @ ">" @ class'GRInfluence'.static.ContactHours(ScanBase) @ Hours,AquaGR);
            else PairGR(402,ForecastGR,Unknown);
        }
        else PairGR(337,SourceGR,UnreadyGR,GrayGR);
        HintGR=ContactHintGR;
        return;
    }
    P=class'GRInfluence'.static.ControlRate(R.Control);
    Bonus=class'GRInfluence'.static.LocalRate(W,I);
    ReadyGR=class'GRInfluence'.static.Network(W,I);
    Hue=ReadyGR ? Forest : AmberGR;
    Cause=ReadyGR ? NetworkGR : UnreadyGR;
    if(class'GRInfluence'.static.Offensive(W,I)) { Cause=BlockGR; Hue=AlienRed; }
    else if(Bonus<0) { Cause=PenaltyGR; Hue=AlienRed; }
    else if(!ReadyGR && R.Control>=25 && D.HeldSteps<4) Cause=StandingGR @ ClockGR(4-D.HeldSteps);
    BandGR(60,SituationGR @ "/" @ Cause,Hue);
    EligibleGR=ReadyGR && class'GRInfluence'.default.bLocalChannels &&
        !`SecondWaveEnabled('ExtendedMissionTimers') && !`SecondWaveEnabled('BetaStrike');
    PairGR(109,ChannelGR,EligibleGR ? "+2" @ TurnGR : UnreadyGR,Hue);
    PageGR.PrintGR(0,148,867,MissionHint,20,GrayGR);
    PairGR(186,FieldHint,SignGR(Clamp(P+Bonus,-30,50)) $ "%  /  " $ SignGR(class'GRInfluence'.static.ControlRate(-R.Control)) $ "%");
    PageGR.Meter(0,226,425,Clamp(100+P+Bonus,70,150),150,Forest,9);
    PageGR.Meter(443,226,425,100+class'GRInfluence'.static.ControlRate(-R.Control),150,AlienRed,9);
    if(Bonus!=0)
        PairGR(243,OriginGR(Bonus>0 ? D.SupportKind : D.PressureKind),SignGR(Bonus) @ PointGR @ "/" @ ClockGR((Bonus>0 ? S.SupportedUntil : D.PressureUntil)-W.Step),Tone(Bonus));
    else PairGR(243,Shift,SignGR(R.Control) @ "/" @ SignGR(P) @ PointGR,Tone(P));
    if(S.DisruptedUntil>W.Step)
        PairGR(282,OriginGR(D.HoldKind),Inactive @ ClockGR(S.DisruptedUntil-W.Step),Forest);
    else PairGR(282,Opposition @ "/" @ Live,string(W.Ready(R.Advent.Id)) @ "/" @ R.Advent.Strength);
    BandGR(334,PacketGR @ "/" @ Win);
    WaitSteps=Max(W.IntelReady,D.NextIntel)-W.Step;
    P=class'GRInfluence'.static.Share(W,I);
    PairGR(377,ForecastGR,SignGR(class'GRInfluence'.static.IntelValue(P)) @ GrantGR @ "/" @ P $ "%",AquaGR);
    if(W.ReportBattle>0 && W.Contact(W.ReportRegion))
        PairGR(415,WindowGR @ LocationGR(W.ReportRegion),ClockGR(W.ReportUntil-W.Step),AmberGR);
    else PairGR(415,CoolGR,ClockGR(WaitSteps),WaitSteps>0 ? AmberGR : Forest);
    N=W.SampleDays(Sum);
    P=class'GRFronts'.static.Signal(R.Control);
    Cause=SampleGR @ N $ "/7";
    if(P!=class'GRInfluence'.static.SupplySignal(W,I)) Cause=P>0 ? BlockGR : OriginGR(D.HoldKind);
    BandGR(462,Supply @ "/" @ Cause);
    NetGR=Reg==none ? 0 : Reg.GetSupplyDropReward();
    PairGR(507,Income @ "/" @ SignalGR,string(NetGR) @ "/" @ SignGR(P) @ ">" @ SignGR(class'GRInfluence'.static.SupplySignal(W,I)),Tone(P));
    PairGR(545,SupplyHint,SignGR(W.Rate()) $ "%",Tone(W.Rate()));
    PageGR.PrintGR(0,589,869,N<5 ? DropRuleGR : NetHintGR @ SignGR(Sum/7) @ "/ 1000",20,GrayGR);
}

simulated function ShowRecord(GRWarState.GREntry E)
{
    local string Hex;
    if(E.Kind<2 && !W.Contact(E.RegionIndex)) return;
    Hex=Tone(E.Outcome);
    TitleLine(LocationGR(E.RegionIndex));
    BandGR(72,Reason(E) @ "   /   " @ (W.Step-E.AtStep)*6 @ HourAgo,Hex);
    if(E.Kind>=2)
    {
        OperationGR(E);
        return;
    }
    PageGR.Badge(0,141,63,Emblem(true),Forest);
    PageGR.Badge(803,141,63,Emblem(false),AlienRed);
    PageGR.PrintGR(79,142,332,CallGR(E.UnitR,true),26,Forest);
    PageGR.PrintGR(445,142,343,CallGR(E.UnitA,false),26,AlienRed,"right");
    PageGR.PrintGR(79,180,332,Losses @ E.LostR,22);
    PageGR.PrintGR(445,180,343,Losses @ E.LostA,22,AquaGR,"right");
    BandGR(244,ChangeGR @ "   /   " @ (E.Change>0 ? GainGR : (E.Change<0 ? FallGR : StalledGR)),Tone(E.Change));
    PageGR.Territory(0,304,866,E.Control-E.Change);
    PageGR.Territory(0,335,866,E.Control);
    PairGR(362,SignGR(E.Control-E.Change) @ "  >  " @ SignGR(E.Control),DeltaGR @ SignGR(E.Change),Tone(E.Change));
    PairGR(416,Fighting @ E.Battle,W.Regions[E.RegionIndex].ConflictId==E.Battle ? Follow : Finished);
    if(E.Kind==1)
    {
        if(E.Battle>0 && W.Debrief.Battle==E.Battle && E.Battle==W.LastResultId)
        {
            Go.SetText(class'GRDebrief'.default.Review);
            Go.Show();
        }
        PairGR(462,ResultName(E.Outcome,true),Score @ SignGR(3*E.Outcome),Hex);
        PairGR(510,Survived,string(E.Saved),Forest);
        PairGR(558,Wounds @ E.Wounded,"+" $ E.Earned @ "XP");
    }
}

simulated function HistoryPage()
{
    local int I;
    local GRWarState.GREntry E;
    local string PathGR;
    HeadingGR=View==4 ? ResultTab : BookTab;
    for(I=W.Journal.Length-1;I>=0;--I)
    {
        E=W.Journal[I];
        if((E.Kind<2 && !W.Contact(E.RegionIndex)) || (View==4 && E.Kind==0)) continue;
        PathGR=E.Kind>0 ? class'UIUtilities_Image'.const.EventQueue_Council : (E.Outcome==0 ? class'UIUtilities_Image'.const.MissionIcon_GOPS : Emblem(E.Outcome>0));
        AddRow(LocationGR(E.RegionIndex),I,Reason(E) @ (W.Step-E.AtStep)*6 @ Hours,PathGR,Tone(E.Outcome));
    }
    if(ItemsGR.Length>0)
    {
        if(SelectedGR<0) SelectedGR=ItemsGR[OffsetGR].Target;
        ShowRecord(W.Journal[SelectedGR]);
    }
    else if(View==4 && W.LastResultId>0 && W.Contact(W.LastResult.RegionIndex)) ShowRecord(W.LastResult);
    else
    {
        TitleLine(HeadingGR);
        PageGR.Badge(378,172,114,class'UIUtilities_Image'.const.EventQueue_Council,GrayGR);
        PageGR.PrintGR(0,339,860,EmptyGR,31,AquaGR,"center");
    }
    HintGR=LocalHint;
}

simulated function RenderGR()
{
    local int I,PY,TabGR;
    local GRLine EntryGR;
    local string Note;
    ItemsGR.Length=0;
    HintGR="";
    Go.Hide();
    if(View==1) CampaignLink.Show();
    else CampaignLink.Hide();
    PageGR.StartDraw();
    RailGR.StartDraw();
    TabGR=(View==0 || View==1) ? (OnlyBattles ? 1 : 0) : ((View==2 || View==6) ? 2 : View);
    if(View==7) TabGR=0;
    for(I=0;I<6;++I) Tabs[I].SetSelected(I==TabGR);
    if(View==0) Overview();
    else if(View==1) RegionPage();
    else if(View==2) PersonPage();
    else if(View==5) MemorialGR();
    else if(View==6) ArmyPage();
    else if(View==7) CampaignPage();
    else HistoryPage();
    Headline.SetText(TitleGR,View==0 ? WarTab : ((View==1 || View==2) ? LocationGR(RegionIndex) : HeadingGR));
    OffsetGR=Clamp(OffsetGR,0,Max(0,ItemsGR.Length-1)/8*8);
    RowCount=Min(8,ItemsGR.Length-OffsetGR);
    RailGR.PrintGR(-757,-282,569,HeadingGR @ "  /  " @ ItemsGR.Length,26);
    if(RowCount==0 && View<=2) RailGR.PrintGR(-759,-164,563,View==1 ? IntellHint : (OnlyBattles ? Peace : EmptyGR),23,GrayGR);
    if((View==3 || View==4) && RowCount>1)
        RailGR.Block(-741,-207,2,(RowCount-1)*66,GrayGR);
    for(I=0;I<8;++I)
    {
        if(I>=RowCount) { Rows[I].Hide(); continue; }
        EntryGR=ItemsGR[OffsetGR+I];
        PY=-219+66*I;
        RailGR.Block(-776,PY-11,4,50,EntryGR.Tone);
        RailGR.Block(-763,PY+46,573,1,"32505B");
        if(EntryGR.Target==SelectedGR) RailGR.Block(-766,PY-10,591,52,"205361");
        RailGR.Badge(-759,PY-6,40,EntryGR.IconPath,EntryGR.Tone);
        Note=EntryGR.Note;
        RailGR.PrintGR(-468,PY-3,279,Note,Len(Note)>20 ? 19 : 21,EntryGR.Tone,"right");
        if(EntryGR.MaxValue>0) RailGR.Meter(-395,PY+30,203,EntryGR.Amount,EntryGR.MaxValue,EntryGR.Tone,5);
        Rows[I].SetFontSize(Len(EntryGR.Title)>19 ? 18 : 22);
        Rows[I].SetText(EntryGR.Title);
        Rows[I].SetSelected(EntryGR.Target==SelectedGR);
        Rows[I].Show();
    }
    if(OffsetGR>0) Prev.Show();
    else Prev.Hide();
    if(OffsetGR+8<ItemsGR.Length) More.Show();
    else More.Hide();
    if(ItemsGR.Length>8) RailGR.PrintGR(-585,317,187,string(1+OffsetGR/8) @ "/" @ (1+(ItemsGR.Length-1)/8),23,GrayGR,"center");
    if(View==0) ReturnBtn.Hide();
    else ReturnBtn.Show();
    RailGR.PrintGR(-545,410,985,HintGR,23,GrayGR);
    RailGR.FinishDraw();
    PageGR.FinishDraw(true);
}

simulated function NavigateGR(int Page)
{
    OffsetGR=0;
    SelectedGR=-1;
    View=Page;
    FallenView=false;
    AllFallen=Page==5;
    RenderGR();
}

simulated function BackGR()
{
    if(View==0) CloseScreen();
    else if(View==2 && (SelectedGR>=0 || FallenView))
    {
        FallenView=false;
        SelectedGR=-1;
        OffsetGR=0;
        RenderGR();
    }
    else if(View==2) NavigateGR(FromArmy ? 6 : 1);
    else if(View==7) NavigateGR(1);
    else { if(View!=1) OnlyBattles=false; NavigateGR(0); }
}

simulated function ClickGR(UIButton B)
{
    local int I,Target;
    local GRMissionSite Site;
    if(B==Leave) { CloseScreen(); return; }
    if(B==ReturnBtn) { BackGR(); return; }
    if(B==Prev || B==More)
    {
        OffsetGR+=(B==More ? 8 : -8);
        OffsetGR=Clamp(OffsetGR,0,Max(0,ItemsGR.Length-1)/8*8);
        SelectedGR=-1;
        RenderGR();
        return;
    }
    if(B==CampaignLink || (B==Go && View==0))
    {
        if(View==0)
        {
            for(I=0;I<W.Regions.Length;++I)
                if(W.Contact(I)) break;
            RegionIndex=I<W.Regions.Length ? I : 0;
        }
        View=7;
        OffsetGR=RegionIndex/8*8;
        RenderGR();
        return;
    }
    if(B==Go)
    {
        if(View==7) { NavigateGR(1); return; }
        if(View==3 || View==4)
        {
            class'GRDebrief'.static.Display(W);
            return;
        }
        if(View==2)
        {
            FallenView=!FallenView;
            OffsetGR=0;
            SelectedGR=-1;
            RenderGR();
        }
        else if(View==1)
        {
            W=class'X2DownloadableContentInfo_MarvinGlobalResistance'.static.FindWar();
            if(W==none) return;
            Site=CurrentSite();
            if(Site==none || `XCOMHQ.IsCurrentlyInFlight()) return;
            CloseScreen();
            Site.MissionSelected();
        }
        return;
    }
    for(I=0;I<6;++I)
    {
        if(B!=Tabs[I]) continue;
        OnlyBattles=I==1;
        NavigateGR(I==2 ? 6 : (I<2 ? 0 : I));
        return;
    }
    for(I=0;I<RowCount;++I)
    {
        if(B!=Rows[I]) continue;
        Target=ItemsGR[OffsetGR+I].Target;
        if(View==0)
        {
            RegionIndex=Target;
            NavigateGR(1);
        }
        else if(View==7) { RegionIndex=Target; RenderGR(); }
        else if(View==1 || View==6)
        {
            FromArmy=View==6;
            ForceID=Target;
            RegionIndex=Target/4;
            NavigateGR(2);
        }
        else { SelectedGR=Target; RenderGR(); }
        return;
    }
}

simulated function bool OnUnrealCommand(int Cmd,int Arg)
{
    if(!CheckInputIsReleaseOrDirectionRepeat(Cmd,Arg)) return true;
    if(Cmd==class'UIUtilities_Input'.const.FXS_KEY_ESCAPE || Cmd==class'UIUtilities_Input'.const.FXS_BUTTON_B)
    {
        BackGR();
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
