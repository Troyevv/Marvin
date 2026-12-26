"""Run against the lab emulator only, using the visible entry form."""
import re
from subprocess import check_output
import time
from xml.etree import ElementTree

from peer import Handler, HTTPServer, Pair
from threading import Thread


def adb(*args):
    return check_output(["adb", "-s", "emulator-5582", *args], timeout=30).decode()


def find(attribute, value, *, button=False, package="dev.marvin.lab", exact=False):
    root = ElementTree.Element("hierarchy")
    for _ in range(12):
        # A null root during a transition leaves the previous file intact. Never tap stale bounds.
        path = "/data/local/tmp/lab.xml"
        if path not in adb("shell", "uiautomator", "dump", path):
            time.sleep(.5)
            continue
        root = ElementTree.fromstring(adb("exec-out", "cat", path))
        for node in root.iter("node"):
            if button and node.get("class") != "android.widget.Button":
                continue
            actual = node.get(attribute, "").lower()
            if node.get("package") == package and (value.lower() == actual if exact else value.lower() in actual):
                return node
        time.sleep(1)
    controls = [node.get("text") for node in root.iter("node")
                if node.get("package") == package and node.get("class") == "android.widget.Button"]
    raise RuntimeError(f"Element unavailable: {value}, visible buttons: {controls}")


def tap(node):
    x, y, x2, y2 = map(int, re.findall(r"\d+", node.get("bounds")))
    adb("shell", "input", "tap", str((x+x2)//2), str((y+y2)//2))


def wait_for_status(peer, count):
    for _ in range(35):
        if peer.resumed > count:
            return
        time.sleep(1)
    raise RuntimeError("Missing authenticated background status")


if __name__ == "__main__":
    with HTTPServer(("127.0.0.1", 18768), Handler) as server:
        server.pair = Pair()
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        adb("reverse", "tcp:18768", "tcp:18768")
        try:
            adb("shell", "pm", "grant", "dev.marvin.lab", "android.permission.POST_NOTIFICATIONS")
            adb("shell", "am", "start", "-W", "-n", "dev.marvin.lab/.LabActivity")
            tap(find("class", "EditText"))
            adb("shell", "input", "text", server.pair.code)
            tap(find("text", "Подключиться"))
            tap(find("text", "Позже", button=True))
            find("text", "Ключ устройства подтверждён")
            assert server.pair.done
            print("Android Keystore and visible delivery verified")
            adb("shell", "am", "force-stop", "dev.marvin.lab")
            adb("shell", "am", "start", "-W", "-n", "dev.marvin.lab/.LabActivity")
            tap(find("text", "Работа в фоне"))
            tap(find("text", "Позже", button=True))
            tap(find("text", "Связь со стендом"))
            wait_for_status(server.pair, 0)
            adb("shell", "input", "keyevent", "KEYCODE_HOME")
            wait_for_status(server.pair, server.pair.resumed)
            adb("reverse", "--remove", "tcp:18768")
            time.sleep(6)
            before = server.pair.resumed
            time.sleep(5)
            assert server.pair.resumed == before
            adb("reverse", "tcp:18768", "tcp:18768")
            wait_for_status(server.pair, before)
            print("Connection restored without entering another code")
            adb("shell", "dumpsys", "battery", "unplug")
            adb("shell", "input", "keyevent", "KEYCODE_SLEEP")
            try:
                state = adb("shell", "dumpsys", "deviceidle", "force-idle")
                assert "deep" in state.lower(), state
                time.sleep(6)
            finally:
                adb("shell", "dumpsys", "deviceidle", "unforce")
                adb("shell", "dumpsys", "battery", "reset")
                adb("shell", "input", "keyevent", "KEYCODE_WAKEUP")
            wait_for_status(server.pair, server.pair.resumed)
            print("Fresh status after leaving Doze")
        finally:
            adb("shell", "am", "force-stop", "dev.marvin.lab")
            server.shutdown()
            thread.join()
            adb("reverse", "--remove", "tcp:18768")
