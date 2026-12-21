"""Arithmetic regression. Exercise the pure UC function bodies with a C++ adapter.
No engine, save reader, interception, or claim about native UE rounding at ties.
"""
from pathlib import Path
import subprocess
import tempfile

root = Path(__file__).parent
uc = (root / "GRS1Amounts.uc").read_text()
body = uc[uc.index("static function"):].replace("static function", "static")
body = body.replace("local int", "int").replace("out int Delivered", "int& Delivered")
cpp = """
#include <cassert>
#include <cmath>
#include <cstdio>
static int Round(float x) { return std::lround(x); }
static float Abs(int x) { return std::abs(float(x)); }
""" + body + """
int main() {
    int got = 0;
    for (int base : {160,600}) {
        for (int rate : {0,-10,10,-30,30,-35,35}) {
            int input = InputFor(base,0,0,rate,false);
            assert(input == base*rate/100);
            assert(Reconcile(47, 100, base+input+47-100, base+input, got));
            assert(got == base+input);
        }
    }
    assert(InputFor(175,0,0,10,false)==17);
    assert(InputFor(175,0,0,-10,false)==-17);
    assert(InputFor(100000,0,0,35,false)==35000);
    // 175 regions + 11 earlier contribution - 25 upkeep.
    int raw = 175+11-25;
    assert(Net(raw,20,0.25f)==145);
    int input = InputFor(raw,20,0.25f,35,false);
    assert(Net(raw+input,20,0.25f)==195);
    assert(Reconcile(47,160,82,195,got) && got==195);
    assert(!Reconcile(47,159,82,195,got));
    assert(!Reconcile(47,160,82,0,got));
    assert(InputFor(600,0,0,35,true)==0);
    assert(InputFor(0,0,0,35,false)==0);
    assert(InputFor(-30,0,0,35,false)==0);
    assert(InputFor(160,0,0,36,false)==0);
    for (int i=1;i<=2000;++i) {
        for (int pct : {-35,-10,0,10,35}) {
            int d = InputFor(i,20,0.25f,pct,false);
            int net = Net(i,20,0.25f);
            int change = Net(i+d,20,0.25f)-net;
            assert(change*pct>=0 && Abs(change)<=Abs(net*pct/100));
        }
    }
    printf("PASS arithmetic 14 base/rate, 10000 bounds, guards, +%d input; 145 -> 195, cache 47 -> 242\\n",input);
}
"""
with tempfile.TemporaryDirectory() as tmp:
    exe = str(Path(tmp) / "check")
    subprocess.run(["g++", "-std=c++17", "-include", "initializer_list", "-x", "c++",
                    "-", "-o", exe], input=cpp, text=True, check=True)
    subprocess.run([exe], check=True)

# Fixture of the distribution order in XComGameState_ResourceCache.uc:55-78,165-189.
# Persist a synthetic snapshot between portions, never touch a game save.
import json
state = dict(month=1, wallet=424, remaining=160, next_scan=82, per_scan=80)
for expected in [82, 80, 80]:
    restored = json.loads(json.dumps(state))
    assert restored == state and restored["month"] == 1
    state = restored
    assert state["next_scan"] == expected
    state["wallet"] += state["next_scan"]
    state["next_scan"] = min(state["remaining"], state["per_scan"])
    state["remaining"] -= state["next_scan"]
    assert state["wallet"] + state["remaining"] + state["next_scan"] == 666
assert state["next_scan"] == state["remaining"] == 0 and state["wallet"] == 666
print("PASS synthetic portions 82+80+80, wallet 424 -> 666, JSON round trips only")
