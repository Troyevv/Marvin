"""Network-contained runner for the isolated stabilization checkout."""
import os
from pathlib import Path
import runpy
import socket
import sys

root = Path(sys.argv[1]).resolve()
work = root.parent / 'artifacts' / 'sandbox'
for name in ('temp', 'roaming', 'local', 'home'):
    (work / name).mkdir(parents=True, exist_ok=True)
for var, name in [('TEMP','temp'),('TMP','temp'),('APPDATA','roaming'),('LOCALAPPDATA','local'),('USERPROFILE','home'),('HOME','home')]:
    os.environ[var] = str(work / name)
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QT_QUICK_BACKEND', 'software')
# Never allow Steam, NBK, CDN or other external transport. Loopback is required by IPC tests.
def guard(event, args):
    if event == 'socket.connect':
        address = args[1]
        if isinstance(address, tuple) and address[0] not in ('127.0.0.1','::1','localhost'):
            raise PermissionError('test runner prohibits external network')
    if event == 'socket.getaddrinfo' and args[0] not in ('127.0.0.1','::1','localhost',None):
        raise PermissionError('test runner prohibits external DNS')
sys.addaudithook(guard)
sys.path[:0] = [str(root/'src'), str(root/'tests')]
if __name__ == '__main__':
    if sys.argv[2] == 'unittest':
        import unittest
        suite = unittest.defaultTestLoader.loadTestsFromNames(sys.argv[3:])
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        sys.exit(not result.wasSuccessful())
    else:
        target = root/sys.argv[2]
        sys.argv = [str(target)] + sys.argv[3:]
        runpy.run_path(str(target), run_name='__main__')
