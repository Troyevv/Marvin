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
    if(Screen.IsA('UITacticalHUD') && (Mode=="facility" || Mode=="relay")) Screen.SetTimer(8.0,false,'FinishFacility',self);
    if(Screen.IsA('UIMissionSummary') || Screen.IsA('UIAfterAction')) Screen.SetTimer(3.0,false,'Next',self);
    if(Screen.IsA('UIMouseCursor')) Screen.SetTimer(1.0,true,'CheckFlight',self);
    if(Screen.IsA('UIDropShipHUD')) Screen.SetTimer(1.0,true,'Next',self);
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
    if(!AtMap || Done || Step!=0) return;
    if(Mode=="reloadmission") { Record("returned"); Done=true; `log("S1DONE verified"); return; }
    if(!S.IsA('UIStrategyMap')) return;
    Step=1;
    Done=true;
    if(Mode=="facility" || Mode=="relay")
    {
        Fixture(Mode=="relay");
        S.SetTimer(3.0,false,'LaunchChosen',self);
    }
}
function LaunchChosen()
{
    Fly(Mode=="relay");
}
function Next()
{
    local UIScreen S;
    S=`SCREENSTACK.GetCurrentScreen();
    if(S==none) return;
    if(S.IsA('UIMissionSummary')) UIMissionSummary(S).CloseScreen();
    else if(S.IsA('UIDropShipHUD') && UIDropShipHUD(S).bWaitingForInput)
        S.WorldInfo.bContinueToSeamlessTravelDestination=true;
    else if(S.IsA('UIAfterAction'))
    {
        Record("return");
        `AUTOSAVEMGR.DoQuicksave();
        `log("S1DONE post");
    }
}
function Fixture(bool Relay)
{
    local XComGameState G;
    local XComGameState_MissionSite M;
    local XComGameState_WorldRegion W;
    local XComGameState_HeadquartersXCom HQ;
    local XComGameState_HeadquartersAlien A;
    local X2StrategyElementTemplateManager TM;
    local X2MissionSourceTemplate Source;
    local XComGameState_Reward Prize;
    local array<XComGameState_Reward> Rewards;
    local array<XComGameState_Unit> Team;
    local int I;
    HQ=`XCOMHQ;
    W=XComGameState_WorldRegion(`XCOMHISTORY.GetGameStateForObjectID(HQ.StartingRegion.ObjectID));
    A=XComGameState_HeadquartersAlien(`XCOMHISTORY.GetSingleGameStateObjectForClass(class'XComGameState_HeadquartersAlien'));
    Team=HQ.GetDeployableSoldiers();
    if(Team.Length<4 || W.AlienFacility.ObjectID!=0 || A.bAcceleratingDoom) { `log("S1DONE no input" @ Team.Length); return; }
    TM=class'X2StrategyElementTemplateManager'.static.GetStrategyElementTemplateManager();
    G=class'XComGameStateContext_ChangeContainer'.static.CreateChangeState("S1 site");
    HQ=XComGameState_HeadquartersXCom(G.ModifyStateObject(HQ.Class,HQ.ObjectID));
    HQ.Squad.Length=0;
    for(I=0;I<4;I++) HQ.Squad.AddItem(Team[I].GetReference());
    HQ.AllSquads.Length=0;
    M=XComGameState_MissionSite(G.CreateNewStateObject(class'XComGameState_MissionSite'));
    if(Relay)
    {
        Source=X2MissionSourceTemplate(TM.FindStrategyElementTemplate('MissionSource_GuerillaOp'));
        Prize=X2RewardTemplate(TM.FindStrategyElementTemplate('Reward_Supplies')).CreateInstanceFromTemplate(G);
        M.ExcludeMissionFamilies.AddItem("Recover");
        M.ExcludeMissionFamilies.AddItem("Hack");
        M.ExcludeMissionFamilies.AddItem("ProtectDevice");
        M.ExcludeMissionFamilies.AddItem("NeutralizeFieldCommander");
        M.ExcludeMissionFamilies.AddItem("SabotageTransmitter");
        M.bForceNoSitRep=true;
    }
    else
    {
        Source=X2MissionSourceTemplate(TM.FindStrategyElementTemplate('MissionSource_AlienNetwork'));
        Prize=X2RewardTemplate(TM.FindStrategyElementTemplate('Reward_None')).CreateInstanceFromTemplate(G);
        W=XComGameState_WorldRegion(G.ModifyStateObject(W.Class,W.ObjectID));
        W.AlienFacility=M.GetReference();
    }
    Rewards.AddItem(Prize);
    M.BuildMission(Source,W.GetRandom2DLocationInRegion(),W.GetReference(),Rewards);
    `GAMERULES.SubmitGameState(G);
    `log("S1T site" @ M.ObjectID @ M.Region.ObjectID @ M.Source @ M.GeneratedMission.Mission.MissionName @ M.GeneratedMission.Plot.MapName @ M.GeneratedMission.Biome.strType @ M.Doom);
    `AUTOSAVEMGR.DoQuicksave();
}

function Fly(bool Relay)
{
    local XComGameState_MissionSite M,Site;
    local XComGameState G;
    local XComGameState_HeadquartersAlien A;
    foreach `XCOMHISTORY.IterateByClassType(class'XComGameState_MissionSite',M)
    {
        if(M.Region.ObjectID!=`XCOMHQ.StartingRegion.ObjectID || !M.Available) continue;
        if((Relay && M.Source=='MissionSource_GuerillaOp' && M.GeneratedMission.Mission.sType=="DestroyRelay") ||
           (!Relay && M.Source=='MissionSource_AlienNetwork' && M.GeneratedMission.Mission.sType=="Sabotage")) Site=M;
    }
    if(Site==none || !Site.CanLaunchMission() || Site.IsVIPMission() || `XCOMHQ.Squad.Length!=4)
    { `log("S1DONE site blocked");return; }
    A=XComGameState_HeadquartersAlien(`XCOMHISTORY.GetSingleGameStateObjectForClass(class'XComGameState_HeadquartersAlien'));
    G=class'XComGameStateContext_ChangeContainer'.static.CreateChangeState("S1 schedule");
    Site=XComGameState_MissionSite(G.ModifyStateObject(Site.Class,Site.ObjectID));
    Site.CacheSelectedMissionData(A.GetForceLevel(),Site.GetMissionDifficulty());
    `GAMERULES.SubmitGameState(G);
    `log("S1T fly" @ Site.ObjectID @ Site.GeneratedMission.Mission.MissionName @ Site.SelectedMissionData.SelectedMissionScheduleName @ Site.SelectedMissionData.SelectedEncounters.Length);

    `GAME.PrepareTacticalBattle(Site.ObjectID);
    Site.ConfirmMission();
}
function FinishFacility()
{
    local XComGameState_BattleData B;
    local XComGameState G;
    local XGBattle_SP Battle;
    B=XComGameState_BattleData(`XCOMHISTORY.GetSingleGameStateObjectForClass(class'XComGameState_BattleData',true));
    if(Mode=="relay" && B!=none) { `log("S1DONE relay" @ B.m_iMissionID @ B.MapData.ActiveMission.sType); return; }
    if(Mode!="facility" || B==none || string(B.MapData.ActiveMission.MissionName)!="SabotageAlienFacility") return;
    Battle=XGBattle_SP(`BATTLE);
    if(Battle==none || Battle.GetHumanPlayer()==none) return;
    G=class'XComGameStateContext_ChangeContainer'.static.CreateChangeState("S1 native test objective");
    B=XComGameState_BattleData(G.ModifyStateObject(B.Class,B.ObjectID));
    B.CompleteObjective('DestroyFacility');
    `TACTICALRULES.SubmitGameState(G);
    `log("S1T scripted goal" @ B.m_iMissionID @ int(B.OneStrategyObjectiveCompleted()));

    `TACTICALRULES.EndBattle(Battle.GetHumanPlayer());
}

function CheckFlight()
{
    local XComPlayerController PC;
    PC=XComPlayerController(class'WorldInfo'.static.GetWorldInfo().GetALocalPlayerController());
    if(PC!=none && PC.bSeamlessTravelDestinationLoaded && !PC.WorldInfo.bContinueToSeamlessTravelDestination)
    {
        `log("S1T confirm loading");
        PC.CleanupDropshipStart();
        PC.WorldInfo.bContinueToSeamlessTravelDestination=true;
    }
}
