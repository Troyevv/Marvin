class GRS1Amounts extends Object;

// Same order and two distinct Round calls as GetSuppliesReward_CH.
static function int Net(int Raw, int Bonus, float Loss)
{
    Raw += Round(float(Raw) * (float(Bonus) / 100.0));
    return Raw - Round(float(Raw) * Loss);
}

// A change to the incoming tuple, not a second payment.
// Search only monotone, positive income. Keep the nearest attainable delta
// towards zero and leave an unrepresentable change at zero.
static function int InputFor(int Raw, int Bonus, float Loss, int Rate, bool Skip)
{
    local int Base, Goal, Lo, Hi, Mid, Step, Candidate, Change;
    if (Skip || Raw <= 0 || Bonus < 0 || Loss < 0 || Loss >= 1 ||
        Rate == 0 || Rate < -35 || Rate > 35) return 0;
    Base = Net(Raw, Bonus, Loss);
    if (Base <= 0) return 0;
    Goal = int(float(Base) * Abs(Rate) / 100.0);
    if (Goal == 0) return 0;
    Step = (Rate > 0) ? 1 : -1;
    Lo = 0;
    Hi = Raw;
    while (Lo < Hi)
    {
        Mid = Lo + (Hi - Lo + 1) / 2;
        Change = Step * (Net(Raw + Step * Mid, Bonus, Loss) - Base);
        if (Change > Goal) Hi = Mid - 1;
        else Lo = Mid;
    }
    Candidate = Net(Raw + Step * Lo, Bonus, Loss);
    if (Step * (Candidate - Base) <= 0 || Candidate <= 0) return 0;
    return Step * Lo;
}

static function bool Reconcile(int OldCache, int Remaining, int NextScan,
    int Expected, out int Delivered)
{
    Delivered = Remaining + NextScan - OldCache;
    return OldCache >= 0 && Remaining >= 0 && NextScan >= 0 &&
        Expected > 0 && Delivered == Expected;
}
