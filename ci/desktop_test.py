import win32gui as g,win32process as w,psutil as p, time
for i in range(120):
    h=g.FindWindow("Shell_TrayWnd",None)
    if h:
        e=p.Process(w.GetWindowThreadProcessId(h)[1])
        print("QA new shell",e.pid,e.username()==p.Process().username())
        assert e.username()==p.Process().username()
        if g.IsWindowVisible(h) and g.GetWindowRect(h)[2]>200:
            print("QA taskbar",g.GetWindowRect(h))
            break
    time.sleep(.25)
else:
    raise RuntimeError("no shell")
