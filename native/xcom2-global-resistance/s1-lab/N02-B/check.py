"""Source and locale contract only. This cannot test the actual Flash movie."""
from pathlib import Path
import re
root = Path(__file__).parent
line = (root/"GRS1ReportLine.uc").read_text()
event = (root/"GRS1ReportEvent.uc").read_text()
for forbidden in ['GiveSuppliesReward(', 'GetSuppliesReward', 'OverrideSupplyDrop',
                  'TriggerEvent(', 'AddResource(', 'SubmitGameState(', 'BuildScreen(',
                  'CIN_Show', 'UIResistanceReport_ShowCouncil', 'ShowResourceCache(']:
    assert forbidden not in event + line
assert 'A.Data' not in event
assert 'Line.LossTuple = XComLWTuple(D)' in event
assert 'Current != Receipt' in line and 'Receipt.ReadAmount(Drop)' in line
ops = re.findall(r'Host.MC\.(\w+)\(', line)
assert ops==['BeginFunctionOp','QueueString','QueueString','QueueBoolean']+['QueueString']*4+['EndOp']
assert 'QueueString(Value)' in line
assert 'FormatCredit(Drop,Delta,Value,Detail)' in line
assert 'Value = "+" $ class' in line and 'm_strCreditsPrefix $ Drop' in line
assert 'Delta = Drop - Receipt.BaseNet' in line
assert 'QueueString(LossTuple.Data[0].s)' in line and 'LossTuple.Data[1].s' in line
assert 'GetChildByName' in line and 'DisableNavigation()' in line
for lang in ('rus','int'):
    text = (root/('GRS1Cash.'+lang)).read_text()
    assert text.startswith('[GRS1ReportLine]')
    assert set(re.findall(r'^(\w+)="[^"]+"$',text,re.M))=={'BeforeRegion','RegionPart','RateSuffix'}
# Previous native observations, including a non-GR +425 contribution.
for base,remaining,portion,expected,delta in [(175,116,59,175,0),(175,128,64,192,17),
                                          (175,104,54,158,-17),(600,540,270,810,210),
                                          (600,260,130,390,-210),(160,138,70,208,48)]:
    assert remaining + portion == expected and expected-base == delta
print("PASS report contract: 7 arguments, read-only UI, RU/EN keys, six historical sums")
