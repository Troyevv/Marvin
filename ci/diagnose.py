import os,sys,unittest,ctypes,time
from pathlib import Path
sys.path.insert(0,str(Path.cwd()/"tests"))
if len(sys.argv)>1:
    assert not ctypes.windll.shell32.IsUserAnAdmin()
    os.environ["MARVIN_REQUIRE_STANDARD_DIAGNOSTICS"]="1"
    tests=[
        ("test_system_commands.NativeCommandFailures.test_unconfirmed_process_exit_never_reports_cancellation",3),
        ("test_system_commands.NativeCommandFailures.test_resume_boundary_and_tree_cleanup",2),
        ("test_system_commands.CommandTests.test_native_shells_and_stop",16),
    ]
else:
    os.environ["QA_SLOW_WINDOW"]="1"
    case="DotRuntimeTest.test_disabled_dot_still_displays_one_local_memory_alert"
    for module in ["qa_before","test_dot_runtime"]:
        start=time.monotonic()
        result=unittest.TextTestRunner(verbosity=0,stream=sys.stdout).run(unittest.defaultTestLoader.loadTestsFromName(module+"."+case))
        print("QA_CONTROL",module,"delayed Qt initialization",result.wasSuccessful(),round(time.monotonic()-start,3),flush=True)
        assert not result.skipped and not result.errors
        if module=="qa_before":
            assert len(result.failures)==1 and "Timed out waiting" in result.failures[0][1]
        else:
            assert result.wasSuccessful()
    del os.environ["QA_SLOW_WINDOW"]
    tests=[("test_dot_runtime.DotRuntimeTest.test_disabled_dot_still_displays_one_local_memory_alert",24)]
failed=0
for case,count in tests:
    errors=0
    for i in range(count):
        print("PROBE",case,i,flush=True)
        r=unittest.TextTestRunner(verbosity=0,stream=sys.stdout).run(unittest.defaultTestLoader.loadTestsFromName(case))
        errors+=int(not r.wasSuccessful() or bool(r.skipped))
        if errors>=2:break
    print("QA_RESULT",case,i+1,errors,flush=True)
    failed+=errors
sys.exit(int(bool(failed)))
