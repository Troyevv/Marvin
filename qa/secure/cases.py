"""Boundary checks in a disposable mutable lab volume under the unprivileged test SID."""
import json
import os
import subprocess
import threading
import win32api
import win32security as sec
from broker import Probe, RIGHTS


def deny(path, mask, *, inherit=False):
    h=sec.OpenProcessToken(win32api.GetCurrentProcess(),8)
    sid=sec.GetTokenInformation(h,sec.TokenUser)[0]
    h.Close()
    acl=sec.ACL()
    acl.AddAccessDeniedAceEx(sec.ACL_REVISION,0,mask,sid)
    acl.AddAccessAllowedAceEx(sec.ACL_REVISION,3 if inherit else 0,0x1F01FF,sid)
    sec.SetNamedSecurityInfo(str(path),sec.SE_FILE_OBJECT,
        sec.DACL_SECURITY_INFORMATION|sec.PROTECTED_DACL_SECURITY_INFORMATION,
        None,None,acl,None)


def link(path, dest):
    subprocess.run(['cmd.exe','/d','/c','mklink','/J',str(path),str(dest)],
                   check=True, stdout=subprocess.DEVNULL)


def allow(b):
    b.local_consent('lab', b.local_prompt('lab'), True)


def positive(b,kind='F'):
    sent=[]
    b.publish('lab',b.sid,kind,sent.append)
    assert len(sent)==1
    out=json.loads(sent[0])
    assert out['historical'] and out['partial']
    return out['logical'],dict(out['rows'])


def blocked(b,*,recipient='lab',sid=None,hook=None):
    sent=[]
    try:
        b.publish(recipient,sid or b.sid,'F',sent.append,hook=hook)
    except ValueError:
        assert not sent
        return
    raise AssertionError("unexpected publication")


def concurrent(fn):
    def invoke():
        done=[]
        def work():
            fn()
            done.append(True)
        t=threading.Thread(target=work)
        t.start()
        t.join(3)
        assert done
    return invoke


def run(root):
    root.mkdir()
    for d in ['policy','marker','acl','nested','swap','later','denyparent']:
        (root/d).mkdir()
        (root/d/'item').write_bytes(b'a'*4096)
    for name in ('core.sqlite','settings.json'):
        (root/'marker'/name).write_bytes(b'x')
    link(root/'junction', root/'policy')
    deny(root/'acl',1)
    os.link(root/'nested'/'item',root/'alias')
    (root/'same').write_bytes(b'b'*4096)
    with Probe(root) as b:
        b.start()
        s=b.stats
        assert [s[k] for k in ('denied','reparse','policy','changed','errors')]==[1,1,2,0,0],s
        assert s['files']==6 and s['dirs']==4 and s['aliases']==1 and s['unique']==5*4096,s
        original=6*4096
        assert s['logical']==original and s['allocated']==original
        assert len(b.candidates('F'))==6
        blocked(b)
        allow(b)
        blocked(b,recipient='other')
        blocked(b,sid='0'*32)
        hist,names=positive(b)
        assert hist==original and set(names)=={'nested\\item','alias','same','swap\\item','later\\item','denyparent\\item'},names
        print('PASS coverage, private roots, marker, ACL, junction, link dedup, default deny and binding')
        deny(root/'alias',0x80)
        deny(root/'denyparent',1)
        (root/'same').rename(root/'gone')
        (root/'same').write_bytes(b'b'*4096)
        (root/'swap').rename(root/'old')
        (root/'swap').mkdir()
        (root/'old'/'item').rename(root/'swap'/'item')
        for name in ('core.sqlite','settings.json'):
            (root/'later'/name).write_bytes(b'x')
        assert positive(b)==(original,{}),positive(b)
        assert set(positive(b,'D')[1])=={'nested'}
        assert len(b.candidates('F'))==6
        print('PASS live leaf and parent ACL, both aliases, same-size replacement, changed parent with same leaf, late marker, historical totals')
        blocked(b,hook=concurrent(b.revoke))
        allow(b)
        blocked(b,hook=concurrent(lambda:(b.revoke(),allow(b))))
        old=b.sid
        blocked(b,hook=concurrent(lambda:b.scope.revoke(b.token)))
    assert b.p.returncode==0
    blocked(b)
    print('PASS revoke during response, regrant, scope removal, explicit release')
    for right in RIGHTS:
        with Probe(root) as b:
            b.start()
            assert old!=b.sid
            blocked(b)
            allow(b)
            blocked(b,sid=old)
            blocked(b,hook=concurrent(lambda:b.access.set_grant(right,False)))
            b.access.set_grant(right,True)
            blocked(b)
    print('PASS Marvin grant revocation and stale epoch after restoration')
    def swap(_):
        (root/'swap').rename(root/'prior')
        link(root/'swap',root/'policy')
        (root/'nested').rename(root/'prior2')
        (root/'nested').mkdir()
        (root/'nested'/'injected').write_bytes(b'x')
    with Probe(root) as b:
        b.start(swap)
        assert b.stats['changed']==2,b.stats
        assert not any(n.startswith(('swap\\','nested\\')) for n,*_ in b.candidates('F'))
    print('PASS two deterministic substitutions before open, including redirection')
    with Probe(root) as b:
        b.start()
        b.p.stdin.close()
        assert b.p.wait(3)==0
    for cmd,rc in [('0'*32+' C',8),(None,9)]:
        with Probe(root) as b:
            b.start()
            b.send(cmd or b.sid+' !')
            assert b.p.wait(3)==rc
    class Stopped(Exception):
        pass
    def cancel(b):
        assert b.p.poll() is None and not b.live
        win32api.CloseHandle(b.job)
        b.job=None
        # KILL_ON_JOB_CLOSE can report zero. Require exit with no READY frame.
        b.p.wait(3)
        assert b.p.poll() is not None and b.p.stdout.read(1)==b"" and not b.live
        raise Stopped
    try:
        with Probe(root) as b:
            b.start(cancel)
    except Stopped:
        assert not b.live
    else:
        raise AssertionError
    print('PASS EOF, mismatched session, unknown opcode, kill-on-close during scan')
    with Probe(root) as b:
        b.start()
        allow(b)
        deny(root.parent,2,inherit=True)
        with b.scope.metadata_listing(".",b.token):
            pass
        blocked(b)
    with Probe(root) as b:
        b.start()
        allow(b)
        deny(root,2,inherit=True)
        with b.scope.metadata_listing(".",b.token):
            pass
        blocked(b)
    with Probe(root) as b:
        b.start()
        allow(b)
        root.rename(root.with_name('previous'))
        root.mkdir()
        blocked(b)
    print('PASS ancestor and root descriptor mutation and root replacement')
