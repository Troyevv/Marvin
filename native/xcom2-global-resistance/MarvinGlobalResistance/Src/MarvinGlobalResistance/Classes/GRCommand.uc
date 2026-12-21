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
var localized string DeployTab;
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

var GRWarState W;
var int View, RegionIndex, ForceID, OffsetGR, RowCount, ActiveBattle;
var bool OnlyBattles, FromMap, FallenView;
var UIButton Rows[9], Tabs[5], Prev, More, Go, ReturnBtn, Leave;
var UIX2PanelHeader Headline;
var UIText Subhead, Details, Caption, Footer, Pager;
var array<int> Targets;
var array<string> Lines;

static function Display(optional int BattleID)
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
    if(BattleID>0)
    {
        Panel.RegionIndex=Max(0,StateGR.Regions.Find('ConflictId',BattleID));
        Panel.ActiveBattle=BattleID;
        Panel.View=5;
    }
    `SCREENSTACK.Push(Panel);
}

simulated function UIButton MakeButton(string LabelGR,int PosX,int PosY)
{
    local UIButton B;
    B=Spawn(class'UIButton',self);
    B.InitButton(,LabelGR,ClickGR);
    B.SetResizeToText(true);
    B.SetFontSize(23);
    B.AnchorCenter();
    B.SetPosition(PosX,PosY);
    return B;
}

simulated function UIText MakeText(int PosX,int PosY,int Span)
{
    local UIText T;
    T=Spawn(class'UIText',self).InitText();
    T.AnchorCenter();
    T.SetPosition(PosX,PosY);
    T.SetWidth(Span);
    T.DisableNavigation();
    return T;
}

simulated function Box(int PosX,int PosY,int Span,int Depth,string Tint)
{
    local UIBGBox BG;
    BG=Spawn(class'UIBGBox',self).InitBG(,PosX,PosY,Span,Depth);
    BG.AnchorCenter();
    BG.SetBGColor(Tint);
    BG.SetAlpha(Tint=="gray" ? 83 : 94);
    BG.DisableNavigation();
}

simulated function InitScreen(XComPlayerController InitController,UIMovie InitMovie, optional name InitName)
{
    local int I;
    super.InitScreen(InitController,InitMovie,InitName);
    Box(-788,-446,1576,892,"gray");
    Box(-782,-440,1564,82,"cyan");
    Box(-748,-272,640,594,"gray");
    Box(-92,-272,840,594,"gray");
    Box(-92,-272,4,594,"cyan_highlight");
    Headline=Spawn(class'UIX2PanelHeader',self).InitPanelHeader('GRHeader',TitleGR,WarTab);
    Headline.AnchorCenter();
    Headline.SetPosition(-746,-437);
    Headline.SetHeaderWidth(1160);
    Headline.DisableNavigation();
    Tabs[0]=MakeButton(MapTab,-726,-333);
    Tabs[1]=MakeButton(FightTab,-458,-333);
    Tabs[2]=MakeButton(ArmyTab,-180,-333);
    Tabs[3]=MakeButton(BookTab,170,-333);
    Tabs[4]=MakeButton(ResultTab,444,-333);
    Caption=MakeText(-717,-256,595);
    Subhead=MakeText(-52,-254,780);
    Details=MakeText(-52,-193,760);
    Footer=MakeText(-726,342,1120);
    Pager=MakeText(-474,256,145);
    for(I=0;I<9;++I) Rows[I]=MakeButton(" ",-719,-197+I*49);
    Prev=MakeButton(PrevTab,-716,258);
    More=MakeButton(NextTab,-318,258);
    Go=MakeButton(DetailsTab,392,351);
    Leave=MakeButton(CloseTab,524,-414);
    ReturnBtn=MakeButton(BackTab,-726,387);
    RenderGR();
}

simulated function string Hue(string Value,optional int Size=23,optional int Style=eUIState_Normal)
{
    return class'UIUtilities_Text'.static.GetColoredText(Value,Style,Size);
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

simulated function AddRow(string Value,int Target)
{
    Lines.AddItem(Value);
    Targets.AddItem(Target);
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

simulated function Overview()
{
    local int I,NR,NA,DR,DA,LR,LA,CR,CA,Won,Lost,Amount,Known,Active,LowR,LowA,Spread;
    local GRWarState.GRRegion R;
    local GRWarState.GRSector S;
    local GRReceipt Receipt;
    local string Body,LabelGR;
    local bool Seen;
    for(I=0;I<W.Regions.Length;++I)
    {
        R=W.Regions[I];
        S=W.Sectors[I];
        Seen=W.Contact(I);
        if(Seen)
        {
            ++Known;
            NR+=R.Resistance.Strength+S.Militia.Reserve.Strength;
            NA+=R.Advent.Strength+S.Garrison.Reserve.Strength;
            if(R.Control>=25) ++CR;
            if(R.Control<=-25) ++CA;
            DR+=S.DeadR;
            DA+=S.DeadA;
            Won+=S.Victories;
            Lost+=S.Defeats;
            LabelGR=Holder(R.Control) @ SignGR(R.Control);
        }
        else
        {
            LabelGR="~" $ Holder(S.ReportControl*25);
            LowR+=(S.ReportR/5)*5;
            LowA+=(S.ReportA/5)*5;
            Spread+=4;
        }
        if(Seen ? R.ConflictId>0 : S.ReportBattle)
        {
            ++Active;
            LabelGR=Fighting @ LabelGR;
        }
        else if(OnlyBattles) continue;
        AddRow(LocationGR(I) $ "    /    " $ LabelGR,I);
    }
    Caption.SetHTMLText(Hue((OnlyBattles ? FightTab : MapTab) @ Lines.Length,28));
    Subhead.SetHTMLText(Hue(WarTab @ Known $ "/" $ W.Regions.Length,33));
    Body="";
    if(Spread>0)
        Body=Hue(Total @ "~" $ (NR+LowR) $ "-" $ (NR+LowR+Spread) $ " / " $ (NA+LowA) $ "-" $ (NA+LowA+Spread),26) $ "<br>";
    Body $= Hue(LocalHint,22) $ "<br>";
    Body $= Hue(Friend @ NR,28,eUIState_Good) $ "     /     " $ Hue(Opposition @ NA,28,eUIState_Bad) $ "<br>";
    Body $= Shift @ CR $ " / " $ CA $ "       " $ StatWin @ Won $ " / " $ Lost $ "<br>";
    Body $= Losses @ DR $ " / " $ DA $ "      " $ Fighting @ Active $ "<br>";
    if(Known<W.Regions.Length)
    {
        for(I=W.Journal.Length-1;I>=0;--I)
        {
            if(W.Step-W.Journal[I].AtStep>=120) break;
            if(W.Journal[I].Kind!=0 || !W.Contact(W.Journal[I].RegionIndex)) continue;
            LR+=W.Journal[I].LostR;
            LA+=W.Journal[I].LostA;
        }
        Body $= LastDays @ LR $ " / " $ LA $ "<br>";
    }
    if(Known==W.Regions.Length)
    {
        for(I=Max(0,W.Days.Length-30);I<W.Days.Length;++I)
        {
            LR+=W.Days[I].DeadR;
            LA+=W.Days[I].DeadA;
        }
        Body $= LastDays @ LR $ " / " $ LA $ "<br>";
        if(W.Dominant!=0) Body $= Held @ (W.Dominant>0 ? Friend : Opposition) $ "<br>";
    }
    Body $= Hue(Tech,22) $ "<br>" $ Gear() $ "     /     ADVENT FL " $ class'GRFronts'.static.ForceLevel() $ "<br><br>";
    Body $= Hue(SupplyHint @ SignGR(W.Rate()) $ "%",26,W.Rate()<0 ? eUIState_Bad : eUIState_Good) $ "<br>" $ IndexHint;
    Receipt=GRReceipt(`XCOMHISTORY.GetSingleGameStateObjectForClass(class'GRReceipt',true));
    if(Receipt!=none && Receipt.ReadAmount(Amount))
        Body $= "<br>" $ LastDrop @ Receipt.BaseNet @ SignGR(Amount-Receipt.BaseNet) @ "=" @ Amount;
    Details.SetHTMLText(Hue(Body,25));
    Footer.SetHTMLText(Hue(Active==0 ? Peace : WarTip));
}

