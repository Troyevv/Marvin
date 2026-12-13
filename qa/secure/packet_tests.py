import contextlib
import io
import json
import logging
import socket

from cases import allow, concurrent, deny
from egress import Outbox
from fixture_policy import Guarded
from broker import RIGHTS


def empty(peer):
    peer.setblocking(False)
    try:
        assert peer.recv(1)==b''
    except BlockingIOError:
        pass


def receive(peer):
    peer.settimeout(2)
    raw=b''
    while b'\r\n\r\n' not in raw:
        piece=peer.recv(4096)
        assert piece
        raw+=piece
    head,body=raw.split(b'\r\n\r\n',1)
    assert b'Cache-Control: no-store' in head
    length=int(head.split(b'Content-Length: ')[1])
    while len(body)<length:
        piece=peer.recv(4096)
        assert piece
        body+=piece
    assert len(body)==length
    result=json.loads(body)
    assert result['id']==1
    return json.loads(result['result']['content'][0]['text'])


def run(root):
    with Guarded(root) as b:
        b.start()
        allow(b)
        tx,rx=socket.socketpair()
        with tx,rx:
            q=Outbox(b,tx,'lab')
            q.enqueue('F',1)
            assert q.flush_one()=='sent'
            payload=receive(rx)
            assert payload['logical']==102 and len(payload['rows'])==2
            assert q.flush_one()=='empty'
            q.enqueue('F',1)
            b.revoke()
            allow(b)
            assert q.flush_one()=='blocked'
            empty(rx)
            q.enqueue('F',1)
            assert q.flush_one(pause=concurrent(lambda:(b.revoke(),allow(b))))=='blocked'
            empty(rx)
            q.enqueue('F',1)
            assert q.flush_one(test_fault='busy')=='retry'
            assert 'public' not in repr(q.pending) and len(q.pending)==1
            b.revoke()
            assert q.flush_one()=='blocked'
            empty(rx)
            allow(b)
            q.enqueue('summary',1)
            assert q.flush_one(test_fault='busy')=='retry'
            assert q.flush_one()=='sent'
            assert receive(rx)['logical']==102
            q.enqueue('F',1)
            assert q.flush_one(test_fault='busy')=='retry'
            assert q.flush_one(test_fault='busy')=='blocked' and not q.pending
            empty(rx)
            other,spy=socket.socketpair()
            with other,spy:
                q.enqueue('F',1)
                assert q.flush_one(pause=concurrent(lambda:q.bind(other,'other')))=='blocked'
                empty(rx)
                empty(spy)
                q.bind(tx,'lab')
                q.enqueue('F',1)
                q.bind(other,'lab')
                q.bind(tx,'lab')
                assert q.flush_one()=='blocked'
                empty(rx)
                empty(spy)
            log=io.StringIO()
            handler=logging.StreamHandler(log)
            logging.getLogger().addHandler(handler)
            try:
                def fault():
                    raise OSError('PRIVATE-ERROR-7731',str(root/'open'/'public'))
                with contextlib.redirect_stderr(log),contextlib.redirect_stdout(log):
                    q.enqueue('F',1)
                    failure=q.flush_one(pause=fault)
                assert failure=='blocked' and not q.pending
                assert not log.getvalue() and set(q.events)<={'sent','blocked','retry'}
                empty(rx)
            finally:
                logging.getLogger().removeHandler(handler)
            for _ in range(8):
                q.enqueue('summary',1)
            try:
                q.enqueue('F',1)
            except ValueError:
                assert len(q.pending)==8
            else:
                raise AssertionError('overflow admitted')
            b.revoke()
            allow(b)
            assert all(q.flush_one()=='blocked' for _ in range(8))
            empty(rx)
            q.enqueue('F',1)
            assert q.flush_one(test_fault='partial')=='incomplete' and not q.pending
            rx.settimeout(2)
            assert rx.recv(512)==b'HTTP/1.1' and rx.recv(1)==b''
            assert q.flush_one()=='empty'
    print('PASS socket response, stale ticket, revoke and restore, retry, recipient, connection ABA, redaction, short write')
    for test in ('grant','analysis','scope','exit','policy','acl'):
        with Guarded(root) as b:
            b.start()
            allow(b)
            tx,rx=socket.socketpair()
            with tx,rx:
                q=Outbox(b,tx,'lab')
                q.enqueue('F',1)
                def revoke():
                    if test in ('grant','analysis'):
                        right=RIGHTS[int(test=='analysis')]
                        b.access.set_grant(right,False)
                        b.access.set_grant(right,True)
                    elif test=='scope':
                        b.scope.revoke(b.token)
                    elif test=='policy':
                        b.policy_change(lambda:None)
                    elif test=='acl':
                        deny(root/'open'/'public',0x80)
                    else:
                        b.p.kill()
                        b.p.wait(3)
                assert q.flush_one(pause=concurrent(revoke))=='blocked',test
                empty(rx)
                assert not q.pending
                if test=='acl':
                    q.enqueue('F',1)
                    assert q.flush_one()=='sent'
                    after=receive(rx)
                    assert after['historical'] and after['logical']==102
                    assert len(after['rows'])==1 and after['rows'][0][1]==31
                    assert 'public' not in str(after)
    print('PASS last socket write after both grants, scope, process death, policy epoch and ACL changed')
