class GRS1ReportEvent extends X2EventListener;

static function array<X2DataTemplate> CreateTemplates()
{
    local CHEventListenerTemplate L;
    local array<X2DataTemplate> T;
    `CREATE_X2TEMPLATE(class'CHEventListenerTemplate',L,'GRS1ReportEventHook');
    L.RegisterInStrategy = true;
    L.AddCHEvent('OverrideSupplyLossStrings',Capture,ELD_Immediate,1);
    T.AddItem(L);
    return T;
}

// At this point the game's Scaleform operation is still open. Keep a reference
// to the same tuple so later listeners' strings survive. Never mutate the tuple.
static function EventListenerReturn Capture(Object D,Object S,XComGameState G,name E,Object C)
{
    local UIResistanceReport Page;
    local GRS1ReportLine Line;
    local GRS1Receipt P;
    local int Drop;
    Page = UIResistanceReport(S);
    if (Page == none || Page.Class != class'UIResistanceReport' || Page.bIsRemoved ||
        XComLWTuple(D) == none || XComLWTuple(D).Id != E) return ELR_NoInterrupt;
    P = GRS1Receipt(`XCOMHISTORY.GetSingleGameStateObjectForClass(class'GRS1Receipt',true));
    if (P == none || !P.ReadAmount(Drop)) return ELR_NoInterrupt;
    Line = new class'GRS1ReportLine';
    Line.Host = Page;
    Line.LossTuple = XComLWTuple(D);
    Line.Receipt = P;
    Page.SetTimer(0.01,false,'ShowReceipt',Line);
    return ELR_NoInterrupt;
}
