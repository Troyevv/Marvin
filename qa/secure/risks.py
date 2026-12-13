"""Security and fault tests for the controlled NTFS lab only."""
import json
import os
from fixture_policy import Guarded
import packet_tests
from cases import allow


def initial(root):
    root.mkdir()
    for name in ('policy','open','phase'):
        (root/name).mkdir()
    secret = root/'policy'/'canary'
    secret.write_bytes(b'x'*10007)
    os.link(secret,root/'open'/'alternate')
    (root/'open'/'public').write_bytes(b'x'*71)
    (root/'phase'/'visible').write_bytes(b'x'*31)


def marker(directory):
    for name in ('core.sqlite','settings.json'):
        (directory/name).touch()


def refuse(b):
    for kind in ('summary','D','F','C'):
        out=[]
        try:
            b.publish('lab',b.sid,kind,out.append)
        except ValueError:
            assert not out
        else:
            raise AssertionError('stale envelope')


def run(root):
    initial(root)
    profile=root/'policy'
    phase=root/'phase'
    ordinary=root/'open'/'public'
    with Guarded(root) as b:
        b.start()
        allow(b)
        out=[]
        for kind in ('F','D','C','summary'):
            b.publish('lab',b.sid,kind,out.append)
        response=[json.loads(item) for item in out]
        assert all(r['historical'] and r['partial'] and r['logical']==102 and r['files']==2 for r in response)
        assert all(sum(n for _,n in r['rows'])==102 for r in response[:3])
        assert not any('alternate' in item or 'canary' in item for item in out)
        assert len(b.candidates('F'))==2
        marker(phase)
        refuse(b)
    print('PASS preexisting private alias excluded before aggregation and post-scan marker blocks envelopes')
    with Guarded(root) as b:
        os.link(phase/'visible',root/'open'/'second')
        b.start()
        allow(b)
        assert b.stats['logical']==71 and b.stats['files']==1
        (root/'open'/'second').unlink()
    for name in ('settings.json','core.sqlite'):
        (phase/name).unlink()
    for mode in (1,2):
        with Guarded(root) as b:
            try:
                b.start(lambda _:marker(phase),fixture=mode)
            except ValueError:
                assert b.stale and not b.live and b.permit is None
                if mode==1:
                    assert b.stats['logical']==71
            else:
                raise AssertionError('marker appeared mid-scan')
        for name in ('settings.json','core.sqlite'):
            (phase/name).unlink()
    print('PASS marked alias, marker before opening child and after directory EOF before ready')
    with Guarded(root) as b:
        b.start()
        allow(b)
        os.link(ordinary,profile/'later')
        refuse(b)
        (profile/'later').unlink()
        refuse(b)
    with Guarded(root) as b:
        b.start()
        allow(b)
        profile.rename(root/'moved')
        profile.mkdir()
        refuse(b)
        profile.rmdir()
        (root/'moved').rename(profile)
    with Guarded(root) as b:
        b.start()
        allow(b)
        b.scope.private_roots.add(root/'open')
        refuse(b)
        b.scope.private_roots.remove(root/'open')
        refuse(b)
    with Guarded(root) as b:
        b.start()
        allow(b)
        b.policy_change(lambda:b.scope.private_roots.add(root/'open'))
        b.policy_change(lambda:b.scope.private_roots.remove(root/'open'))
        refuse(b)
    print('PASS post-scan private link, profile move with replacement, scope policy, restored policy generation')
    with Guarded(root) as b:
        b.start()
        allow(b)
        (profile/'unsupported-nested').mkdir()
        refuse(b)
        (profile/'unsupported-nested').rmdir()
    for i in range(65):
        (profile/f'dummy{i}').touch()
    with Guarded(root) as b:
        try:
            b.start()
        except ValueError:
            assert b.stale and b.p is None and not b.live
        else:
            raise AssertionError('manifest truncated')
    for i in range(65):
        (profile/f'dummy{i}').unlink()
    print('PASS unknown private shape and manifest overflow deny without truncation')
    fault=root/'fault'
    fault.mkdir()
    for i in range(1100):
        (fault/f'entry{i}').write_bytes(b'x')
    with Guarded(root) as b:
        b.start(fixture=3)
        assert b.partial and b.stats['errors']==1 and b.stats['files']==2
        assert b.stats['logical']==102
        allow(b)
        sent=[]
        b.publish('lab',b.sid,'summary',sent.append)
        assert json.loads(sent[0])['partial'] and json.loads(sent[0])['logical']==102
    with Guarded(root) as b:
        try:
            b.start(fixture=4)
        except ValueError:
            assert not b.live and b.p.wait(3)==7
        else:
            raise AssertionError('broken root accepted')
    for entry in fault.iterdir():
        entry.unlink()
    fault.rmdir()
    print('PASS refill failure discards incomplete child and refuses incomplete root')
    packet_tests.run(root)