simulated function GRWarState.GRFormation ForceAt(int I,int Slot)
{
    if(Slot==0) return W.Regions[I].Resistance;
    if(Slot==1) return W.Sectors[I].Militia.Reserve;
    if(Slot==2) return W.Regions[I].Advent;
    return W.Sectors[I].Garrison.Reserve;
}

simulated function ForceRow(int I,int Slot,optional bool WithPlace)
{
    local GRWarState.GRFormation F;
    local string Duty;
    F=ForceAt(I,Slot);
    Duty=WithPlace ? LocationGR(I) : (Slot%2==0 ? Field : Resting);
    AddRow((Slot<2 ? TagRF : TagAD) @ "#" $ F.Id $ "   /   " $ Duty $ "   /   " $ W.Ready(F.Id) $ "/" $ F.Strength,I*4+Slot);
}

simulated function int HoursLeft()
{
    return Clamp(FCeil(float(class'X2StrategyGameRulesetDataStructures'.static.DifferenceInSeconds(W.NextStepTime,
        class'XComGameState_GeoscapeEntity'.static.GetCurrentTime()))/3600.0),0,6);
}

simulated function GRMissionSite CurrentSite()
{
    local GRMissionSite Site;
    if(!FromMap || RegionIndex<0 || RegionIndex>=W.Regions.Length || W.Regions[RegionIndex].Site.ObjectID<=0) return none;
    Site=GRMissionSite(`XCOMHISTORY.GetGameStateForObjectID(W.Regions[RegionIndex].Site.ObjectID));
    if(Site!=none && Site.ConflictId==ActiveBattle && Site.IsLive()) return Site;
    return none;
}

simulated function RegionPage()
{
    local int I,J,N,A,B,P,LeftTime;
    local string Body;
    local XComGameState_WorldRegion Reg;
    local GRWarState.GRRegion R;
    local GRWarState.GRSector S;
    local GRMissionSite Site;
    local float Distance,Speed;
    I=RegionIndex;
    R=W.Regions[I];
    S=W.Sectors[I];
    Caption.SetHTMLText(Hue(ArmyTab,28));
    Subhead.SetHTMLText(Hue(LocationGR(I),32));
    if(!W.Contact(I))
    {
        Body=Intell @ Holder(S.ReportControl*25) $ "<br><br>" $ Friend @ Band(S.ReportR) $ "<br>" $ Opposition @ Band(S.ReportA);
        Body $= "<br><br>" $ (S.ReportBattle ? Fighting : Peace) $ "<br>" $ Delay @ (W.Step-S.IntelStep)*6;
        Details.SetHTMLText(Hue(Body,25));
        Footer.SetHTMLText(Hue(IntellHint));
        return;
    }
    Reg=XComGameState_WorldRegion(`XCOMHISTORY.GetGameStateForObjectID(R.WorldRegion.ObjectID));
    for(J=0;J<4;++J) ForceRow(I,J);
    A=W.Ready(R.Resistance.Id);
    B=W.Ready(R.Advent.Id);
    Body=Hue(Shift @ SignGR(R.Control) @ Holder(R.Control),26,R.Control<0 ? eUIState_Bad : eUIState_Good) $ "     /     " $ Income @ Reg.GetSupplyDropReward() $ "<br>";
    Body $= FieldHint @ SignGR(class'GRFronts'.static.Signal(R.Control)/40) $ "%<br>";
    if(S.DisruptedUntil>W.Step) Body $= Opposition @ Inactive @ (S.DisruptedUntil-W.Step)*6 @ Hours $ "<br>";
    if(S.SupportedUntil>W.Step) Body $= Boost @ (S.SupportedUntil-W.Step)*6 @ Hours $ "<br>";
    if(R.ConflictId>0)
    {
        N=class'GRFronts'.static.EnemyTier();
        P=class'GRFronts'.static.Power(W,R.Resistance.Id,class'GRFronts'.static.WeaponTier(),class'GRFronts'.static.ArmorTier())-
            class'GRFronts'.static.Power(W,R.Advent.Id,N,N)+R.Advantage;
        Body $= "<br>" $ Hue(Fighting @ "#" $ R.ConflictId @ RoundGR @ R.CombatRound $ "/" $ W.Rules.Rounds,26,eUIState_Warning);
        Body $= "<br>" $ Attack @ (R.bResistanceInitiated ? Friend : Opposition);
        Body $= "<br>" $ Live @ A @ "/" @ B $ "      " $ Losses @ (S.StartR-R.Resistance.Strength) @ "/" @ (S.StartA-R.Advent.Strength);
        if(View==5)
            Body $= "<br>" $ Wounds @ (R.Resistance.Strength-A) $ "       " $ Score @ SignGR(R.Advantage);
        Body $= "<br>" $ Estimate @ (P>1 ? Friend : (P< -1 ? Opposition : Unknown));
        LeftTime=HoursLeft();
        Body $= "<br>" $ WaitFor @ LeftTime @ Hours $ "     /     " $ Remain @ (LeftTime+6*Max(0,W.Rules.Rounds-R.CombatRound-1)) @ Hours;
        if(View!=5) ActiveBattle=R.ConflictId;
        Site=CurrentSite();
        if(Site!=none)
        {
            Speed=`XCOMHQ.MaxSpeedFlying;
            Distance=`XCOMHQ.GetDistance(`XCOMHQ.Get2DLocation(),`XCOMHQ.GetClosestWrappedCoordinate(`XCOMHQ.Get2DLocation(),Site.Get2DLocation()));
            if(Speed>0) Body $= "<br>" $ Arrival @ Max(1,FCeil(1.414*Distance/Speed*`XCOMHQ.InFlightTimeScale/3600.0)) @ Hours;
            Go.SetText(View==5 ? DeployTab : DetailsTab);
            Go.Show();
        }
        Body $= "<br>" $ Hue(Risk,21,eUIState_Warning);
        Footer.SetHTMLText(Hue(Site==none ? (FromMap ? DeployClosed : AccessHint) : Effects,22));
    }
    else
    {
        Body $= "<br><br>" $ Peace $ "<br>" $ StatWin @ S.Victories @ "/" @ S.Defeats;
        Footer.SetHTMLText(Hue(RosterHint));
    }
    Details.SetHTMLText(Hue(Body,25));
}

