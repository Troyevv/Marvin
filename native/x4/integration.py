"""Use the same arguments as smoke.py. Only the game API and OS peer identity are synthetic."""
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from marvin.gaming.protocol.collect import ActionRequest
from marvin.gaming.x4_live.bridge import GameBridge
from marvin.gaming.x4_live.producer import Producer


def exercise(bridge, journal):
    for _ in range(500):
        if bridge.loaded:
            break
        time.sleep(.04)
    ship = "18446744073709551614"
    producer = Producer(bridge, journal, dict(ships=[ship], stations=["2"]), ["x4_queue_dock"])
    producer.sample()
    assert producer.feeds["economy"].rows["q_77"]["unit_price"] is None
    assert producer.actions("control") == ["x4_queue_dock"]
    req = ActionRequest(version=1, producer="marvin_x4", game="x4", stream="control",
        nonce="a"*32, operation_id="b"*32, digest="c"*64, expires=int(time.time())+15,
        epoch=producer.epoch, session=bridge.session, branch=bridge.session, campaign=producer.campaign,
        revision=1, effect=dict(effect="x4_queue_dock", subject=ship, arguments=dict(station_id="2")))
    receipt = producer.request("action", req)
    assert receipt.status == "applied" and receipt.evidence == "101"
    assert receipt == producer.request("action", req)
    assert producer.feeds["control"].rows["o_101"]["marvin"]


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[2] / "src/marvin/gaming/x4_live"
    bridge = GameBridge(root, "fixture", verify=lambda *_: 1)
    peer = subprocess.Popen([*sys.argv[1:], "../../../../native/x4/peer.lua", "native"], cwd=root)
    try:
        with tempfile.TemporaryDirectory() as folder:
            exercise(bridge, Path(folder)/"receipts.json")
        assert peer.wait(timeout=10) == 0
        print("Lua 5.1 / Windows x64 / TCP / four feeds / dock / replay OK")
    finally:
        if peer.poll() is None:
            peer.kill()
            peer.wait()
        bridge.close()
