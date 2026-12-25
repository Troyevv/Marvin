"""Run against the lab emulator only, using the visible entry form."""
import re
from subprocess import check_output
import time
from xml.etree import ElementTree

from peer import Handler, HTTPServer, Pair
from threading import Thread


def adb(*args):
    return check_output(["adb", "-s", "emulator-5582", *args], timeout=30).decode()


def find(attribute, value):
    for _ in range(12):
        adb("shell", "uiautomator", "dump", "/data/local/tmp/lab.xml")
        root = ElementTree.fromstring(adb("exec-out", "cat", "/data/local/tmp/lab.xml"))
        for node in root.iter("node"):
            if node.get("package") == "dev.marvin.lab" and value.lower() in node.get(attribute, "").lower():
                return node
        time.sleep(1)
    raise RuntimeError(f"Element unavailable: {value}")


def tap(node):
    x, y, x2, y2 = map(int, re.findall(r"\d+", node.get("bounds")))
    adb("shell", "input", "tap", str((x+x2)//2), str((y+y2)//2))


if __name__ == "__main__":
    with HTTPServer(("127.0.0.1", 18768), Handler) as server:
        server.pair = Pair()
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        adb("reverse", "tcp:18768", "tcp:18768")
        try:
            adb("shell", "am", "start", "-W", "-n", "dev.marvin.lab/.LabActivity")
            tap(find("class", "EditText"))
            adb("shell", "input", "text", server.pair.code)
            tap(find("text", "Подключиться"))
            find("text", "Ключ устройства подтверждён")
            assert server.pair.done
            print("Android Keystore and visible delivery verified")
        finally:
            server.shutdown()
            thread.join()
            adb("reverse", "--remove", "tcp:18768")
