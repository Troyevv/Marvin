"""On-demand local counters. A single UI worker owns the sampler and its history."""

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
        self.last_inventory = 0
        self.gpu = None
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
        self.points.clear()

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

    def sample(self, period):
        timestamp = time.monotonic()
        self.open_gpu()
        ram = psutil.virtual_memory()
        gap = not self.points or timestamp - self.points[-1]["time"] > 8
        # Prime a real interval on the sensor worker, including after a hidden-window gap.
        cpu = psutil.cpu_percent(interval=0.1 if gap else None)
        timestamp = time.monotonic()
        if timestamp - self.last_inventory >= 30 or not self.inventory:
            self.inventory = {"disks": self.disks(), "disksMeasuredAt": time.time(), "processes": len(psutil.pids())}
            self.last_inventory = timestamp
        data = dict(
            self.inventory,
            measuredAt=time.time(),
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
        if hasattr(psutil, "sensors_temperatures"):
            temps = psutil.sensors_temperatures()
            cores = temps.get("coretemp") or temps.get("k10temp") or []
            if cores:
                data["cpuTemp"] = cores[0].current
        if self.gpu is not None:
            readers = {
                "gpuName": lambda: nv.nvmlDeviceGetName(self.gpu),
                "gpu": lambda: nv.nvmlDeviceGetUtilizationRates(self.gpu).gpu,
                "gpuTemp": lambda: nv.nvmlDeviceGetTemperature(
                    self.gpu, nv.NVML_TEMPERATURE_GPU
                ),
            }
            for key, read in readers.items():
                try:
                    data[key] = read()
                except nv.NVMLError:
                    pass
            try:
                memory = nv.nvmlDeviceGetMemoryInfo(self.gpu)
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
