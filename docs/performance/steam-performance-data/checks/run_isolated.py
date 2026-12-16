"""Offline-only runner; synthetic profiles, no external sockets or user stores."""
import os
from pathlib import Path
import runpy
import sys

root = Path(sys.argv[1]).resolve()
work = root.parent / 'artifacts' / 'sandbox'
for name in ('temp', 'roaming', 'local', 'home'):
    (work / name).mkdir(parents=True, exist_ok=True)
for var, name in [('TEMP','temp'), ('TMP','temp'), ('APPDATA','roaming'), ('LOCALAPPDATA','local'), ('USERPROFILE','home'), ('HOME','home')]:
    os.environ[var] = str(work / name)
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QT_QUICK_BACKEND', 'software')

def guard(event, args):
    if event == 'socket.connect':
        address = args[1]
        if isinstance(address, tuple) and address[0] not in ('127.0.0.1', '::1', 'localhost'):
            raise PermissionError('external network prohibited')
    if event == 'socket.getaddrinfo' and args[0] not in ('127.0.0.1', '::1', 'localhost', None):
        raise PermissionError('external DNS prohibited')
    if event == 'open':
        path = str(args[0]).replace('\\', '/').lower()
        if path.endswith(('/steam.dpapi', '/steam-lab.dpapi', '/core.sqlite', '/steam.sqlite')) and not path.startswith(str(root.parent).replace('\\', '/').lower() + '/'):
            raise PermissionError('non-synthetic profile prohibited')
    if event.startswith('winreg.'):
        raise PermissionError('live registry prohibited')
sys.addaudithook(guard)
sys.path[:0] = [str(root / 'src'), str(root / 'tests'), str(root / 'ci')]
if __name__ == '__main__':
    if sys.argv[2] == 'unittest':
        import unittest
        suite = unittest.defaultTestLoader.loadTestsFromNames(sys.argv[3:])
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        sys.exit(not result.wasSuccessful())
    else:
        target = Path(sys.argv[2]).resolve()
        sys.argv = [str(target)] + sys.argv[3:]
        runpy.run_path(str(target), run_name='__main__')
