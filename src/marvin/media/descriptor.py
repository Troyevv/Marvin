"""Private Windows library. No provider, grants, events or tools in the gateway."""

from marvin.core.contract import Manifest

SCHEMA = (0x4D5606, ((
    "CREATE TABLE settings (id INTEGER PRIMARY KEY CHECK(id=1), collecting INTEGER NOT NULL)",
    "INSERT INTO settings VALUES (1,1)",
    "CREATE TABLE games (executable TEXT PRIMARY KEY, title TEXT NOT NULL)",
    "CREATE TABLE artwork (digest TEXT PRIMARY KEY, jpeg BLOB NOT NULL)",
    """CREATE TABLE plays (
        id TEXT PRIMARY KEY, title TEXT NOT NULL, artist TEXT NOT NULL, album TEXT NOT NULL,
        cover TEXT NOT NULL, repeated INTEGER NOT NULL)""",
    """CREATE TABLE spans (
        play TEXT NOT NULL, start INTEGER NOT NULL, end INTEGER NOT NULL CHECK(end>start),
        game TEXT NOT NULL, PRIMARY KEY(play,start))""",
    "CREATE INDEX spans_end ON spans(end)",
),))

DESCRIPTOR = Manifest("media", 1, schema=SCHEMA, builtin=True)
