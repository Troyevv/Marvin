class GRWarTests extends Object dependson(GRWarState);

static function Run()
{
    local GRWarState.GRRegion First, Second;
    local StateObjectReference Ref;
    local int StateA, StateB, NextA, NextB, Step, Losses, Completed;
    local bool bPassed, bResistanceWon, bAdventWon;
    local TDateTime Earlier, Completion;

    First = class'GRWarRules'.static.CreateRegion(Ref, 'Test', 0);
    Second = First;
    StateA = 42;
    StateB = StateA;
    NextA = 1;
    NextB = NextA;
    bPassed = true;

    for (Step = 1; Step <= 240; ++Step)
    {
        class'GRWarRules'.static.Advance(First, Step, false, StateA, NextA);
        class'GRWarRules'.static.Advance(Second, Step, false, StateB, NextB);
        bPassed = bPassed && First == Second && StateA == StateB && NextA == NextB;
        if (First.LastConflictId != Completed)
        {
            Completed = First.LastConflictId;
            bResistanceWon = bResistanceWon || First.LastWinner == 1;
            bAdventWon = bAdventWon || First.LastWinner == -1;
        }
    }

    Losses = First.Resistance.Losses + First.Advent.Losses;
    bPassed = bPassed && Completed > 1 && Losses > 0 && bResistanceWon && bAdventWon;
    bPassed = bPassed && class'GRWarRules'.static.Power(First.Resistance, true) >
        class'GRWarRules'.static.Power(First.Resistance, false);
    bPassed = bPassed && class'GRWarRules'.static.ResistanceWeapon(false) == 'MilitiaRifle_CV' &&
        class'GRWarRules'.static.ResistanceWeapon(true) == 'MilitiaRifle_MG';

    class'X2StrategyGameRulesetDataStructures'.static.SetTime(Earlier, 6, 0, 0, 3, 5, 2035);
    Completion = Earlier;
    class'X2StrategyGameRulesetDataStructures'.static.AddHours(Completion, 6);
    bPassed = bPassed &&
        !class'X2DownloadableContentInfo_MarvinGlobalResistance'.static.IsDue(Completion, Earlier) &&
        class'X2DownloadableContentInfo_MarvinGlobalResistance'.static.IsDue(Completion, Completion);

    First = class'GRWarRules'.static.CreateRegion(Ref, 'Test', 1);
    First.bResistanceInitiated = true;
    First.ConflictId = 1;
    Second = First;
    StateA = 42;
    StateB = StateA;
    NextA = 2;
    NextB = NextA;
    class'GRWarRules'.static.Advance(First, 2, false, StateA, NextA);
    class'GRWarRules'.static.Advance(Second, 2, true, StateB, NextB);
    bPassed = bPassed && Second.Advantage > First.Advantage && StateA == StateB;

    First.Site.ObjectID = 42;
    Second = First;
    class'GRWarRules'.static.FinishIntervention(First, 2);
    bPassed = bPassed && First.LastIntervention == 1 && First.Site.ObjectID == 0 &&
        First.ConflictId == 1 && First.Control == Second.Control && First.CombatRound == Second.CombatRound;
    Second.Advent.Strength = 0;
    class'GRWarRules'.static.FinishIntervention(Second, 2);
    bPassed = bPassed && Second.ConflictId == 0 && Second.LastWinner == 1 &&
        Second.LastConflictId == 1 && Second.Control == First.Control + 20;

    if (`XCOMHQ != none && class'X2DownloadableContentInfo_MarvinGlobalResistance'.static.CanStart())
        bPassed = CheckOpening() && bPassed;
    CHReleaseLog("MARVIN_GR_TEST_RULES " $ (bPassed ? "PASS" : "FAIL"), 'MarvinGlobalResistance');
}

// Run the actual new-game initializer against the loaded world's region
// references, then discard the entire transaction without publishing it.
static function bool CheckOpening()
{
    local XComGameState Scratch;
    local GRWarState W;
    local GRWarState.GRRegion R;
    local GRWarState.GRSector S;
    local int I, Cells, Troops, Occupied, Base;
    local bool Valid;

    Scratch = class'XComGameStateContext_ChangeContainer'.static.CreateChangeState("GR: opening regression");
    W = class'X2DownloadableContentInfo_MarvinGlobalResistance'.static.CreateWar(Scratch, true);
    Valid = class'GRFronts'.static.Bootstrap(W, class'XComGameState_GeoscapeEntity'.static.GetCurrentTime());
    for (I=0; I<W.Sectors.Length; ++I)
    {
        R = W.Regions[I];
        S = W.Sectors[I];
        Cells += W.Ready(R.Resistance.Id) + W.Ready(S.Militia.Reserve.Id);
        Troops += W.Ready(R.Advent.Id) + W.Ready(S.Garrison.Reserve.Id);
        if (R.Control <= -25 && S.ReportControl == -1) ++Occupied;
        Valid = Valid && W.Ready(R.Resistance.Id) >= W.Rules.Minimum &&
            S.ReportR == W.CellSize + W.CellReserve && S.ReportA == W.Rules.Initial * 2;
    }
    Base = class'GRFronts'.static.Muster(W,R,S,0,0);
    Valid = Valid && W.bOccupiedStart && Occupied == W.Regions.Length && Cells + Troops == W.Roster.Length &&
        class'GRFronts'.static.Muster(W,R,S,1,0) > Base && class'GRFronts'.static.Muster(W,R,S,0,1) > Base &&
        !class'GRFronts'.static.Bootstrap(W, W.NextStepTime);
    if(Valid) Valid=CheckInfluence(W);
    CHReleaseLog("MARVIN_GR_OPENING " $ Occupied @ Cells @ Troops @ W.Roster.Length @ int(Valid), 'MarvinGlobalResistance');
    `XCOMHISTORY.CleanupPendingGameState(Scratch);
    return Valid;
}

// Mutates only the disposable opening test state. No campaign awards.
static function bool CheckInfluence(GRWarState W)
{
    local GRWarState.GREntry Failure,Again;
    local int UntilStep;
    W.Step=10;
    W.Regions[0].Control=-70;
    W.Sectors[0].DisruptedUntil=11;
    if(class'GRInfluence'.static.SupplySignal(W,0)!=-10*(100-Clamp(class'GRInfluence'.default.SignalReliefPct,0,50))) return false;
    W.Step=11;
    if(class'GRInfluence'.static.SupplySignal(W,0)!=-1000) return false;
    W.Regions[0].Control=0;
    W.Regions[0].ConflictId=8;
    W.Regions[0].bResistanceInitiated=false;
    if(class'GRInfluence'.static.SupplySignal(W,0)!=0) return false;
    Failure.Kind=4;
    Failure.Outcome=-1;
    class'GRInfluence'.static.Pressure(W,0,Failure);
    UntilStep=W.Districts[0].PressureUntil;
    if(UntilStep!=W.Step+Failure.Earned || class'GRInfluence'.static.LocalRate(W,0)>=0) return false;
    ++W.Step;
    class'GRInfluence'.static.Pressure(W,0,Again);
    if(Again.Earned!=0 || UntilStep!=W.Districts[0].PressureUntil) return false;
    W.Step=UntilStep;
    if(class'GRInfluence'.static.LocalRate(W,0)!=0) return false;
    class'GRInfluence'.static.Pressure(W,0,Again);
    if(Again.Earned!=0) return false;
    W.Step+=8;
    class'GRInfluence'.static.Pressure(W,0,Again);
    return Again.Earned>0 && Again.Earned<=Failure.Earned &&
        class'GRInfluence'.static.ContactHours(72)<72;
}

// Optional evidence for native acceptance only. Never change the game state,
// publish personal details, or add fields to the Marvin protocol.
static function TraceStrategy(GRWarState War)
{
    local XComGameState_HeadquartersAlien Aliens;
    local XComGameState_HeadquartersXCom HQ;
    local XComGameState_AdventChosen Chosen;
    local XComGameState_MissionSite Mission;
    local XComGameState_Tech Research;
    local GRWarState.GRMember Member;
    local TDateTime Now;
    local string Members, Summary;

    HQ = `XCOMHQ;
    Aliens = XComGameState_HeadquartersAlien(`XCOMHISTORY.GetSingleGameStateObjectForClass(class'XComGameState_HeadquartersAlien', true));
    if (HQ == none || Aliens == none)
        return;

    Now = class'XComGameState_GeoscapeEntity'.static.GetCurrentTime();
    Research = HQ.GetCurrentResearchTech();
    Summary = "MARVIN_GR_AUDIT " $ War.Step @ "minute=" $
        (class'X2StrategyGameRulesetDataStructures'.static.GetHour(Now) * 60 +
        class'X2StrategyGameRulesetDataStructures'.static.GetMinute(Now));
    Summary $= " due=" $ class'X2StrategyGameRulesetDataStructures'.static.DifferenceInMinutes(War.NextStepTime, Now);
    Summary $= " force=" $ Aliens.GetForceLevel() @ "doom=" $ Aliens.GetCurrentDoom() @ "chosen=" $ int(Aliens.bChosenActive);
    Summary $= " supplies=" $ HQ.GetSupplies() @ "intel=" $ HQ.GetIntel() @ "crew=" $ HQ.Crew.Length;
    Summary $= " techs=" $ HQ.TechsResearched.Length @ "project=" $ (Research == none ? "none" : string(Research.GetMyTemplateName()));
    Summary $= " story=" $ int(class'XComGameState_HeadquartersXCom'.static.IsObjectiveCompleted('XP0_M1_LostAndAbandonedComplete'));
    foreach `XCOMHISTORY.IterateByClassType(class'XComGameState_AdventChosen', Chosen)
        Summary $= " C=" $ Chosen.ObjectID $ "/" $ int(Chosen.bMetXCom) $ "/" $ int(Chosen.bDefeated) $ "/" $ Chosen.KnowledgeScore;
    CHReleaseLog(Summary, 'MarvinGlobalResistance');

    foreach `XCOMHISTORY.IterateByClassType(class'XComGameState_MissionSite', Mission)
    {
        if (Mission.Available)
            CHReleaseLog("MARVIN_GR_MAP " $ War.Step @ Mission.ObjectID @ string(Mission.Source) @ Mission.Rewards.Length @ Mission.Doom, 'MarvinGlobalResistance');
    }
    foreach War.Roster(Member)
    {
        if (Member.bIdentified || Member.Wounds > 0)
            Members $= " " $ Member.Formation $ "/" $ Member.Serial $ "/" $ Member.Wounds $ "/" $ Member.Experience $ "/" $ int(Member.bIdentified);
    }
    CHReleaseLog("MARVIN_GR_ROSTER " $ War.Step $ Members, 'MarvinGlobalResistance');
}

static function bool PauseBeforeFinalRound(GRWarState War, TDateTime Now, int ConflictId)
{
    local int i, Minutes;
    local XGGeoscape Map;

    i = War.Regions.Find('ConflictId', ConflictId);
    if (i == INDEX_NONE)
        return true;
    if (War.Regions[i].CombatRound != class'GRWarRules'.const.RoundsPerConflict - 1)
        return false;
    Minutes = class'X2StrategyGameRulesetDataStructures'.static.DifferenceInMinutes(War.NextStepTime, Now);
    if (Minutes <= 0 || Minutes > 22)
        return false;
    Map = `GAME.GetGeoscape();
    if (Map == none || !Map.IsScanning())
        return false;
    Map.Pause();
    CHReleaseLog("MARVIN_GR_TEST_PAUSE " $ ConflictId @ Minutes, 'MarvinGlobalResistance');
    return true;
}
