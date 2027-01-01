class GRLanding extends Object;

// Short-lived planner for a verified intervention start state. WotC owns
// the squad spawn. Only the two preplaced encounter rosters are candidates.
var XComWorldData Grid;
var array<XComGameState_Unit> Cell, Garrison, Squad;
var array<TTile> Occupied, Approach;
var vector Insertion;
var float StepSize;

function int TileIndex(const out array<TTile> Tiles,TTile T)
{
    local int I;
    for(I=0;I<Tiles.Length;++I)
        if(Tiles[I]==T) return I;
    return INDEX_NONE;
}

function bool FreeFloor(TTile T,XComGameState_Unit U,optional bool Walking)
{
    local vector Point;
    if(Grid.IsTileOutOfRange(T) || TileIndex(Occupied,T)!=INDEX_NONE ||
       Grid.IsTileBlockedByUnitFlag(T) || Grid.IsTileOccupied(T) ||
       !Grid.IsFloorTileAndValidDestination(T,U) || !Grid.CanUnitsEnterTile(T)) return false;
    Point=Grid.GetPositionFromTileCoordinates(T);
    return !Grid.TileContainsFire(T) && !Grid.TileContainsPoison(T) && !Grid.TileContainsAcid(T) &&
        (Walking || !Grid.IsInNoSpawnZone(Point));
}

// Find possible firing points within a conservative single move, not just
// a Euclidean disc through walls. Leave the actual move to the player.
function FindApproach(XComGameState_Unit U,vector Axis)
{
    local TTile T;
    local vector V,Side,Sample;
    local int I,J,Reach,Found;
    local array<TTile> Route;
    Reach=Clamp(int(U.GetCurrentStat(eStat_Mobility)/1.5)-1,1,7);
    Side.X=-Axis.Y;
    Side.Y=Axis.X;
    V=Grid.GetPositionFromTileCoordinates(U.TileLocation);
    for(I=Reach;I>=2;I-=2)
    {
        for(J=-2;J<=2;J+=2)
        {
            Sample=V+(Axis*I+Side*J)*StepSize;
            T=Grid.GetTileCoordinatesFromPosition(Sample);
            if(!FreeFloor(T,U,true) || TileIndex(Approach,T)!=INDEX_NONE) continue;
            Sample=Grid.GetPositionFromTileCoordinates(T);
            // Do not stop at the first open square on the approach.
            if(!FacesLine(Sample)) continue;
            Route.Length=0;
            if(class'X2PathSolver'.static.BuildPath(U,U.TileLocation,T,Route,true) &&
                Route.Length>0 && Route.Length<=Reach+1)
            {
                Approach.AddItem(T);
                ++Found;
                if(Found>=3) return;
            }
        }
    }
}

function bool FacesLine(vector Point)
{
    local XComGameState_Unit Enemy;
    local vector From;
    local float Angle;
    foreach Garrison(Enemy)
    {
        From=Grid.GetPositionFromTileCoordinates(Enemy.TileLocation);
        if(Grid.GetCoverTypeForTarget(From,Point,Angle)!=CT_None) return true;
    }
    return false;
}

function bool CanEngage(TTile Target,vector Enemy)
{
    local TTile T;
    local vector Point;
    local float Angle;
    local GameRulesCache_VisibilityInfo Info;
    foreach Approach(T)
    {
        Point=Grid.GetPositionFromTileCoordinates(T);
        if(VSize(Point-Enemy)<=17*StepSize &&
            Grid.GetCoverTypeForTarget(Enemy,Point,Angle)!=CT_None &&
            Grid.CanSeeTileToTile(T,Target,Info)) return true;
    }
    return false;
}

// Evaluate incoming fire from the actual opposing line. One exposed flank
// matters even when the average protection against a large pod looks good.
function int Rate(TTile T,bool Ally,const out array<XComGameState_Unit> Threats)
{
    local XComGameState_Unit Other;
    local GameRulesCache_VisibilityInfo Info;
    local ECoverType Shield;
    local vector V,From;
    local float Angle,Range;
    local int Points,Seen,Open,Near;
    local TTile Neighbor;
    V=Grid.GetPositionFromTileCoordinates(T);
    Near=1000;
    foreach Threats(Other)
    {
        From=Grid.GetPositionFromTileCoordinates(Other.TileLocation);
        Range=VSize(V-From)/StepSize;
        if(Range<5) return -10000;
        Near=Min(Near,int(Range));
        if(Range>18 || !Grid.CanSeeTileToTile(Other.TileLocation,T,Info))
        {
            Points+=36;
            continue;
        }
        ++Seen;
        Shield=Grid.GetCoverTypeForTarget(From,V,Angle);
        if(Shield==CT_Standing) Points+=65;
        else if(Shield==CT_MidLevel) Points+=44;
        else { Points-=24; ++Open; }
    }
    Points=Points/Max(1,Threats.Length);
    if(Open>0) Points-=24;
    if(Seen>0) Points+=14;
    Points-=4*Max(0,Near-13);
    Range=VSize(Insertion-V)/StepSize;
    if(!Ally)
    {
        foreach Squad(Other)
            if(VSize(Grid.GetPositionFromTileCoordinates(Other.TileLocation)-V)<11*StepSize)
                return -10000;
        if(Range<15) Points-=45;
        if(CanEngage(T,V)) Points+=18;
    }
    Points-=5*Max(0,int(Range)-(Ally ? 12 : 21));
    foreach Occupied(Neighbor)
        if(VSize(Grid.GetPositionFromTileCoordinates(Neighbor)-V)<1.6*StepSize) Points-=6;
    return Points;
}

