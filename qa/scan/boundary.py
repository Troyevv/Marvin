"""Windows negative controls on a throwaway subdirectory, never an MCP endpoint."""
import os
import subprocess
import time
from pathlib import Path
import win32api
import win32security as sec
from marvin.system.file_scope import FileScope
from marvin.system.native_file_snapshot import NativeFileSnapshot, _snapshot_library
from marvin.system.snapshot_visibility import SnapshotVisibility

def deny(path, mask):
    h=sec.OpenProcessToken(win32api.GetCurrentProcess(),8)
    sid=sec.GetTokenInformation(h,sec.TokenUser)[0]
    h.Close()
    acl=sec.ACL()
    acl.AddAccessDeniedAceEx(sec.ACL_REVISION,0,mask,sid)
    acl.AddAccessAllowedAceEx(sec.ACL_REVISION,0,0x1F01FF,sid)
    sec.SetNamedSecurityInfo(str(path),sec.SE_FILE_OBJECT,
        sec.DACL_SECURITY_INFORMATION|sec.PROTECTED_DACL_SECURITY_INFORMATION,
        None,None,acl,None)

def check(base):
    root=base/'bounds'
    root.mkdir()
    prof=root/'protected'
    prof.mkdir()
    for name in ('settings.json','core.sqlite'):
        (prof/name).write_bytes(b'private')
    dead=root/'excluded'
    dead.mkdir()
    (dead/'unlisted').write_bytes(b'private')
    deny(dead,1)
    outside=base/'outside'
    outside.mkdir()
    (outside/'private').write_bytes(b'private')
    subprocess.run(['cmd','/d','/c','mklink','/J',str(root/'junction'),str(outside)],check=True)
    (root/'allowed').write_bytes(b'abc')
    alias=root/'alias'
    os.link(root/'allowed',alias)
    (root/'denied').write_bytes(b'x'*1234)
    deny(root/'denied',0x100080)
    priv=root/'policy'
    priv.mkdir()
    (priv/'private').write_bytes(b'private')
    scope=FileScope(priv)
    token=scope.select(root)
    lib=_snapshot_library()
    lib.lab_config.restype=None
    lib.lab_config(2,1)
    def invalidate(name):
        scan.hide(scan.resolve(name)[0])
        return True
    epoch=[1]
    guard=SnapshotVisibility(scope,token,invalidate=invalidate,authorize=lambda:epoch[0])
    try:
        with NativeFileSnapshot(scope,token,workers=4) as scan:
            end=time.monotonic()+20
            while (state:=scan.status())['state']=='running':
                assert time.monotonic()<end
                time.sleep(.005)
            fields='state files directories inaccessible_directories reparse_excluded policy_excluded hardlink_names logical_bytes'.split()
            print('boundary', {k:state[k] for k in fields})
            assert state['state']=='completed' and state['inaccessible_directories']==1
            assert state['policy_excluded']==2 and state['reparse_excluded']==1
            assert state['directories']==1 and state['hardlink_names']==1
            raw=scan.view('files')
            assert {x['path'] for x in raw['items']}=={'alias','allowed','denied'}
            assert raw['summary']['logical_bytes']==1240
            ticket=guard.begin()
            assert ticket
            checked=guard.revalidate_rows(raw)
            assert not guard.end(ticket)
            assert {x['path'] for x in checked['items']}=={'alias','allowed'}
            assert guard.reason=='security_changed' and checked['total'] is None
            assert scan.summary()['logical_bytes']==6 and scan.status()['files']==2
            assert scan.status()['hardlink_names']==1
            old=guard.begin()
            deny(alias,0x100080)
            assert not guard.revalidate_rows(scan.view('files'))['items']
            assert not guard.end(old) and scan.summary()['logical_bytes']==0
            assert scan.status()['allocated_unique_bytes']==0
            epoch[0]+=1
            assert guard.begin() is None
            print('boundary OK, no external publication')
    finally:
        guard.close()
