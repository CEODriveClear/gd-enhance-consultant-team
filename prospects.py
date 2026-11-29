"""Prospect identity, current pipeline stage and engagement history."""

STAGES = {
    "new": "New",
    "attempted": "Attempted",
    "engaged": "Engaged",
    "qualified": "Qualified",
    "booked": "Booked",
    "won": "Won",
    "lost": "Closed",
}
CALL_OUTCOMES = {
    "connected": "Connected",
    "voicemail": "Left voicemail",
    "no_answer": "No answer",
    "callback": "Callback requested",
    "wrong_number": "Wrong number",
}
PAGE_SIZE = 32

# Explicit stages take precedence. Automatic stages reflect recorded contact
# events, rather than scheduled activity or the existence of a phone number.
SUMMARY_COLUMNS = """
p.id, p.name, p.company, p.stage AS override,
EXISTS(SELECT 1 FROM prospect_events e WHERE e.prospect_id=p.id AND e.kind='call') AS called,
COALESCE(p.stage, CASE
  WHEN EXISTS (
    SELECT 1 FROM prospect_channels pc JOIN slots s ON s.contact_id=pc.contact_id
    WHERE pc.prospect_id=p.id AND s.booked IS NOT NULL
  ) THEN 'booked'
  WHEN EXISTS (
    SELECT 1 FROM prospect_events e WHERE e.prospect_id=p.id AND e.kind='call'
      AND e.value IN ('connected','callback')
  ) OR EXISTS (
    SELECT 1 FROM prospect_channels pc JOIN messages m ON m.contact_id=pc.contact_id
    WHERE pc.prospect_id=p.id AND m.kind='inbound' AND m.status NOT IN ('ignored','skipped')
      AND m.detail NOT IN ('Opted out','Contact opted out','Customer declined')
  ) THEN 'engaged'
  WHEN EXISTS (
    SELECT 1 FROM prospect_events e WHERE e.prospect_id=p.id AND e.kind='call'
  ) OR EXISTS (
    SELECT 1 FROM prospect_channels pc JOIN messages m ON m.contact_id=pc.contact_id
    WHERE pc.prospect_id=p.id AND m.status='accepted' AND m.kind!='inbound'
  ) THEN 'attempted'
  ELSE 'new'
END) AS stage
"""


def backfill(db, stamp):
    # Older releases stored the two channels independently. Re-importing a
    # shared CSV row can link new channels; this migration avoids guessing.
    for contact in db.execute(
        """SELECT c.id,c.name FROM contacts c
           WHERE EXISTS (SELECT 1 FROM list_members lm WHERE lm.contact_id=c.id)
             AND NOT EXISTS (SELECT 1 FROM prospect_channels pc WHERE pc.contact_id=c.id)"""
    ).fetchall():
        prospect = db.execute(
            "INSERT INTO prospects(name,created) VALUES (?,?)", (contact["name"], stamp),
        ).lastrowid
        db.execute("INSERT INTO prospect_channels VALUES (?,?)", (contact["id"], prospect))


def snapshot(db, list_id, search, call_filter, stage, after):
    clauses = []
    params = []
    if list_id:
        clauses.append("""EXISTS (
            SELECT 1 FROM prospect_channels pc JOIN list_members lm ON lm.contact_id=pc.contact_id
            WHERE pc.prospect_id=p.id AND lm.list_id=?
        )""")
        params.append(list_id)
    if search:
        digits = "".join(x for x in search if "0" <= x <= "9")
        match_phone = bool(digits) and all(x in "0123456789+-.() " for x in search)
        clauses.append("""(
            instr(lower(p.name),?) OR instr(lower(p.company),?) OR EXISTS (
                SELECT 1 FROM prospect_channels pc JOIN contacts c ON c.id=pc.contact_id
                WHERE pc.prospect_id=p.id AND instr(lower(c.address),?)
            )
        )""")
        params.extend([search.lower(), search.lower(), digits if match_phone else search.lower()])
    scope = " WHERE " + " AND ".join(clauses) if clauses else ""
    sql = f"WITH base AS (SELECT {SUMMARY_COLUMNS} FROM prospects p {scope})"
    call_predicate = {"called": "called=1", "uncalled": "called=0"}.get(call_filter, "1=1")
    counts = {row["stage"]: row for row in db.execute(
        sql + f" SELECT stage,COUNT(*) AS total,SUM(called) AS called FROM base WHERE {call_predicate} GROUP BY stage",
        params,
    )}
    branches = [
        {"id": key, "label": label,
         "total": counts[key]["total"] if key in counts else 0,
         "called": counts[key]["called"] if key in counts else 0}
        for key, label in STAGES.items()
    ]
    rows = [dict(row) for row in db.execute(
        sql + f"""
        SELECT page.*,
          (SELECT e.value FROM prospect_events e WHERE e.prospect_id=page.id AND e.kind='call'
           ORDER BY e.created DESC,e.id DESC LIMIT 1) AS last_outcome
        FROM (
          SELECT * FROM base WHERE {call_predicate} AND id>? AND (?='' OR stage=?)
          ORDER BY id LIMIT ?
        ) page ORDER BY page.id
        """,
        (*params, after, stage, stage, PAGE_SIZE + 1),
    )]
    return {
        "stages": branches,
        "total": sum(x["total"] for x in branches),
        "called": sum(x["called"] for x in branches),
        "matched": counts[stage]["total"] if stage in counts else 0 if stage else sum(x["total"] for x in branches),
        "records": rows[:PAGE_SIZE],
        "next": rows[PAGE_SIZE-1]["id"] if len(rows) > PAGE_SIZE else None,
    }


def detail(db, prospect_id):
    row = db.execute(f"SELECT {SUMMARY_COLUMNS} FROM prospects p WHERE p.id=?", (prospect_id,)).fetchone()
    if row is None:
        return None
    methods = db.execute(
        """SELECT c.id,c.channel,c.address,c.opted_in,c.suppressed
           FROM prospect_channels pc JOIN contacts c ON c.id=pc.contact_id
           WHERE pc.prospect_id=? ORDER BY c.channel,c.id""", (prospect_id,),
    )
    lists = db.execute(
        """SELECT DISTINCT l.name FROM prospect_channels pc JOIN list_members lm ON lm.contact_id=pc.contact_id
           JOIN lists l ON l.id=lm.list_id WHERE pc.prospect_id=? ORDER BY l.name LIMIT 25""", (prospect_id,),
    )
    activity = db.execute(
        """SELECT e.kind,e.value,e.note,e.created,e.id FROM prospect_events e WHERE e.prospect_id=?
           UNION ALL
           SELECT CASE WHEN m.kind='inbound' THEN 'reply' ELSE 'sent' END,c.channel,
                  substr(COALESCE(m.rendered,m.body),1,280),m.created,m.id
           FROM prospect_channels pc JOIN contacts c ON c.id=pc.contact_id JOIN messages m ON m.contact_id=c.id
           WHERE pc.prospect_id=? AND (m.status='accepted' OR (m.kind='inbound' AND m.status!='ignored'))
           UNION ALL
           SELECT 'booking','booked','',s.booked,s.id FROM prospect_channels pc JOIN slots s ON s.contact_id=pc.contact_id
           WHERE pc.prospect_id=? AND s.booked IS NOT NULL
           ORDER BY created DESC,id DESC LIMIT 24""", (prospect_id,) * 3,
    )
    return {
        **dict(row),
        "channels": [dict(x) for x in methods],
        "lists": [x["name"] for x in lists],
        "activity": [dict(x) for x in activity],
    }
