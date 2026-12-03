"""In-process consumer API. A handler writes derived rows on the supplied connection."""

from .journal import BATCH_BYTES, BATCH_ROWS


def replay(store, consumer: str, version: int, apply):
    """Apply one bounded page and checkpoint in the same EDGPT transaction."""

    def page(db):
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT seq FROM replay_cursors WHERE consumer=? AND version=?",
            (consumer, version),
        ).fetchone()
        cursor = row[0] if row else 0
        used = count = 0
        for observation in db.execute(
            "SELECT * FROM observations WHERE seq>? ORDER BY seq LIMIT ?",
            (cursor, BATCH_ROWS),
        ):
            apply(db, observation)
            cursor = observation["seq"]
            used += len(observation["raw"])
            count += 1
            if used >= BATCH_BYTES:
                break
        if count:
            db.execute(
                "INSERT OR REPLACE INTO replay_cursors VALUES(?,?,?)",
                (consumer, version, cursor),
            )
        return count

    return store.run(page)
