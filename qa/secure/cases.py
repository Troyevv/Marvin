from broker import Probe
def run(root):
    root.mkdir()
    (root/'visible').write_bytes(b'x')
    with Probe(root) as b:
        b.start()
        assert b.stats['files']==1
        b.local_consent('lab',b.local_prompt('lab'),True)
        b.publish('lab',b.sid,'F',lambda answer: None)
    assert b.p.returncode==0
