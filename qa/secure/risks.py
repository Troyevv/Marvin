"""Negative control. Reproduce the missing object boundary only on synthetic names."""
import json
import os
from broker import Probe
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


def run(root):
    initial(root)
    with Probe(root) as b:
        b.start()
        allow(b)
        out=[]
        b.publish('lab',b.sid,'F',out.append)
        page=json.loads(out[0])
        leak=any(size==10007 for name,size in page['rows'])
        marker(root/'phase')
        b.publish('lab',b.sid,'summary',out.append)
        stale=json.loads(out[1])['logical']!=71
        print('negative-control protected link and stale total',leak,stale)
        assert not leak and not stale