simulated function ArmyPage()
{
    local int I,J;
    Caption.SetHTMLText(Hue(ArmyTab,28));
    for(I=0;I<W.Regions.Length;++I)
        if(W.Contact(I)) for(J=0;J<4;++J) ForceRow(I,J,true);
    Subhead.SetHTMLText(Hue(Personnel,32));
    Details.SetHTMLText(Hue(LocalHint $ "<br><br>" $ Live @ "/" @ Count $ "<br><br>" $ Tech @ Gear() $ "<br>ADVENT FL " $ class'GRFronts'.static.ForceLevel()));
    Footer.SetHTMLText(Hue(RosterHint));
}

simulated function string SoldierGR(GRWarState.GRMember M)
{
    local string RankName;
    RankName=M.Experience>=12 ? Elite : (M.Experience>=8 ? Vet : (M.Experience>=4 ? Skilled : Fresh));
    return M.FirstName @ M.LastName $ "   /   " $ RankName @ M.Experience $ " XP" $
        (M.Wounds>0 ? ("   /   " $ (M.Unavailable ? Inactive : Recover) @ M.Wounds*6 @ Hours) : "");
}

simulated function PersonPage()
{
    local int I,Slot,Seen;
    local GRWarState.GRMember M;
    local GRWarState.GRFormation F;
    local GRWarState.GREntry E;
    local GRWarState.GRMemorial K;
    local string Body;
    Slot=ForceID%4;
    F=ForceAt(RegionIndex,Slot);
    Caption.SetHTMLText(Hue(FallenView ? Archive : Personnel,27));
    if(FallenView)
    {
        for(I=W.Fallen.Length-1;I>=0;--I)
        {
            K=W.Fallen[I];
            if(K.Formation==F.Id) AddRow(K.Soldier @ K.XP @ "XP  /  #" $ K.Battle,I);
        }
    }
    else
    {
        for(I=0;I<W.Roster.Length;++I)
        {
            M=W.Roster[I];
            if(M.Formation==F.Id) AddRow(SoldierGR(M),I);
        }
    }
    Subhead.SetHTMLText(Hue((Slot<2 ? Friend : Opposition) @ "#" $ F.Id,31));
    Body=LocationGR(RegionIndex) @ "/" @ (Slot%2==0 ? Field : Resting);
    if(Slot%2==0 && W.Regions[RegionIndex].ConflictId>0) Body $= "   /   " $ Fighting @ "#" $ W.Regions[RegionIndex].ConflictId;
    Body $= "<br><br>" $ Count @ F.Strength $ "/" $ W.Rules.Capacity $ "       " $ Live @ W.Ready(F.Id);
    Body $= "<br>" $ Losses @ F.Losses $ "<br>" $ Tech @ (Slot<2 ? Gear() : ("ADVENT M" $ (class'GRFronts'.static.EnemyTier()+1)));
    Body $= "<br><br>" $ Hue(LastOps,24);
    for(I=W.Journal.Length-1;I>=0 && Seen<4;--I)
    {
        E=W.Journal[I];
        if(E.Kind!=0 || (E.UnitR!=F.Id && E.UnitA!=F.Id)) continue;
        Body $= "<br>#" $ E.Battle @ ResultName(Slot<2 ? E.Outcome : -E.Outcome) $ "    /    " $ Losses @ (Slot<2 ? E.LostR : E.LostA);
        ++Seen;
    }
    Details.SetHTMLText(Hue(Body,25));
    Footer.SetHTMLText(Hue(RosterHint));
    Go.SetText(FallenView ? Personnel : Archive);
    Go.Show();
}