function Place(XComGameState_Unit U,bool Ally,const out array<XComGameState_Unit> Threats)
{
    local TTile Origin,Anchor,Best,T;
    local vector V,Shift,Sample;
    local int I,J,K,BestScore,Score,Limit,Excess;
    local array<TTile> Route;
    Origin=U.TileLocation;
    K=TileIndex(Occupied,Origin);
    if(K==INDEX_NONE || Grid.IsTileOutOfRange(Origin)) return;
    Occupied.Remove(K,1);
    Best=Origin;
    BestScore=Rate(Origin,Ally,Threats);
    V=Grid.GetPositionFromTileCoordinates(Origin);
    Shift=Insertion-V;
    Shift.Z=0;
    // Some plots only offer distant drops. Keep the lane, but also search
    // a nearer pocket connected to the native anchor on the same floor.
    Excess=Clamp(int(VSize(Shift)/StepSize)-(Ally ? 11 : 20),0,16);
    for(K=0;K<2;++K)
    {
        Anchor=Origin;
        if(K==1)
        {
            if(Excess<4) break;
            Sample=V+Normal(Shift)*StepSize*Excess;
            Anchor=Grid.GetTileCoordinatesFromPosition(Sample);
            Anchor.Z=Origin.Z;
        }
        Limit=K==0 ? 4 : 3;
        for(I=-Limit;I<=Limit;++I)
        {
            for(J=-Limit;J<=Limit;++J)
            {
                if(I*I+J*J>Limit*Limit) continue;
                T=Anchor;
                T.X+=I;
                T.Y+=J;
                if(T==Origin || !FreeFloor(T,U)) continue;
                Score=Rate(T,Ally,Threats)-int(Abs(I)+Abs(J));
                if(Score<=BestScore) continue;
                Route.Length=0;
                if(!class'X2PathSolver'.static.BuildPath(U,Origin,T,Route) ||
                    Route.Length==0 || Route.Length>8+K*Excess) continue;
                BestScore=Score;
                Best=T;
            }
        }
    }
    Occupied.AddItem(Best);
    if(Best==Origin) return;
    Grid.ClearTileBlockedByUnitFlag(U);
    U.SetVisibilityLocation(Best);
    Grid.SetTileBlockedByUnitFlag(U);
}

function Arrange(XComGameState StartState,GRDeployment D,XComGameState_BattleData Battle)
{
    local XComGameState_Unit U;
    local int I;
    local vector Axis;
    Grid=`XWORLD;
    if(Grid==none || !D.bBound || !D.OwnsBattle(Battle)) return;
    StepSize=class'XComWorldData'.const.WORLD_StepSize;
    foreach StartState.IterateByClassType(class'XComGameState_Unit',U)
    {
        if(Grid.IsTileOutOfRange(U.TileLocation)) continue;
        Occupied.AddItem(U.TileLocation);
        if(U.GetTeam()!=eTeam_XCom) continue;
        Squad.AddItem(U);
        Insertion+=Grid.GetPositionFromTileCoordinates(U.TileLocation);
    }
    if(Squad.Length==0) return;
    Insertion=Insertion/Squad.Length;
    for(I=0;I<D.Slots.Length;++I)
    {
        U=XComGameState_Unit(StartState.GetGameStateForObjectID(D.Slots[I].UnitRef.ObjectID));
        if(U==none || Grid.IsTileOutOfRange(U.TileLocation)) return;
        if(D.Slots[I].bAlly) Cell.AddItem(U);
        else Garrison.AddItem(U);
    }
    if(Cell.Length==0 || Garrison.Length==0) return;
    Axis=Battle.MapData.ObjectiveLocation-Insertion;
    Axis.Z=0;
    foreach Squad(U) FindApproach(U,Normal(Axis));
    // The smaller cell evaluates the final ADVENT firing directions last.
    foreach Garrison(U) Place(U,false,Cell);
    foreach Cell(U) Place(U,true,Garrison);
}
