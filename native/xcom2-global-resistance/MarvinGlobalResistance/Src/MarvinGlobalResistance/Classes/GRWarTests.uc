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

    CHReleaseLog("MARVIN_GR_TEST_RULES " $ (bPassed ? "PASS" : "FAIL"), 'MarvinGlobalResistance');
}
