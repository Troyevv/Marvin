"""Local hardware counters owned by the System sampling thread."""

import os
import platform
import time
from collections import deque
from datetime import timedelta

import psutil
import pynvml as nv


class Telemetry:
    def __init__(self):
        self.points = deque(maxlen=1801)
        self.inventory = {}
        self.previous_io = {}
        self.temperature_at = 0
        self.cpu_temperature = self.cpu_temperature_at = None
        self.last_inventory = 0
        self.gpu = None
        self.gpu_name = None
        self.initialized = False
        self.cpu_name = platform.processor() or platform.machine()
        try:
            if os.name == "nt":
                import winreg

                with winreg.OpenKey(
                    winreg.HKEY_LOCAL_MACHINE,
                    r"HARDWARE\DESCRIPTION\System\CentralProcessor\0",
                ) as key:
                    self.cpu_name = winreg.QueryValueEx(key, "ProcessorNameString")[
                        0
                    ].strip()
            else:
                from pathlib import Path

                for line in Path("/proc/cpuinfo").read_text().splitlines():
                    if line.startswith("model name"):
                        self.cpu_name = line.partition(":")[2].strip()
                        break
        except OSError:
            pass

    def open_gpu(self):
        if self.initialized:
            return
        self.initialized = True
        try:
            nv.nvmlInit()
            self.gpu = nv.nvmlDeviceGetHandleByIndex(0)
        except nv.NVMLError:
            pass

    def close(self):
        if self.initialized:
            try:
                nv.nvmlShutdown()
            except nv.NVMLError:
                pass
        self.initialized = False
        self.gpu = None
        self.gpu_name = None
        self.points.clear()
        self.previous_io.clear()
        self.last_inventory = self.temperature_at = 0
        self.inventory.clear()
        self.cpu_temperature = self.cpu_temperature_at = None

    def process_gpu(self, elapsed):
        """Driver samples are timestamped. No attribution across PID reuse or a gap."""
        if self.gpu is None or elapsed <= 0 or elapsed > 30:
            return {}
        end = time.time()
        since = int((end-elapsed)*1_000_000)
        try:
            samples = nv.nvmlDeviceGetProcessUtilization(self.gpu,since)
        except (nv.NVMLError,AttributeError):
            return {}
        result = {}
        for point in samples:
            stamp = point.timeStamp/1_000_000
            if end-elapsed <= stamp <= end and 0 <= point.smUtil <= 100:
                if point.pid not in result or stamp > result[point.pid][0]:
                    result[point.pid] = stamp,point.smUtil
        return result

    def disks(self):
        rows = []
        for volume in psutil.disk_partitions():
            if "cdrom" in volume.opts or volume.fstype.lower() in {
                "nfs",
                "nfs4",
                "cifs",
                "smbfs",
            }:
                continue
            if os.name == "nt":
                from ctypes import windll

                if windll.kernel32.GetDriveTypeW(volume.mountpoint) != 3:
                    continue
            try:
                usage = psutil.disk_usage(volume.mountpoint)
            except (PermissionError, OSError):
                continue
            label = ""
            system = False
            if os.name == "nt":
                import win32api
                import pywintypes

                system = (
                    os.path.splitdrive(volume.mountpoint)[0].casefold()
                    == os.environ.get("SystemDrive", "").casefold()
                )
                try:
                    label = win32api.GetVolumeInformation(volume.mountpoint)[0]
                except pywintypes.error:
                    pass
            rows.append(
                {
                    "path": volume.mountpoint,
                    "label": label,
                    "system": system,
                    "type": volume.fstype,
                    "used": usage.used,
                    "total": usage.total,
                    "free": usage.free,
                    "percent": usage.percent,
                }
            )
        return rows

    def reset_network(self):
        for key in list(self.previous_io):
            if isinstance(key, tuple):
                del self.previous_io[key]

    def rate(self, key, read, stamp):
        try:
            counter = read()
        except (OSError, RuntimeError, AttributeError):
            return None
        previous = self.previous_io.get(key)
        self.previous_io[key] = stamp, counter
        if not previous or stamp <= previous[0] or stamp-previous[0] > 15 or counter < previous[1]:
            return None
        return (counter-previous[1])/(stamp-previous[0])

    def sample(self, period, graphics=True, thermal=True, network=False, disks=True):
        timestamp = time.monotonic()
        if graphics or thermal:
            self.open_gpu()
        ram = psutil.virtual_memory()
        gap = not self.points or timestamp - self.points[-1]["time"] > 8
        # Prime a real interval on the sensor worker, including after a hidden-window gap.
        cpu = psutil.cpu_percent(interval=0.1 if gap else None)
        timestamp = time.monotonic()
        measured = time.time()
        due = timestamp - self.last_inventory >= 30 or not self.inventory
        if due:
            self.inventory["processes"] = len(psutil.pids())
            self.last_inventory = timestamp
        if not disks:
            for key in ("disks", "disksMeasuredAt"):
                self.inventory.pop(key, None)
            for key in ("diskRead", "diskWrite"):
                self.previous_io.pop(key, None)
        elif due or "disks" not in self.inventory:
            self.inventory.update(disks=self.disks(), disksMeasuredAt=time.time())
        data = dict(
            self.inventory,
            measuredAt=measured,
            cpu=cpu,
            cpuName=self.cpu_name,
            osName=platform.system() + " " + platform.release(),
            uptime=str(timedelta(seconds=int(time.time() - psutil.boot_time()))),
            ram=ram.percent,
            ramUsed=ram.total - ram.available,
            ramTotal=ram.total,
            gpu=None,
            gpuName="",
            vram=None,
            vramUsed=None,
            vramTotal=None,
            gpuTemp=None,
            cpuTemp=None,
        )
        disk = psutil.disk_io_counters() if disks else None
        if disk:
            data["diskRead"] = self.rate("diskRead", lambda: disk.read_bytes, timestamp)
            data["diskWrite"] = self.rate("diskWrite", lambda: disk.write_bytes, timestamp)
        if network:
            interfaces = psutil.net_io_counters(pernic=True)
            data["interfaces"] = {
                name: {"rx": self.rate(("rx", name), lambda: stats.bytes_recv, timestamp),
                       "tx": self.rate(("tx", name), lambda: stats.bytes_sent, timestamp)}
                for name, stats in interfaces.items()
            }
            for key in list(self.previous_io):
                if isinstance(key, tuple) and key[1] not in interfaces:
                    del self.previous_io[key]
            for field, direction in (("netRx", "rx"), ("netTx", "tx")):
                rates = [r[direction] for r in data["interfaces"].values()]
                data[field] = sum(rates) if rates and None not in rates else None
        if not thermal:
            self.cpu_temperature = self.cpu_temperature_at = None
            self.temperature_at = 0
        elif timestamp-self.temperature_at >= 4 and hasattr(psutil, "sensors_temperatures"):
            self.temperature_at = timestamp
            temps = psutil.sensors_temperatures()
            cores = temps.get("coretemp") or temps.get("k10temp") or []
            self.cpu_temperature = cores[0].current if cores else None
            self.cpu_temperature_at = time.time() if self.cpu_temperature is not None else None
        data["cpuTemp"] = self.cpu_temperature
        data["cpuTempMeasuredAt"] = self.cpu_temperature_at
        if self.gpu is not None:
            # The model belongs to the open handle. Never carry it into a new session.
            if graphics:
                if self.gpu_name is None:
                    try:
                        self.gpu_name = nv.nvmlDeviceGetName(self.gpu)
                    except nv.NVMLError:
                        pass
                data["gpuName"] = self.gpu_name or ""
            readers = {
                "gpu": lambda: nv.nvmlDeviceGetUtilizationRates(self.gpu).gpu,
                "gpuSlowdown": lambda: nv.nvmlDeviceGetTemperatureThreshold(self.gpu, nv.NVML_TEMPERATURE_THRESHOLD_SLOWDOWN),
                "gpuTemp": lambda: nv.nvmlDeviceGetTemperature(
                    self.gpu, nv.NVML_TEMPERATURE_GPU
                ),
            }
            for key, read in readers.items():
                if (key in {"gpuTemp","gpuSlowdown"} and not thermal) or (key not in {"gpuTemp","gpuSlowdown"} and not graphics):
                    continue
                try:
                    data[key] = read()
                except nv.NVMLError:
                    pass
            try:
                memory = nv.nvmlDeviceGetMemoryInfo(self.gpu) if graphics else None
                if memory:
                    data.update(
                        vramUsed=memory.used,
                        vramTotal=memory.total,
                        vram=100 * memory.used / memory.total if memory.total else None,
                    )
            except nv.NVMLError:
                pass
        self.points.append(
            {k: data[k] for k in ("cpu", "gpu", "ram", "vram")}
            | {"time": timestamp, "gap": gap}
        )
        # At most 180 samples cross the GUI thread regardless of the selected range.
        points = [p for p in self.points if timestamp - p["time"] <= period]
        stride = max(1, (len(points) + 179) // 180)
        data["series"] = [
            dict(p, x=1 - (timestamp - p["time"]) / period)
            for p in points[:-1:stride] + points[-1:]
        ]
        return data
