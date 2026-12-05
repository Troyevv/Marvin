"""Authorization, framing and queue invariants of the optional MFT reader."""

from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import struct
import unittest

from marvin.system import index_acceleration as acceleration
from marvin.system import index_helper, index_store


class SnapshotCertificates(unittest.TestCase):
    def test_empty_proof_only_retires_unchanged_shallow_ticket_for_same_identity(self):
        with TemporaryDirectory() as tmp, closing(index_store.open_index(Path(tmp)/"index.db")) as db:
            with db:
                for scope in ("c", "d"):
                    db.execute("INSERT INTO roots(scope,mechanism,state,journal,position,paused) VALUES(?,'usn','indexing','j',778,?)",
                               (scope, int(scope == "d")))
                    for n, path in enumerate(("empty", "became-deep", "changed-ticket", "replaced", "added-child", "denied", "safe-again"), 1):
                        db.execute("INSERT INTO nodes(scope,path,parent,fid,directory,bytes,category) VALUES(?,? ,'.',?,1,0,'')",
                                   (scope,path,str(n)))
                        index_store.queue(db, scope, path)
            journal, snap = acceleration.select_tickets(db, "c")
            self.assertEqual(len(snap),7)
            proofs = {p: (*ticket, 800) for p, ticket in snap.items()}
            with self.assertRaisesRegex(ValueError, "scope_not_active"):
                acceleration.select_tickets(db,"d")
            with db:
                db.execute("UPDATE pending SET deep=1 WHERE scope='c' AND path='became-deep'")
                index_store.queue(db, "c", "changed-ticket")
                db.execute("UPDATE nodes SET fid='88' WHERE scope='c' AND path='replaced'")
                db.execute("INSERT INTO nodes(scope,path,parent,fid,directory,bytes,category) VALUES('c','child','added-child','child',0,1,'docs')")
                db.execute("INSERT INTO inaccessible VALUES('c','denied')")
                acceleration.retire_verified(db,"c","wrong-journal",proofs.items())
                self.assertEqual(db.execute("SELECT COUNT(*) FROM pending WHERE scope='c'").fetchone()[0],7)
                acceleration.retire_verified(db,"c",journal,[(p, (*t[:3], 770)) for p,t in proofs.items()])
                self.assertEqual(db.execute("SELECT COUNT(*) FROM pending WHERE scope='c'").fetchone()[0],7)
                acceleration.retire_verified(db,"c",journal,proofs.items())
            self.assertEqual({r[0] for r in db.execute("SELECT path FROM pending WHERE scope='c'")},
                             {"became-deep","changed-ticket","replaced","added-child","denied"})
            self.assertEqual(db.execute("SELECT COUNT(*) FROM pending WHERE scope='d'").fetchone()[0],7)
            self.assertEqual(tuple(db.execute("SELECT paused,position,journal FROM roots WHERE scope='d'").fetchone()),(1,778,"j"))


class Protocol(unittest.TestCase):
    def test_fixed_target_and_restricted_relative_names(self):
        raw = index_helper.request(("C", 987, 5), [r"C:\Profiles\Private", r"D:\Elsewhere"])
        self.assertEqual(struct.unpack_from("<I", raw)[0], len(raw)-4)
        self.assertEqual(struct.unpack_from("<4sBQQH", raw,4), (b"MFI1",ord("C"),987,5,1))
        for p in ("../private", "a/../b","C:/secret",r"\\server\x", "a:b", "a\0b","x//y"):
            name = p.encode("utf-16le")
            with self.subTest(path=p), self.assertRaises(ValueError):
                index_helper.decode_record(index_helper.FILE.pack(5, 22, -1, len(name)//2) + name)
        name = "资料/1.txt".encode("utf-16le")
        self.assertEqual(index_helper.decode_record(index_helper.FILE.pack(78, 3, -1, len(name)//2)+name),
                         ("资料/1.txt","78",3,None))