simulated function string Reason(GRWarState.GREntry E)
{
    if(E.Kind==4) return Haven;
    if(E.Kind==3) return Relay;
    if(E.Kind==2) return Facility;
    if(E.Kind==1) return BattleRole;
    return ResultName(E.Outcome);
}

simulated function ShowRecord(GRWarState.GREntry E)
{
    local string Body;
    if(!W.Contact(E.RegionIndex)) return;
    Subhead.SetHTMLText(Hue(LocationGR(E.RegionIndex),32));
    Body=Hue(Reason(E),26,E.Outcome<0 ? eUIState_Bad : eUIState_Good) $ "   /   " $ (W.Step-E.AtStep)*6 @ HourAgo;
    if(E.Kind<2)
    {
        Body $= "<br><br>" $ Fighting @ "#" $ E.Battle $ "    /    " $ (W.Regions[E.RegionIndex].ConflictId==E.Battle ? Follow : Finished);
        if(E.Kind==1) Body $= "<br>" $ ResultName(E.Outcome,true) $ "    /    " $ Score @ SignGR(3*E.Outcome);
        Body $= "<br><br>" $ Friend @ "#" $ E.UnitR @ "/" @ Opposition @ "#" $ E.UnitA;
        Body $= "<br>" $ Losses @ E.LostR @ "/" @ E.LostA;
        if(E.Kind==1) Body $= "<br>" $ Survived @ E.Saved $ "    /    " $ Wounds @ E.Wounded $ "    /    +" $ E.Earned @ "XP";
        Body $= "<br>" $ Shift @ SignGR(E.Control-E.Change) @ "->" @ SignGR(E.Control);
    }
    else if(E.Earned>0)
    {
        Body $= "<br><br>" $ (E.Kind==4 ? Boost : (Opposition @ Inactive @ E.Wounded)) @ "/" @ E.Earned*6 @ Hours;
    }
    Details.SetHTMLText(Hue(Body,24));
}

