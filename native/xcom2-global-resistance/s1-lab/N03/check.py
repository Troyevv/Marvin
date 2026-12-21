"""Check that the audit cannot add units. No synthetic map is accepted."""
from pathlib import Path
s=Path(__file__).with_name('GRS1RelayAudit.uc').read_text()
for required in ['PostAliensSpawned','DestroyRelay','Guerilla_D1_Standard','MissionSource_GuerillaOp',
                 'Plot_TWN_Guerilla_LgObj_Ravine','lg_Church_02','ARC_RelayTransmitter_Anim_',
                 'GetValidFloorLocations','GetUnitsOnTile','GetVisibilityLocation','IsTileOccupied',
                 'IsTileFullyOccupied','IsTileBlockedByUnitFlag','IsPositionOnFloorAndValidDestination']:
    assert required in s
for forbidden in ['SpawnAllAliens(', 'CreateUnit(', 'ModifyStateObject(', 'CreateNewStateObject(',
                  'SetControllingPlayer(', 'SubmitGameState(', 'SetTileBlockedByUnitFlag(', 'SYNC_RAND',
                  'SetVisibilityLocation', 'PostEncounterCreation', 'SpawnVIP', 'RemoveStateObject(']:
    assert forbidden not in s
print('PASS read-only audit contract. No tile or AI actor has been verified.')
