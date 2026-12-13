"""Grant only cursor positioning to a disposable UI test account on this CI desktop."""

import os
import sys

import win32security as security
import ctypes

if os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted" or os.getenv("GITHUB_ACTIONS") != "true":
    raise RuntimeError("Requires hosted Actions")
station = ctypes.windll.user32.GetProcessWindowStation
station.restype = ctypes.c_void_p
handle = station()
info = security.DACL_SECURITY_INFORMATION
acl = security.GetSecurityInfo(handle, security.SE_WINDOW_OBJECT, info).GetSecurityDescriptorDacl()
sid = security.ConvertStringSidToSid(sys.argv[1])
acl.AddAccessAllowedAce(security.ACL_REVISION, 0x0010, sid)  # WINSTA_WRITEATTRIBUTES for SetCursorPos
security.SetSecurityInfo(handle, security.SE_WINDOW_OBJECT, info, None, None, acl, None)
