"""Re-run a Windows integration script with the same Python in a clean CI account."""

import json
import os
from pathlib import Path
import subprocess
import sys


def run(argv, output=None, *, split=False):
    if os.name != "nt":
        return subprocess.call([sys.executable, *argv])
    helper = Path(__file__).with_name("analysis-test-account.ps1")
    env = dict(os.environ, MARVIN_CI_PYTHON=sys.executable, MARVIN_CI_HELPER=str(helper),
               MARVIN_CI_OUTPUT=str(output or ""))
    env["MARVIN_CI_ARGS"] = json.dumps(argv)
    return subprocess.call(["pwsh", "-NoProfile", "-NonInteractive", "-Command", """
        $ErrorActionPreference = 'Stop'
        $params = @{Python=$env:MARVIN_CI_PYTHON; Arguments= @($env:MARVIN_CI_ARGS | ConvertFrom-Json)}
        if ($env:MARVIN_CI_OUTPUT) { $params.Writable = @($env:MARVIN_CI_OUTPUT) }
        & $env:MARVIN_CI_HELPER @params
    """.rstrip() + (" -Split" if split else "")], env=env)


if __name__ == "__main__":
    argv = sys.argv[1:]
    raise SystemExit(run(argv, argv[1] if len(argv) > 1 and Path(argv[1]).is_absolute() else None))
