"""Build the in-process System scanner for a Windows x64 distribution wheel."""

from pathlib import Path
import subprocess
import sysconfig
from tempfile import TemporaryDirectory

from hatchling.builders.hooks.plugin.interface import BuildHookInterface


class DirectoryScannerHook(BuildHookInterface):
    def initialize(self, version, build_data):
        if version != "standard" or sysconfig.get_platform() != "win-amd64":
            return
        self.build = TemporaryDirectory(prefix="marvin-directory-scan-")
        target = Path(self.build.name)
        source = Path(self.root) / "native" / "system-directory-scan"
        subprocess.run(["cmake", "-S", str(source), "-B", str(target), "-A", "x64"], check=True)
        subprocess.run(["cmake", "--build", str(target), "--config", "Release"], check=True)
        subprocess.run(["ctest", "--test-dir", str(target), "-C", "Release", "--output-on-failure",
                        "--no-tests=error"], check=True)
        image = target / "Release" / "MarvinDirectoryScan.dll"
        if not image.is_file():
            raise FileNotFoundError(image)
        build_data["force_include"][str(image)] = "marvin/system/MarvinDirectoryScan.dll"
        build_data["tag"] = "py3-none-win_amd64"
        build_data["pure_python"] = False

    def finalize(self, version, build_data, artifact_path):
        if hasattr(self, "build"):
            self.build.cleanup()
