class GRS1Meter extends X2EventListener config(GRS1Cash);

// Fixture only. One controlled extra handler, never deployed with the lab module.
var config int Probe;

static function array<X2DataTemplate> CreateTemplates()
{
    local array<X2DataTemplate> T;
    local CHEventListenerTemplate L;
    if(default.Probe<1 || default.Probe>6) return T;
    `CREATE_X2TEMPLATE(class'CHEventListenerTemplate',L,'GRS1FixtureInput');
    L.RegisterInStrategy=true;
    L.AddCHEvent('OverrideSupplyDrop',Inject,ELD_Immediate,default.Probe==2 ? 5 : 30);
    T.AddItem(L);
    return T;
}

static function EventListenerReturn Inject(Object D,Object S,XComGameState G,name E,Object C)
{
    local XComLWTuple A;
    A=XComLWTuple(D);
    if(G==none || A==none || A.Id!=E || A.Data.Length!=2 ||
        A.Data[0].Kind!=XComLWTVBool || A.Data[1].Kind!=XComLWTVInt)
        return ELR_NoInterrupt;
    `log("S1A external in" @ default.Probe @ int(A.Data[0].b) @ A.Data[1].i);
    switch(default.Probe)
    {
        case 1: A.Data[1].i+=11; break;
        case 2: A.Data[1].i=50; break;
        case 3: A.Data[0].b=true; A.Data[1].i=225; break;
        case 4: A.Data[1].i-=150; break;
        case 5: A.Data[1].i-=15; break;
        case 6: A.Data[1].i+=425; break;
    }
    `log("S1A external out" @ default.Probe @ int(A.Data[0].b) @ A.Data[1].i);
    return ELR_NoInterrupt;
}
