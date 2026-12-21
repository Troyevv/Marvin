"""Exercise the CI entry point with an isolated Windows-account/process seam."""
from contextlib import redirect_stderr, redirect_stdout
import ctypes
import io
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch


SUITE_PATH = Path(__file__).with_name("suite.py")


def named_case(name, succeeds=True, trace=None):
    def body():
        if trace is not None:
            trace.append("main")
        if not succeeds:
            raise AssertionError("deliberate main-shard fixture failure")
    case = unittest.FunctionTestCase(body)
    case.id = lambda: name
    return case


def execute(mode, *, image_exists=True, load_error=None, ordinary_exit=0, main_success=True, event="pull_request",
            ordinary_id="test_system_files.FileTests.test_scan", extra=()):
    output, errors = io.StringIO(), io.StringIO()
    with tempfile.TemporaryDirectory() as directory:
        image = Path(directory, "Marvin исходники", "MarvinDirectoryScan.dll")
        image.parent.mkdir()
        if image_exists:
            image.write_bytes(b"isolated loader fixture; never loaded as native code")
        reader = ModuleType("marvin.system.native_directory_scan")
        reader.__file__ = str(image.with_name("native_directory_scan.py"))
        reader.require_ordinary_token = Mock()
        library = SimpleNamespace(marvin_scan_abi=lambda: 1, marvin_snapshot_abi=lambda: 2)
        snapshot = ModuleType("marvin.system.native_file_snapshot")
        snapshot._snapshot_library = Mock(return_value=library, side_effect=load_error)
        system = ModuleType("marvin.system")
        system.native_directory_scan, system.native_file_snapshot = reader, snapshot
        package = ModuleType("marvin")
        package.system = system
        # Keep pathlib/stdlib on the host OS; only the entry point sees Windows.
        windows = ModuleType("os")
        windows.__dict__.update(vars(os))
        windows.name = "nt"
        native = SimpleNamespace(shell32=SimpleNamespace(IsUserAnAdmin=lambda: mode == "runtime"))
        ordinary = named_case(ordinary_id)
        trace = []
        selected = [ordinary, *map(named_case, extra)]
        if mode == "runtime":
            selected.append(named_case("test_runtime.RuntimeTests.test_runtime", main_success, trace))
        suite = unittest.TestSuite(selected)
        selection = Path(directory, "cases.txt")
        selection.write_text(ordinary.id(), encoding="utf8")
        loader = Mock()
        loader.discover.return_value = suite
        loader.loadTestsFromNames.return_value = suite
        result = SimpleNamespace(code=None, error=None, reader=reader, snapshot=snapshot, image=str(image))
        result.trace = trace
        result.batches = []

        def run_analysis(args):
            result.selected = Path(args[args.index("-Selection") + 1]).read_text(encoding="utf8").splitlines()
            result.batches.append(result.selected)
            trace.append("ordinary")
            code = ordinary_exit if isinstance(ordinary_exit, int) else next(ordinary_exit)
            return SimpleNamespace(returncode=code)

        with (patch.dict(sys.modules, {"os": windows, "marvin": package, "marvin.system": system,
                                      reader.__name__: reader, snapshot.__name__: snapshot}),
              patch.dict(os.environ, {"PR_PLAN": json.dumps({"full": True, "visuals": [], "domains": []}),
                                      "LEGACY_REVISION": "false", "GITHUB_EVENT_NAME": event}),
              patch.object(ctypes, "windll", native, create=True),
              patch.object(unittest, "defaultTestLoader", loader),
              patch.object(subprocess, "Popen", side_effect=AssertionError("unexpected async launch")),
              patch.object(subprocess, "run", side_effect=run_analysis) as child,
              patch.object(sys, "argv", [str(SUITE_PATH), mode, str(selection)]),
              patch.object(sys, "path", list(sys.path)), redirect_stdout(output), redirect_stderr(errors)):
            try:
                runpy.run_path(str(SUITE_PATH), run_name="__main__")
            except SystemExit as exc:
                result.code = exc.code
            except Exception as exc:
                result.error = exc
            result.required = os.environ.get("MARVIN_REQUIRE_STANDARD_DIAGNOSTICS")
            result.child_called = child.called
        result.output, result.errors = output.getvalue(), errors.getvalue()
        return result


