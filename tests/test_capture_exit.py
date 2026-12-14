"""Reproduce the independent runtime outliving a failed capture child."""

import asyncio
import json
import multiprocessing
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from control_center_capture import observe_capture, runtime


class CaptureExit(unittest.IsolatedAsyncioTestCase):
    async def test_failed_panel_interrupts_serving_and_reports_exit(self):
        dest = Path(self.enterContext(tempfile.TemporaryDirectory()))
        context = multiprocessing.get_context("spawn")
        process = context.Process(target=sys.exit, args=(7,))

        async def serve(profile, headless, port):
            host = runtime.PanelHost(profile, None)
            await asyncio.to_thread(host.open)
            await asyncio.Event().wait()

        def start(host):
            from types import SimpleNamespace
            host.current = SimpleNamespace(process=process)
            process.start()

        with patch.object(runtime.PanelHost, "open", start), patch.object(runtime, "run", serve):
            with self.assertRaises(ExceptionGroup) as failure:
                await asyncio.wait_for(observe_capture(dest, 0, dest), 12)
            self.assertIn("Capture panel", str(failure.exception.exceptions[0]))
        process.join()
        self.assertEqual(json.loads((dest / "panel-exit.json").read_bytes()),
                         {"pid": process.pid, "exit": 7})
