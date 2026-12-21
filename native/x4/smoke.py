"""Run with python native/x4/smoke.py [wine64] /path/to/stock/lua.exe."""
from pathlib import Path
import subprocess
import sys

from marvin.gaming.x4_live.bridge import GameBridge

if __name__ == "__main__":
    script = Path(__file__).resolve()
    root = script.parents[2] / "src/marvin/gaming/x4_live"
    bridge = GameBridge(root, "smoke", verify=lambda *_: 1)
    subprocess.run([*sys.argv[1:], "../../../../native/x4/smoke.lua"],
                   cwd=root, check=True, timeout=30)
    with bridge.cv:
        assert bridge.cv.wait_for(lambda: bridge.last_hb is not None, 2)
        assert bridge.ticks and bridge.connects == 1 and not bridge.loaded
        print("Lua 5.1 / Windows x64 heartbeat OK")