class SuiteBoundaryTests(unittest.TestCase):
    def test_selected_cases_stop_before_tests_when_native_image_was_not_built(self):
        result = execute("selected-analysis", image_exists=False)
        self.assertIsInstance(result.error, FileNotFoundError)
        self.assertIsNone(result.code)
        result.reader.require_ordinary_token.assert_called_once_with()
        result.snapshot._snapshot_library.assert_not_called()
        self.assertNotIn("Ran 1 test", result.errors)

    def test_selected_cases_stop_on_unloadable_or_incompatible_native_runtime(self):
        result = execute("selected-analysis", load_error=RuntimeError("native_snapshot_abi"))
        self.assertRegex(str(result.error), "native_snapshot_abi")
        self.assertIsNone(result.code)
        result.snapshot._snapshot_library.assert_called_once_with()
        self.assertNotIn("Ran 1 test", result.errors)

    def test_ordinary_preflight_loads_the_selected_image_and_reports_both_abis(self):
        result = execute("selected-analysis")
        self.assertIsNone(result.error)
        self.assertEqual(result.code, 0)
        result.reader.require_ordinary_token.assert_called_once_with()
        result.snapshot._snapshot_library.assert_called_once_with()
        self.assertEqual(result.required, "1")
        line = next(line for line in result.output.splitlines() if line.startswith("NATIVE_ANALYSIS_RUNTIME "))
        self.assertEqual(json.loads(line.split(" ", 1)[1]), {
            "path": result.image, "reader_abi": 1, "snapshot_abi": 2, "permission_context": "ordinary user",
        })

    def test_pr_completes_the_selected_ordinary_cases_before_the_main_suite(self):
        result = execute("runtime")
        self.assertIsNone(result.error)
        self.assertEqual(result.trace, ["ordinary", "main"])
        self.assertEqual(result.selected, ["test_system_files.FileTests.test_scan"])
        self.assertEqual(result.code, 0)

    def test_full_windows_batches_keep_modules_and_propagate_either_failure(self):
        names = ["test_gaming.Wire.one", "test_gaming.Wire.two", "test_gaming.Wire.three",
                 "test_system_files.Files.one", "test_system_lifecycle.Lifecycle.one"]
        for codes in ((7, 0), (0, 9), (0, 0)):
            with self.subTest(codes=codes):
                result = execute("runtime", ordinary_id=names[0], extra=names[1:], ordinary_exit=iter(codes))
                self.assertIsNone(result.error)
                self.assertEqual(result.batches, [names[:3], names[3:]])
                self.assertEqual(result.trace, ["ordinary", "ordinary", "main"])
                self.assertEqual(bool(result.code), any(codes))
                self.assertIn('"ordinary_tests": 5', result.output)

    def test_storage_bootstrap_faults_run_under_the_ordinary_account(self):
        for method in ("test_core_wal_refusal_is_fatal", "test_global_sqlite_incompatibility_is_fatal",
                       "test_optional_wal_refusal_preserves_runtime_and_existing_data"):
            name = f"test_backend_storage_isolation.StorageIsolationTests.{method}"
            with self.subTest(test=name):
                result = execute("runtime", ordinary_id=name)
                self.assertIsNone(result.error)
                self.assertTrue(result.child_called)
                self.assertEqual(result.selected, [name])
                self.assertEqual(result.trace, ["ordinary", "main"])
                self.assertEqual(result.code, 0)

    def test_release_runs_the_main_suite_even_if_the_ordinary_account_fails(self):
        result = execute("runtime", event="push", ordinary_exit=9)
        self.assertIsNone(result.error)
        self.assertEqual(result.trace, ["ordinary", "main"])
        self.assertNotEqual(result.code, 0)

    def test_ordinary_and_main_failures_both_reach_the_final_exit_and_summary(self):
        for ordinary_exit, main_success in ((7, True), (0, False), (7, False), (0, True)):
            with self.subTest(ordinary_exit=ordinary_exit, main_success=main_success):
                result = execute("runtime", ordinary_exit=ordinary_exit, main_success=main_success)
                self.assertIsNone(result.error)
                self.assertEqual(bool(result.code), bool(ordinary_exit) or not main_success)
                self.assertTrue(result.child_called)
                line = next(line for line in result.output.splitlines() if line.startswith("CI_SUITE_RESULT "))
                self.assertEqual(json.loads(line.split(" ", 1)[1]), {
                    "mode": "runtime", "ordinary_tests": 1, "ordinary_exit_code": ordinary_exit,
                    "main_tests": 1, "main_success": main_success, "mandatory_skips": 0,
                })