simulated function HistoryPage()
{
    local int I,Index;
    local GRWarState.GREntry E;
    Caption.SetHTMLText(Hue(View==4 ? ResultTab : BookTab,27));
    for(I=W.Journal.Length-1;I>=0;--I)
    {
        E=W.Journal[I];
        if(!W.Contact(E.RegionIndex) || (View==4 && E.Kind==0)) continue;
        AddRow(LocationGR(E.RegionIndex) $ "  /  " $ Reason(E) $ "  /  " $ (W.Step-E.AtStep)*6 @ Hours,I);
    }
    Subhead.SetHTMLText(Hue(EmptyGR,27));
    Details.SetHTMLText("");
    if(Targets.Length>0)
    {
        Index=Targets[Min(OffsetGR,Targets.Length-1)];
        ShowRecord(W.Journal[Index]);
    }
    else if(View==4 && W.LastResultId>0) ShowRecord(W.LastResult);
    Footer.SetHTMLText(Hue(LocalHint));
}

simulated function RenderGR()
{
    local int I;
    Lines.Length=0;
    Targets.Length=0;
    Go.Hide();
    Headline.SetText(TitleGR,View==5 ? DetailsTab : (View==0 ? WarTab : (View==3 ? BookTab : (View==4 ? ResultTab : (View==6 ? ArmyTab : LocationGR(RegionIndex))))));
    for(I=0;I<5;++I)
        Tabs[I].SetSelected((I==0 && !OnlyBattles && (View==0 || View==1)) ||
            (I==1 && (View==5 || (OnlyBattles && View<=1))) || (I==2 && (View==2 || View==6)) ||
            (I==3 && View==3) || (I==4 && View==4));
    if(View==0) Overview();
    else if(View==1 || View==5) RegionPage();
    else if(View==2) PersonPage();
    else if(View==6) ArmyPage();
    else HistoryPage();
    OffsetGR=Clamp(OffsetGR,0,Max(0,Lines.Length-1)/9*9);
    RowCount=Min(9,Lines.Length-OffsetGR);
    for(I=0;I<9;++I)
    {
        if(I<RowCount)
        {
            Rows[I].SetText(Lines[OffsetGR+I]);
            Rows[I].Show();
        }
        else Rows[I].Hide();
    }
    if(OffsetGR>0) Prev.Show();
    else Prev.Hide();
    if(OffsetGR+9<Lines.Length) More.Show();
    else More.Hide();
    Pager.SetHTMLText(Lines.Length>9 ? Hue(string(1+OffsetGR/9) @ "/" @ (1+(Lines.Length-1)/9)) : "");
    if(View==0) ReturnBtn.Hide();
    else ReturnBtn.Show();
}

