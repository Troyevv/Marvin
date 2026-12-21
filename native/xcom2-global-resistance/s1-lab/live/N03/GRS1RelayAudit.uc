class GRS1RelayAudit extends X2EventListener;

// Observation only. Floor candidates never imply safe placement.
static function array<X2DataTemplate> CreateTemplates()
{
    local CHEventListenerTemplate L;
    local array<X2DataTemplate> T;
    `CREATE_X2TEMPLATE(class'CHEventListenerTemplate',L,'GRS1RelayAuditEvent');
    L.RegisterInTactical = true;
    L.AddCHEvent('PostAliensSpawned',Audit,ELD_Immediate);
    T.AddItem(L);
    return T;
}

static function bool Blocked(XComGameState G, TTile Cell)
{
    local XComGameState_Unit U;
    local array<StateObjectReference> Units;
    local TTile T;
    local array<TTile> Body;
    Units = `XWORLD.GetUnitsOnTile(Cell);
    if (Units.Length > 0 || `XWORLD.IsTileBlockedByUnitFlag(Cell) ||
        `XWORLD.IsTileFullyOccupied(Cell) || `XWORLD.IsTileOccupied(Cell)) return true;
    foreach G.IterateByClassType(class'XComGameState_Unit',U)
    {
        if (U.bTileLocationAmbiguous || U.TileLocation == Cell) return true;
        Body.Length = 0;
        U.GetVisibilityLocation(Body);
        foreach Body(T) if (T == Cell) return true;
    }
    return false;
}

static function EventListenerReturn Audit(Object D,Object S,XComGameState G,name E,Object C)
{
    local XComGameState_BattleData B;
    local XComGameState_MissionSite M;
    local XComGameState_InteractiveObject Obj;
    local XComGameState_AIGroup Group;
    local array<X2DownloadableContentInfo> Overrides;
    local array<vector> Points;
    local XComGroupSpawn Zone;
    local vector Target, Fwd, Right, Offset, V;
    local TTile SpotCell, OriginCell;
    local int Idx, RelayCount, LeftCount, RightCount;
    if (G == none || `PARCELMGR == none || `XWORLD == none) return ELR_NoInterrupt;
    foreach G.IterateByClassType(class'XComGameState_BattleData',B) break;
    CHReleaseLog("S1-03 event" @ int(B!=none),'GRS1Relay');
    if (B == none || B.MapData.ActiveMission.sType != "DestroyRelay" ||
        B.RewardUnits.Length != 0 || B.m_bIsFirstMission) return ELR_NoInterrupt;
    M = XComGameState_MissionSite(`XCOMHISTORY.GetGameStateForObjectID(B.m_iMissionID));
    Idx = B.MapData.ObjectiveParcelIndex;
    if (M == none || M.Source != 'MissionSource_GuerillaOp' ||
        M.GeneratedMission.SitReps.Length != 0 || Idx < 0 ||
        Idx >= B.MapData.ParcelData.Length)
        return ELR_NoInterrupt;
    CHReleaseLog("S1-03 layout" @ B.MapData.ActiveMissionSchedule @ B.MapData.PlotMapName @ B.MapData.Biome @ B.GetAlertLevel() @ B.MapData.ParcelData[Idx].MapName,'GRS1Relay');
    Overrides = `DLCHOOKMGR.GetDLCInfos('GetValidFloorSpawnLocations');
    CHReleaseLog("S1-03 overrides" @ Overrides.Length,'GRS1Relay');
    if (Overrides.Length != 0) return ELR_NoInterrupt;
    Zone = `PARCELMGR.SoldierSpawn;
    if (Zone == none || !`XWORLD.GetFloorTileForPosition(Zone.Location,OriginCell)) return ELR_NoInterrupt;
    RelayCount = 0;
    foreach G.IterateByClassType(class'XComGameState_InteractiveObject',Obj)
    {
        if (InStr(Obj.ArchetypePath,"ARC_RelayTransmitter_Anim_") == -1) continue;
        Target = `XWORLD.GetPositionFromTileCoordinates(Obj.TileLocation);
        RelayCount++;
    }
    CHReleaseLog("S1-03 targets" @ RelayCount,'GRS1Relay');
    if (RelayCount != 1) return ELR_NoInterrupt;
    Fwd = Target - Zone.Location;
    Fwd.Z = 0;
    if (VSizeSq(Fwd) < 1) return ELR_NoInterrupt;
    Right = vect(0,0,1) cross Fwd;
    CHReleaseLog("S1-03 audit only" @ B.m_iMissionID @ B.iLevelSeed @ Zone.Location @ Target,'GRS1Relay');
    foreach G.IterateByClassType(class'XComGameState_AIGroup',Group)
        CHReleaseLog("S1-03 existing" @ Group.EncounterID @ Group.m_arrMembers.Length,'GRS1Relay');
    Zone.GetValidFloorLocations(Points,B.MapData.ActiveMission.SquadSpawnSizeOverride);
    LeftCount = 0;
    RightCount = 0;
    foreach Points(V)
    {
        if (!`XWORLD.GetFloorTileForPosition(V,SpotCell) || SpotCell.Z != OriginCell.Z ||
            !`XWORLD.IsPositionOnFloorAndValidDestination(V) || Blocked(G,SpotCell)) continue;
        Offset = `XWORLD.GetPositionFromTileCoordinates(SpotCell) - Zone.Location;
        Offset.Z = 0;
        if ((Offset dot Fwd) >= 0 || (Offset dot Right) == 0) continue;
        if ((Offset dot Right) < 0) LeftCount++;
        else RightCount++;
        CHReleaseLog("S1-03 candidate" @ ((Offset dot Right)<0 ? "A" : "B") @
            SpotCell.X @ SpotCell.Y @ SpotCell.Z @ VSizeSq(Offset),'GRS1Relay');
    }
    CHReleaseLog("S1-03 unverified" @ LeftCount @ RightCount,'GRS1Relay');
    return ELR_NoInterrupt;
}
