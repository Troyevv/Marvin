"""Path-free work counters. Queue gauges and cursor observations commit with the work."""


def install(db):
    """Add instrumentation to a populated index once, without revisiting indexed names."""
    db.execute('ALTER TABLE roots ADD COLUMN work_since INTEGER')
    columns = ('pending_deep', 'pending_shallow', 'sweeps_pending', 'inaccessible_count',
               'new_names', 'changed_names', 'unchanged_names', 'enumerate_ns', 'apply_ns',
               'prune_ns', 'journal_advances')
    for column in columns:
        db.execute(f'ALTER TABLE roots ADD COLUMN work_{column} INTEGER NOT NULL DEFAULT 0')
    db.execute('ALTER TABLE roots ADD COLUMN work_journal_at_tail INTEGER')
    db.execute('ALTER TABLE roots ADD COLUMN work_journal_sample_at REAL')
    # Only the retained work queues are counted. The nodes and objects tables can
    # hold millions of rows and need no backfill to establish this baseline.
    db.execute("""UPDATE roots SET work_since=CAST(strftime('%s','now') AS INTEGER),
        work_pending_deep=(SELECT count(*) FROM pending WHERE scope=roots.scope AND deep=1),
        work_pending_shallow=(SELECT count(*) FROM pending WHERE scope=roots.scope AND deep=0),
        work_sweeps_pending=(SELECT count(*) FROM sweeps WHERE scope=roots.scope),
        work_inaccessible_count=(SELECT count(*) FROM inaccessible WHERE scope=roots.scope)""")
    db.execute("""CREATE TRIGGER index_work_root AFTER INSERT ON roots BEGIN
        UPDATE roots SET work_since=CAST(strftime('%s','now') AS INTEGER) WHERE scope=new.scope; END""")
    db.execute("""CREATE TRIGGER index_work_enqueue AFTER INSERT ON pending BEGIN UPDATE roots SET
        work_pending_deep=work_pending_deep+new.deep, work_pending_shallow=work_pending_shallow+(1-new.deep)
        WHERE scope=new.scope; END""")
    db.execute("""CREATE TRIGGER index_work_dequeue AFTER DELETE ON pending BEGIN UPDATE roots SET
        work_pending_deep=work_pending_deep-old.deep, work_pending_shallow=work_pending_shallow-(1-old.deep)
        WHERE scope=old.scope; END""")
    db.execute("""CREATE TRIGGER index_work_depth AFTER UPDATE OF deep ON pending WHEN old.deep!=new.deep
        BEGIN UPDATE roots SET work_pending_deep=work_pending_deep+new.deep-old.deep,
        work_pending_shallow=work_pending_shallow+old.deep-new.deep WHERE scope=new.scope; END""")
    for table, column in (("sweeps", "work_sweeps_pending"), ("inaccessible", "work_inaccessible_count")):
        db.execute(f"""CREATE TRIGGER index_work_add_{table} AFTER INSERT ON {table} BEGIN
            UPDATE roots SET {column}={column}+1 WHERE scope=new.scope; END""")
        db.execute(f"""CREATE TRIGGER index_work_remove_{table} AFTER DELETE ON {table} BEGIN
            UPDATE roots SET {column}={column}-1 WHERE scope=old.scope; END""")


def read(root):
    # All fields come from the same committed root row as state and processed.
    return {
        'since': root['work_since'],
        'pending_deep': root['work_pending_deep'], 'pending_shallow': root['work_pending_shallow'],
        'sweeps_pending': root['work_sweeps_pending'], 'inaccessible_directories': root['work_inaccessible_count'],
        'new_names': root['work_new_names'], 'changed_names': root['work_changed_names'],
        'unchanged_names': root['work_unchanged_names'],
        'enumerate_seconds': root['work_enumerate_ns'] / 1e9, 'apply_seconds': root['work_apply_ns'] / 1e9,
        'prune_seconds': root['work_prune_ns'] / 1e9,
        'checkpoint_present': root['mechanism'] == 'usn' and root['journal'] is not None and root['position'] is not None,
    }
