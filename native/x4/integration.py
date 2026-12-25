"""Use the same arguments as smoke.py. Only the game API and OS peer identity are synthetic."""
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from marvin.gaming.protocol.collect import ActionRequest, X4Probe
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
    probe = X4Probe(version=1, producer="marvin_x4", game="x4", stream="control", nonce="d"*32,
        epoch=producer.epoch, session=bridge.session, x4=dict(kind="detail", ship_id="77", station_id="2"))
    detail = producer.request("hello", probe).x4_details
    assert detail[0].ship_id == "77" and detail[0].ship_class == "ship_m" and detail[0].docking[0].possible
    assert "77" in producer.feeds["control"].rows and "77" not in producer.feeds["fleet"].rows
    req = ActionRequest(version=1, producer="marvin_x4", game="x4", stream="control",
        nonce="a"*32, operation_id="b"*32, digest="c"*64, expires=int(time.time())+15,
        epoch=producer.epoch, session=bridge.session, branch=bridge.session, campaign=producer.campaign,
        revision=1, effect=dict(effect="x4_queue_dock", subject=ship, arguments=dict(station_id="2")))
    receipt = producer.request("action", req)
    assert receipt.status == "applied" and receipt.evidence == "101"
    assert receipt == producer.request("action", req)
    producer.sample()
    rows = producer.feeds["control"].rows
    assert rows["o_101"]["marvin"] and rows["o_101"]["cancelable"]
    assert not rows["o_36918"]["marvin"] and not rows["o_99"]["marvin"]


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
