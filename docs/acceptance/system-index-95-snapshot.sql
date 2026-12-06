-- Read on a local copy of the acceptance.425 index, or a mode=ro connection.
-- One row per scope. No names, paths, grant IDs, journal IDs or file IDs leave SQLite.
-- queue_head is the ticket selected by acceptance.425's name-ordered scheduler.
WITH heads AS (
    SELECT r.scope, p.rowid AS ticket, p.path, p.serial, p.deep
    FROM roots AS r
    JOIN pending AS p ON p.rowid = (
        SELECT q.rowid FROM pending AS q
        WHERE q.scope = r.scope ORDER BY q.path LIMIT 1
    )
)
SELECT
    r.state, r.stage, r.paused, r.mechanism, r.processed,
    (SELECT coalesce(sum(count), 0) FROM totals WHERE scope = r.scope) AS files,
    r.directory_count, r.skipped, r.generation,
    r.journal IS NOT NULL AND r.position IS NOT NULL AS has_checkpoint,
    r.position AS saved_position,
    (SELECT count(*) FROM pending WHERE scope = r.scope) AS pending_dirs,
    (SELECT count(*) FROM pending WHERE scope = r.scope AND deep = 1) AS deep_dirs,
    (SELECT count(*) FROM sweeps WHERE scope = r.scope) AS pending_sweeps,
    h.ticket AS queue_head, h.serial AS head_revision, h.deep AS head_deep,
    CASE WHEN h.ticket IS NOT NULL THEN (
        SELECT count(*) FROM pending AS q WHERE q.scope = r.scope AND q.rowid < h.ticket
    ) END AS older_waiting_tickets,
    CASE WHEN h.ticket IS NOT NULL THEN h.path = '.' END AS head_is_root,
    CASE WHEN h.ticket IS NOT NULL THEN (
        SELECT count(*) FROM nodes INDEXED BY children
        WHERE scope = r.scope AND parent = h.path
    ) END AS head_known_children
FROM roots AS r LEFT JOIN heads AS h ON h.scope = r.scope
ORDER BY r.paused, r.processed DESC;
