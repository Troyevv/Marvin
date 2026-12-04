"""Local Dot projections of authenticated replies and Core delivery receipts."""

DOT_NOTIFICATION = """json_extract(m.payload,'$.origin')='remote_notification' AND (
                 json_extract(m.payload,'$.category')='initiative.'||json_extract(m.payload,'$.event_id') OR
                 json_extract(m.payload,'$.category')='discovery.'||json_extract(m.payload,'$.discovery_id'))"""


def initiative_messages(core):
    """Local panel projection of accepted proactive messages and their receipt times."""

    def read(db):
        query = f"""FROM audit a JOIN messages m ON m.id=a.object_id
                   WHERE a.event='message.accept' AND {DOT_NOTIFICATION}"""
        count = db.execute(
            "SELECT count(*) "
            + query
            + " AND julianday(a.at)>=julianday('now','-1 day')"
        ).fetchone()[0]
        rows = db.execute(
            """SELECT m.id, m.delivery, a.at, json_extract(m.payload,'$.title') AS title,
                            json_extract(m.payload,'$.category') AS category """
            + query
            + " ORDER BY a.id DESC LIMIT 100"
        )
        return count, [dict(row) for row in rows]

    return core.run(read)


def dot_reports(core):
    """Only locally bound messages. A caller-supplied source name never proves Dot ownership."""

    def read(db):
        rows = db.execute(f"""SELECT m.id,m.delivery,a.at,
            json_extract(m.payload,'$.title') AS title,
            substr(coalesce(nullif(nullif(json_extract(m.payload,'$.content_markdown'),''),json_extract(m.payload,'$.title')),
                (SELECT json_extract(value,'$.text') FROM json_each(m.payload,'$.rich_response.blocks')
                  WHERE json_extract(value,'$.type')='markdown' LIMIT 1),''),1,180) AS detail,
            json_extract(m.payload,'$.event_id') AS event_id,
            json_extract(m.payload,'$.discovery_id') AS discovery_id,
            json_extract(m.payload,'$.executor_source') AS executor_source,
            json_extract(m.payload,'$.origin') AS origin
            FROM audit a JOIN messages m ON m.id=a.object_id
            WHERE a.event='message.accept' AND (
            (json_extract(m.payload,'$.origin')='dot_reply'
               AND m.id='dot:'||json_extract(m.payload,'$.dot_request.id')
               AND json_extract(m.payload,'$.dot_request.state')='answered')
            OR ({DOT_NOTIFICATION}))
            ORDER BY a.id DESC LIMIT 10""")
        return [dict(row) for row in rows]

    return core.run(read)
