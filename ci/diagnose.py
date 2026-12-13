import os,sys,time,unittest,ctypes
from pathlib import Path
sys.path.insert(0,str(Path.cwd()/"tests"))
if len(sys.argv)>1:
    import win32job,win32api,win32process,win32event,psutil
    assert not ctypes.windll.shell32.IsUserAnAdmin()
    os.environ["MARVIN_REQUIRE_STANDARD_DIAGNOSTICS"]="1"
    case="test_system_commands.CommandTests.test_native_shells_and_stop"
    terminate=win32job.TerminateJobObject
    query=win32job.QueryInformationJobObject
    def sample(stage):
        data=win32job.qa
        handle=data["handle"]
        elapsed=round((time.perf_counter()-data["start"])*1000,3)
        data[stage]=(elapsed,win32event.WaitForSingleObject(handle,0),
                     win32process.GetExitCodeProcess(handle),data["child"].is_running())
    win32job.sample=sample
    def stop(job,code):
        if getattr(win32job,"qa",None):
            sample("before")
        ret=terminate(job,code)
        if getattr(win32job,"qa",None):
            win32job.qa["term"]=str(ret)
            sample("after")
        return ret
    def metrics(job,kind):
        r=query(job,kind)
        if getattr(win32job,"qa",None) and kind==win32job.JobObjectBasicAccountingInformation:
            key="active_"+str(r["ActiveProcesses"])
            if key not in win32job.qa:sample(key)
        return r
    win32job.TerminateJobObject=stop
    win32job.QueryInformationJobObject=metrics
    count=36
else:
    case="test_dot_runtime.DotRuntimeTest.test_disabled_dot_still_displays_one_local_memory_alert"
    count=24
failed=0
for i in range(count):
    print("PROBE",case,i,flush=True)
    r=unittest.TextTestRunner(verbosity=0).run(unittest.defaultTestLoader.loadTestsFromName(case))
    failed+=int(not r.wasSuccessful() or bool(r.skipped))
    if len(sys.argv)>1 and getattr(win32job,"qa",None):
        data=win32job.qa
        sample("cleanup")
        del data["child"]
        data.pop("handle").Close()
        print("QA_CMD",data,flush=True)
        win32job.qa=None
print("QA_RESULT",case,count,failed,flush=True)
sys.exit(int(bool(failed)))