simulated function NavigateGR(int Page)
{
    OffsetGR=0;
    View=Page;
    FallenView=false;
    RenderGR();
}

simulated function BackGR()
{
    if(View==0) CloseScreen();
    else if(View==2 || View==5) NavigateGR(1);
    else NavigateGR(0);
}

simulated function ClickGR(UIButton B)
{
    local int I,Target;
    local GRMissionSite Site;
    if(B==Leave) { CloseScreen(); return; }
    if(B==ReturnBtn) { BackGR(); return; }
    if(B==Prev || B==More)
    {
        OffsetGR+=(B==More ? 9 : -9);
        RenderGR();
        return;
    }
    if(B==Go)
    {
        if(View==2)
        {
            FallenView=!FallenView;
            OffsetGR=0;
            RenderGR();
        }
        else if(View==1) NavigateGR(5);
        else if(View==5)
        {
            W=class'X2DownloadableContentInfo_MarvinGlobalResistance'.static.FindWar();
            if(W==none) return;
            Site=CurrentSite();
            if(Site==none || `XCOMHQ.IsCurrentlyInFlight()) return;
            CloseScreen();
            Site.ConfirmSelection();
        }
        return;
    }
    for(I=0;I<5;++I)
    {
        if(B!=Tabs[I]) continue;
        OnlyBattles=I==1;
        NavigateGR(I==2 ? 6 : (I<2 ? 0 : I));
        return;
    }
    for(I=0;I<RowCount;++I)
    {
        if(B!=Rows[I]) continue;
        Target=Targets[OffsetGR+I];
        if(View==0)
        {
            RegionIndex=Target;
            NavigateGR(1);
        }
        else if(View==1 || View==5 || View==6)
        {
            ForceID=Target;
            RegionIndex=Target/4;
            NavigateGR(2);
        }
        else if(View==3 || View==4) ShowRecord(W.Journal[Target]);
        else if(View==2)
        {
            if(FallenView) Footer.SetHTMLText(Hue(W.Fallen[Target].Soldier @ "/" @ (W.Step-W.Fallen[Target].AtStep)*6 @ HourAgo));
            else Footer.SetHTMLText(Hue(SoldierGR(W.Roster[Target]) @ "/" @ "#" $ W.Roster[Target].Serial));
        }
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
