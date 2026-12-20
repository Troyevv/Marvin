"""Platform contracts on disposable profiles. No game installation or external delivery."""

from contextlib import closing
from pathlib import Path
import tempfile
import unittest

from marvin.core.ipc import GamingRequest
from marvin.core.storage import Store
from marvin.gaming.connections import Connections
from marvin.gaming.descriptor import SCHEMA
from marvin.mcp.access import LocalAccess


def command(action, **kwargs):
    return GamingRequest(op="gaming", panel_token="a" * 64, action=action, **kwargs)


class Transition(unittest.TestCase):
    def test_existing_rows_backup_and_rollback(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        schemas = {"gaming": (SCHEMA[0], SCHEMA[1][:3])}
        with closing(Store(root, "gaming", schemas=schemas)) as old:
            old.db.execute("""INSERT INTO sources(id,game,root,identity,profile,budget,backup,latest)
                              VALUES('old','x4','folder','[]','p','{}','{}','good')""")
            old.db.execute("INSERT INTO snapshots VALUES('good','old','hash','{}','[]')")
            old.db.commit()
        with closing(Store(root, "gaming")) as current:
            self.assertEqual(list(map(tuple, current.db.execute("SELECT * FROM gaming_registry"))),
                             [("old", "x4", "save", "p")])
            self.assertEqual(current.db.execute("SELECT digest FROM snapshots").fetchone()[0], "hash")
        with closing(Store(root / "backups/before-v3", "gaming", schemas=schemas)) as old:
            self.assertEqual(old.db.execute("SELECT latest FROM sources").fetchone()[0], "good")


class Profile(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        (self.root / "profile").mkdir()
        self.store = self.enterContext(closing(Store(self.root / "profile", "gaming")))
        self.access = LocalAccess()
        self.access.module("gaming", True)
        self.access.configure({"gaming_read"})
        self.registry = Connections(self.store, self.access)

    def bind(self, adapter="journal", producer="peer", **kw):
        file = self.root / (producer + ".jsonl")
        file.touch()
        result = self.registry.configure(command("connect", adapter=adapter, producer=producer,
            game_id="example", folder=kw.get("folder", str(file))))
        return self.registry.items[result["source_id"]]

    def grant(self, item, right="external", enabled=True):
        self.registry.configure(command("permit", source_id=item.id, right=right, enabled=enabled))
        return self.registry.items[item.id]


class Rights(Profile):
    def test_restore_cannot_grant(self):
        a = self.bind()
        b = self.grant(self.bind("api"))
        with self.assertRaises(ValueError):
            self.registry.authorize(a, "external")
        backup = self.root / "copy"
        self.store.backup(backup)
        self.registry.configure(command("disconnect", source_id=a.id))
        self.grant(b, "external", False)
        with self.assertRaises(ValueError):
            self.registry.authorize(b, "external")
        self.store.restore(backup)
        restored = Connections(self.store, self.access)
        self.assertEqual(list(restored.items), [b.id])
        self.assertFalse(any(restored.items[b.id].permit.model_dump().values()))
