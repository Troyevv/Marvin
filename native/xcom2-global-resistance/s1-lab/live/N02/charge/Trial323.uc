class Trial323 extends UIScreenListener config(Trial323);
var config string Mode;
var bool Started,Done,AtMap;
var int Step;
event OnInit(UIScreen Screen)
{
    `log("S1T UI" @ Screen.Class.Name @ Mode);
    if(Screen.IsA('UIFinalShell') && !Started) Screen.SetTimer(3.0,true,'LoadSlot',self);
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
        if(Mode=="collect" || Mode=="verify") { Collect(); return; }
        if(Step==0 && (Mode=="cash" || Mode=="charge")) { Step=1; ExecuteMonth(); }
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
    else { `AUTOSAVEMGR.DoQuicksave(); Done=true; `log("S1DONE month"); }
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
        if(Mode=="collect") `AUTOSAVEMGR.DoQuicksave();
        `log("S1DONE final");
        return;
    }
    if(Mode!="collect" || Step>=3) return;
    G=class'XComGameStateContext_ChangeContainer'.static.CreateChangeState("S1 speed up scan");
    K=XComGameState_ResourceCache(G.ModifyStateObject(K.Class,K.ObjectID));
    K.SetScanHoursRemaining(0,0);
    K.StartScan();
    if(K.Update(G))
    {
        `GAMERULES.SubmitGameState(G);
        Step++;
        Record("part");
    }
    else { `XCOMHISTORY.CleanupPendingGameState(G); Done=true; `log("S1DONE scan refused"); }
}
