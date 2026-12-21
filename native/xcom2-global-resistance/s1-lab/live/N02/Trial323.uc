class Trial323 extends UIScreenListener config(Trial323);
var config string Mode;
var bool Started,Done,AtMap;
var int Step;
event OnInit(UIScreen Screen)
{
    `log("S1T UI" @ Screen.Class.Name @ Mode);
    if((Screen.IsA('UIFinalShell') || Screen.IsA('UIShell')) && !Started) Screen.SetTimer(3.0,true,'LoadSlot',self);
    if(Screen.IsA('UIAvengerHUD') || Screen.IsA('UIStrategyMap') || Screen.IsA('UITacticalHUD'))
        Screen.SetTimer(1.0,true,'Check',self);
    if(Screen.IsA('UIResistanceReport')) Screen.SetTimer(1.5,false,'ReadReport',self);
}
function LoadSlot()
{
    local array<OnlineSaveGame> Saves;
    local OnlineSaveGame Entry;
    local int Id;
    if(Started || !`ONLINEEVENTMGR.GetSaveGames(Saves)) return;
    foreach Saves(Entry)
    {
        if(Entry.Filename ~= "save_GR-S1" || Entry.Filename ~= "GR-S1")
        {
            Id=`ONLINEEVENTMGR.SaveNameToID(Entry.Filename);
            if(Id<0 || !`ONLINEEVENTMGR.CheckSaveVersionRequirements(Id)) return;
            Started=true;
            `log("S1T load" @ Id);
            `ONLINEEVENTMGR.LoadGame(Id);
            return;
        }
    }
}
function Record(string Tag)
{
    local XComGameState_ResourceCache K;
    local XComGameState_HeadquartersResistance R;
    R=XComGameState_HeadquartersResistance(`XCOMHISTORY.GetSingleGameStateObjectForClass(class'XComGameState_HeadquartersResistance'));
    K=XComGameState_ResourceCache(`XCOMHISTORY.GetSingleGameStateObjectForClass(class'XComGameState_ResourceCache'));
    `log("S1T" @ Tag @ R.NumMonths @ R.GetSuppliesReward(true) @ `XCOMHQ.GetFacilityUpkeepCost() @ K.ResourcesRemainingInCache @ K.ResourcesToGiveNextScan @ K.NumScansCompleted @ `XCOMHQ.GetSupplies());
}
function ReadReport()
{
    if(Done || !`SCREENSTACK.GetCurrentScreen().IsA('UIResistanceReport')) return;
    Record("report");
    class'WorldInfo'.static.GetWorldInfo().GetALocalPlayerController().ConsoleCommand("shot");
    if(Mode=="cash") `AUTOSAVEMGR.DoQuicksave(); Done=true;
    `log("S1DONE report");
}
function Check()
{
    local UIScreen S;
    local XComGameState G;
    local XComGameState_HeadquartersResistance R;
    if(Done || !Started) return;
    S=`SCREENSTACK.GetCurrentScreen();
    if(S==none) return;
    `log("S1T check" @ S.Class.Name @ Step);
    if(!AtMap && (S.IsA('UIAvengerHUD') || S.IsA('UIFacilityGrid') || S.IsA('UIStrategyMap')))
    {
        AtMap=true;
        Record("loaded");
        if(!S.IsA('UIStrategyMap')) `HQPRES.UIEnterStrategyMap();
        return;
    }
    if(!AtMap) return;
    if(Mode=="finish") { FinishInstant(S); return; }
    if(Mode=="instant" || Mode=="confirm") { InstantCheck(); return; }
    if(S.IsA('UIAlert') && Step==0 && (Mode=="collect" || Mode=="verify")) {
        `log("S1T alert" @ UIAlert(S).eAlertName);
        if(UIAlert(S).eAlertName!='eAlert_CouncilComm') UIAlert(S).OnCancelClicked(none);
        else { Done=true; `log("S1DONE blocked Council"); }
        return;
    }
    if(Mode=="verify" && Step==0) { Done=true; Record("reload"); `log("S1DONE verify"); return; }
    if(S.IsA('UIAlert') && UIAlert(S).eAlertName=='eAlert_CouncilComm' && Step==1)
    {
        UIAlert(S).OnCancelClicked(none);
        return;
    }
    if(S.IsA('UIStrategyMap') && Step==0 && Mode=="control")
    {
        R=XComGameState_HeadquartersResistance(`XCOMHISTORY.GetSingleGameStateObjectForClass(class'XComGameState_HeadquartersResistance'));
        if(R.NumMonths!=0) return;
        Step=1;
        G=class'XComGameStateContext_ChangeContainer'.static.CreateChangeState("S1 control month");
        R=XComGameState_HeadquartersResistance(G.ModifyStateObject(R.Class,R.ObjectID));
        R.OnEndOfMonth(G);
        `GAMERULES.SubmitGameState(G);
        Record("accepted");
        R.EndOfMonthPopup();
        return;
    }
    if(S.IsA('UIStrategyMap'))
    {
        if(Mode=="collect" || Mode=="verify")
        {
            if(Mode=="collect" && Step==0 && `HQPRES.StrategyMap2D.IsInFlightMode() && `XCOMHQ.GetSupplies()==424)
            {
                `log("S1T fixture paused map, no trip commanded");
                `GAME.GetGeoscape().Pause();
                `HQPRES.StrategyMap2D.SetUIState(eSMS_Default);
            }
            Collect();
            return;
        }
        if(Step==0 && class'CHHelpers'.static.GeoscapeReadyForUpdate() && (Mode=="cash" || Mode=="charge" || Mode=="batch")) { Step=1; ExecuteMonth(); }
    }
}
function ExecuteMonth()
{
    local XComGameState G;
    local XComGameState_HeadquartersResistance R;
    local XComGameState_ResourceCache K;
    local XComGameState_FacilityXCom F;
    R=XComGameState_HeadquartersResistance(`XCOMHISTORY.GetSingleGameStateObjectForClass(class'XComGameState_HeadquartersResistance'));
    if(R.NumMonths!=0 || `XCOMHQ.Facilities.Length==0) return;
    K=XComGameState_ResourceCache(`XCOMHISTORY.GetSingleGameStateObjectForClass(class'XComGameState_ResourceCache'));
    if(K.bNeedsScan) return;
    G=class'XComGameStateContext_ChangeContainer'.static.CreateChangeState("S1 input fixture");
    K=XComGameState_ResourceCache(G.ModifyStateObject(K.Class,K.ObjectID));
    K.ShowResourceCache(G,47);
    F=XComGameState_FacilityXCom(G.ModifyStateObject(class'XComGameState_FacilityXCom',`XCOMHQ.Facilities[0].ObjectID));
    F.UpkeepCost+=25;
    `GAMERULES.SubmitGameState(G);
    Record("setup");
    G=class'XComGameStateContext_ChangeContainer'.static.CreateChangeState("S1 month");
    R=XComGameState_HeadquartersResistance(G.ModifyStateObject(R.Class,R.ObjectID));
    R.SupplyDropPercentIncrease=20;
    R.SupplyDropPercentDecrease=0.25;
    R.OnEndOfMonth(G);
    `GAMERULES.SubmitGameState(G);
    Record("accepted");
    if(Mode=="cash") R.EndOfMonthPopup();
    else if(Mode=="batch") { Step=0; Collect(); Collect(); Collect(); Collect(); } else { `AUTOSAVEMGR.DoQuicksave(); Done=true; `log("S1DONE month"); }
}
function Collect()
{
    local XComGameState G;
    local XComGameState_ResourceCache K;
    K=XComGameState_ResourceCache(`XCOMHISTORY.GetSingleGameStateObjectForClass(class'XComGameState_ResourceCache'));
    if(!K.bNeedsScan || K.NumScansCompleted>=3)
    {
        Record("final");
        Done=true;
        if(Mode=="collect" || Mode=="batch") `AUTOSAVEMGR.DoQuicksave();
        `log("S1DONE final");
        return;
    }
    if((Mode!="collect" && Mode!="batch") || Step>=3) return;
    `log("S1T map" @ `HQPRES.StrategyMap2D.m_eUIState @ int(`HQPRES.StrategyMap2D.Movie.Pres.ScreenStack.GetCurrentScreen()==`HQPRES.StrategyMap2D) @ int(class'CHHelpers'.static.GeoscapeReadyForUpdate()));
    if(!class'CHHelpers'.static.GeoscapeReadyForUpdate()){ `log("S1T not ready" @ `HQPRES.StrategyMap2D.m_eUIState); return; }
    G=class'XComGameStateContext_ChangeContainer'.static.CreateChangeState("S1 speed up scan");
    K=XComGameState_ResourceCache(G.ModifyStateObject(K.Class,K.ObjectID));
    K.ModifyRemainingScanTime(0.0);
    K.StartScan();
    `log("S1T gate" @ int(K.bNeedsScan) @ int(K.IsScanComplete()) @ int(class'CHHelpers'.static.GeoscapeReadyForUpdate()) @ `HQPRES.StrategyMap2D.m_eUIState);
    if(K.Update(G))
    {
        `GAMERULES.SubmitGameState(G);
        Step++;
        Record("part");
    }
    else { `XCOMHISTORY.CleanupPendingGameState(G); Done=true; `log("S1DONE scan refused"); }
}

function InstantCheck()
{
    local XComGameState_ResourceCache K;
    K=XComGameState_ResourceCache(`XCOMHISTORY.GetSingleGameStateObjectForClass(class'XComGameState_ResourceCache'));
    Done=true;
    if(Mode=="instant" && K.bNeedsScan && K.ResourcesRemainingInCache+K.ResourcesToGiveNextScan==228 && `XCOMHQ.GetSupplies()==424)
    {
        K.InstantScan();
        K=XComGameState_ResourceCache(`XCOMHISTORY.GetSingleGameStateObjectForClass(class'XComGameState_ResourceCache'));
        `AUTOSAVEMGR.DoQuicksave();
    }
    Record("after");
    `log("S1DONE instant needsScan" @ int(K.bNeedsScan));
}
function FinishInstant(UIScreen S)
{
    local XComGameState_ResourceCache K;
    K=XComGameState_ResourceCache(`XCOMHISTORY.GetSingleGameStateObjectForClass(class'XComGameState_ResourceCache'));
    if(S.IsA('UIAlert') && (UIAlert(S).eAlertName=='eAlert_InstantResourceCache' || UIAlert(S).eAlertName=='eAlert_ResourceCacheAvailable'))
    {
        `log("S1T closing" @ UIAlert(S).eAlertName);
        UIAlert(S).OnCancelClicked(none);
        return;
    }
    if(K.bNeedsScan && Step==0 && K.ResourcesRemainingInCache+K.ResourcesToGiveNextScan==228 && `XCOMHQ.GetSupplies()==424)
    {
        Step=1;
        K.InstantScan();
        return;
    }
    if(!K.bNeedsScan && K.ResourcesRemainingInCache+K.ResourcesToGiveNextScan==0 && Step==1)
    {
        Done=true;
        Record("clean");
        `AUTOSAVEMGR.DoQuicksave();
        `log("S1DONE clean");
    }
}
