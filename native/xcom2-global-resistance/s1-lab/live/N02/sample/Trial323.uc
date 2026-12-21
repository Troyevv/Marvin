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
function Check()
{
    local UIScreen S;
    local XComGameState G;
    local XComGameState_HeadquartersResistance R;
    local XComGameState_ResourceCache K;
    if(Done || !Started || Mode!="sample") return;
    S=`SCREENSTACK.GetCurrentScreen();
    if(S==none || !S.IsA('UIFacilityGrid')) return;
    Done=true;
    Record("loaded");
    R=XComGameState_HeadquartersResistance(`XCOMHISTORY.GetSingleGameStateObjectForClass(class'XComGameState_HeadquartersResistance'));
    K=XComGameState_ResourceCache(`XCOMHISTORY.GetSingleGameStateObjectForClass(class'XComGameState_ResourceCache'));
    if(K.bNeedsScan || R.NumMonths!=0 || R.GetSuppliesReward(true)!=175 || `XCOMHQ.GetSupplies()!=424) return;
    G=class'XComGameStateContext_ChangeContainer'.static.CreateChangeState("S1 single monthly sample");
    R=XComGameState_HeadquartersResistance(G.ModifyStateObject(R.Class,R.ObjectID));
    R.OnEndOfMonth(G);
    `GAMERULES.SubmitGameState(G);
    Record("accepted");
    `log("S1DONE month");
}
