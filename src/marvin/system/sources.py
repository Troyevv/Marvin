"""Source keys are trusted dispatch values. Coverage is returned even on failure."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Source:
    key: str
    coverage: str


SOURCES = {
    "hardware": (
        Source("os", "Win32_OperatingSystem: local Windows installation"),
        Source("computer", "Win32_ComputerSystem: manufacturer and model"),
        Source("processor", "Win32_Processor: installed processor packages, nominal maximum MHz"),
        Source("board", "Win32_BaseBoard: products and revisions reported by firmware"),
        Source("bios", "Win32_BIOS: SMBIOS firmware version and release date"),
        Source("dimm", "Win32_PhysicalMemory: one row per reported module, capacity in bytes"),
        Source("monitor", "WmiMonitorID: active displays with EDID identification"),
        Source("pnp", "Present Win32_PnPEntity devices except Net, matched locally to Win32_PnPSignedDriver"),
    ),
    "resources": (
        Source(
            "resources",
            "psutil Windows: physical memory and six consecutive five-second CPU intervals",
        ),
    ),
    "gpu": (
        Source(
            "display",
            "Win32_VideoController: installed display controllers and drivers",
        ),
        Source(
            "dxgi",
            "IDXGIAdapter1::GetDesc1: dedicated video memory capacity on hardware adapters",
        ),
        Source(
            "gpu_engine",
            "WDDM GPU Engine counters: utilization per process/adapter/engine instance",
        ),
        Source(
            "gpu_memory",
            "WDDM GPU Adapter Memory counters: dedicated bytes in use per adapter LUID",
        ),
        Source(
            "nvml", "NVIDIA NVML: utilization and dedicated memory of supported GPUs"
        ),
    ),
    "temperatures": (
        Source("nvtemp", "NVIDIA NVML: GPU die sensors"),
        Source("lhm", "Marvin System Sensors: local read-only CPU and motherboard hardware observations via LibreHardwareMonitorLib"),
    ),
    "storage": (
        Source(
            "physical", "MSFT_PhysicalDisk: disks visible to Windows Storage Management"
        ),
        Source(
            "reliability",
            "Get-StorageReliabilityCounter: device-reported temperature, wear, lifetime and error counts",
        ),
        Source("volumes", "MSFT_Volume: local volumes visible to the current account"),
    ),
    "processes": (
        Source(
            "process",
            "Win32_Process: process metadata, excluding paths and command lines",
        ),
    ),
    "applications": tuple(
        Source(
            hive + view, f"Uninstall registry: {hive} {view}-bit view, named entries"
        )
        for hive in ("HKCU", "HKLM")
        for view in ("32", "64")
    )
    + (Source("appx", "Get-AppxPackage: current user packages"),),
    "services": (
        Source("service", "Win32_Service: installed services, state and startup mode"),
    ),
    "startup": (Source("startup", "Win32_StartupCommand: visible logon entries, names and locations only"),),
    "scheduler": (
        Source(
            "scheduled", "Get-ScheduledTask: accessible task folders, names and state"
        ),
    ),
    "adapters": (
        Source("adapter", "MSFT_NetAdapter: visible physical and virtual interfaces"),
    ),
    "connections": (
        Source("tcp", "Get-NetTCPConnection: local TCP endpoint table"),
        Source("udp", "Get-NetUDPEndpoint: local UDP bindings"),
    ),
    "reachability": (
        Source(
            "ping",
            "One ICMP echo each to IPv4 loopback and the first active IPv4 default gateway",
        ),
    ),
    "events": (
        Source("event", "Get-WinEvent: System channel headers only, newest first"),
    ),
}
