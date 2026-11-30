"""Prospect identity, current pipeline stage and engagement history."""

from collections import defaultdict

from geography import city_coordinates, city_point, region_name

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
GRAPH_PAGE_SIZE = 2500
PROFILE_FIELDS = ("title", "website", "linkedin", "email_verification", "source", "notes", "outreach_status", "owner")
MISSING_NAMES = {
    "", "-", "–", "—", "n/a", "none", "no name", "not available",
    "unknown", "unknown prospect", "unnamed", "unnamed prospect",
}

# Explicit stages take precedence. Automatic stages reflect recorded contact
# events, rather than scheduled activity or the existence of a phone number.
STAGE_SQL = """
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
END)
"""
SUMMARY_COLUMNS = f"""
p.id, p.name, p.company, p.stage AS override,
EXISTS(SELECT 1 FROM prospect_events e WHERE e.prospect_id=p.id AND e.kind='call') AS called,
{STAGE_SQL} AS stage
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


def known_name(value):
    name = " ".join((value or "").split())
    return "" if name.casefold() in MISSING_NAMES else name


def add_identity_labels(db, records):
    candidates = {}
    for record in records:
        person = known_name(record["name"])
        company = known_name(record["company"])
        record["display_company"] = company
        if person and person.casefold() != company.casefold():
            record.update(display_name=person, display_kind="person")
        else:
            record.update(display_name=company or f"Prospect #{record['id']}",
                          display_kind="company" if company else "prospect")
            candidates[record["id"]] = company.casefold()
    if not candidates:
        return

    # Legacy imports can have a name on a linked contact but none on the prospect.
    # Use it only if the linked names agree, and skip stored business labels.
    linked = defaultdict(dict)
    ids = list(candidates)
    for start in range(0, len(ids), 500):
        batch = ids[start:start + 500]
        placeholders = ",".join("?" for _ in batch)
        for row in db.execute(f"""
            SELECT pc.prospect_id,c.name,c.address FROM prospect_channels pc
            JOIN contacts c ON c.id=pc.contact_id WHERE pc.prospect_id IN ({placeholders})
            ORDER BY pc.contact_id
            """, batch,
        ):
            name = known_name(row["name"])
            key = name.casefold()
            identity = row["prospect_id"]
            if name and key not in {candidates[identity], row["address"].casefold()}:
                linked[identity].setdefault(key, name)
    for record in records:
        available = linked.get(record["id"], {})
        if len(available) == 1:
            record.update(display_name=next(iter(available.values())), display_kind="person")


def add_contact_methods(db, records):
    if not records:
        return
    placeholders = ",".join("?" for _ in records)
    addresses = defaultdict(dict)
    for row in db.execute(f"""
        WITH methods AS (
            SELECT pc.prospect_id,c.channel,c.address,
                   ROW_NUMBER() OVER (PARTITION BY pc.prospect_id,c.channel ORDER BY c.suppressed,c.id) AS position,
                   COUNT(*) OVER (PARTITION BY pc.prospect_id,c.channel) AS total
            FROM prospect_channels pc JOIN contacts c ON c.id=pc.contact_id
            WHERE pc.prospect_id IN ({placeholders})
        ) SELECT prospect_id,channel,address,total FROM methods WHERE position=1
        """, [row["id"] for row in records],
    ):
        addresses[row["prospect_id"]][row["channel"]] = {"address": row["address"], "total": row["total"]}
    for record in records:
        record["methods"] = addresses[record["id"]]


def search_scope(search, *, include_location=False):
    digits = "".join(x for x in search if "0" <= x <= "9")
    match_phone = bool(digits) and all(x in "0123456789+-.() " for x in search)
    clause = """
        instr(lower(p.name),?) OR instr(lower(p.company),?) OR EXISTS (
            SELECT 1 FROM prospect_channels pc JOIN contacts c ON c.id=pc.contact_id
            WHERE pc.prospect_id=p.id AND (instr(lower(c.address),?) OR instr(lower(c.name),?))
        )
    """
    needle = search.lower()
    params = (needle, needle, digits if match_phone else needle, needle)
    if include_location:
        clause += " OR instr(lower(pp.city),?) OR instr(lower(pp.location),?)"
        params += (needle, needle)
    return f"({clause})", params


def graph_matches(db, search):
    clause, values = search_scope(search)
    return {"ids": [row["id"] for row in db.execute(
        f"SELECT p.id FROM prospects p WHERE {clause} ORDER BY p.id", values,
    )]}


def graph_page(db, after, through):
    if not through:
        through = db.execute("SELECT COALESCE(MAX(id),0) FROM prospects").fetchone()[0]
    rows = db.execute(f"""
        SELECT {SUMMARY_COLUMNS}, COALESCE(pp.niche,'') AS niche, COALESCE(pp.location,'') AS location
        FROM prospects p LEFT JOIN prospect_profiles pp ON pp.prospect_id=p.id
        WHERE p.id>? AND p.id<=? ORDER BY p.id LIMIT ?
        """, (after, through, GRAPH_PAGE_SIZE + 1),
    ).fetchall()
    page = [dict(row) for row in rows[:GRAPH_PAGE_SIZE]]
    if not page:
        return {"points": [], "through": through, "next": None}
    members = defaultdict(list)
    span = (after, page[-1]["id"])
    for row in db.execute("""
        SELECT pc.prospect_id, lm.list_id FROM prospect_channels pc
        JOIN list_members lm ON lm.contact_id=pc.contact_id WHERE pc.prospect_id>? AND pc.prospect_id<=?
        UNION
        SELECT prospect_id,list_id FROM prospect_lists WHERE prospect_id>? AND prospect_id<=?
        ORDER BY 1,2
        """, (*span, *span),
    ):
        members[row["prospect_id"]].append(row["list_id"])
    add_identity_labels(db, page)
    return {
        "points": [[p["id"], p["stage"], p["called"], p["name"], p["company"],
                    p["niche"], p["location"], members[p["id"]], p["display_name"]] for p in page],
        "through": through, "next": page[-1]["id"] if len(rows) > GRAPH_PAGE_SIZE else None,
    }


def snapshot(db, list_id, search, call_filter, stage, after):
    clauses = []
    params = []
    if list_id:
        clauses.append("""(
            EXISTS (SELECT 1 FROM prospect_lists pl WHERE pl.prospect_id=p.id AND pl.list_id=?)
            OR EXISTS (
                SELECT 1 FROM prospect_channels pc JOIN list_members lm ON lm.contact_id=pc.contact_id
                WHERE pc.prospect_id=p.id AND lm.list_id=?
            )
        )""")
        params.extend([list_id, list_id])
    if search:
        clause, values = search_scope(search)
        clauses.append(clause)
        params.extend(values)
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
        SELECT page.*, COALESCE(pp.city,'') AS city, COALESCE(pp.region,'') AS region,
          COALESCE(pp.location,'') AS location, COALESCE(pp.niche,'') AS niche, COALESCE(pp.title,'') AS title,
          (SELECT e.value FROM prospect_events e WHERE e.prospect_id=page.id AND e.kind='call'
           ORDER BY e.created DESC,e.id DESC LIMIT 1) AS last_outcome
        FROM (
          SELECT * FROM base WHERE {call_predicate} AND id>? AND (?='' OR stage=?)
          ORDER BY id LIMIT ?
        ) page LEFT JOIN prospect_profiles pp ON pp.prospect_id=page.id ORDER BY page.id
        """,
        (*params, after, stage, stage, PAGE_SIZE + 1),
    )]
    page = rows[:PAGE_SIZE]
    add_identity_labels(db, page)
    add_contact_methods(db, page)
    for row in page:
        row["region_name"] = region_name(row["region"])
    return {
        "stages": branches,
        "total": sum(x["total"] for x in branches),
        "called": sum(x["called"] for x in branches),
        "matched": counts[stage]["total"] if stage in counts else 0 if stage else sum(x["total"] for x in branches),
        "records": page,
        "next": rows[PAGE_SIZE-1]["id"] if len(rows) > PAGE_SIZE else None,
    }


def detail(db, prospect_id):
    row = db.execute(f"SELECT {SUMMARY_COLUMNS} FROM prospects p WHERE p.id=?", (prospect_id,)).fetchone()
    if row is None:
        return None
    record = dict(row)
    add_identity_labels(db, [record])
    methods = db.execute(
        """SELECT c.id,c.channel,c.address,c.opted_in,c.suppressed
           FROM prospect_channels pc JOIN contacts c ON c.id=pc.contact_id
           WHERE pc.prospect_id=? ORDER BY c.channel,c.id""", (prospect_id,),
    )
    lists = db.execute("""
        SELECT l.name FROM prospect_lists pl JOIN lists l ON l.id=pl.list_id WHERE pl.prospect_id=?
        UNION
        SELECT l.name FROM prospect_channels pc JOIN list_members lm ON lm.contact_id=pc.contact_id
          JOIN lists l ON l.id=lm.list_id WHERE pc.prospect_id=?
        ORDER BY 1 LIMIT 25
        """, (prospect_id, prospect_id),
    )
    columns = ("niche", "location", "city", "region", "country", *PROFILE_FIELDS)
    profile = db.execute(
        f"SELECT {','.join(columns)} FROM prospect_profiles WHERE prospect_id=?", (prospect_id,),
    ).fetchone()
    last_call = db.execute("""SELECT value,created FROM prospect_events WHERE prospect_id=? AND kind='call'
                              ORDER BY created DESC,id DESC LIMIT 1""", (prospect_id,)).fetchone()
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
    place = dict(profile) if profile else dict.fromkeys(columns, "")
    return {
        **record,
        **place,
        "region_name": region_name(place.get("region", "")),
        "last_call": dict(last_call) if last_call else None,
        "channels": [dict(x) for x in methods],
        "lists": [x["name"] for x in lists],
        "activity": [dict(x) for x in activity],
    }


def _scope(list_id, search, niche):
    clauses, params = [], []
    if list_id:
        clauses.append("""(
            EXISTS (SELECT 1 FROM prospect_lists pl WHERE pl.prospect_id=p.id AND pl.list_id=?)
            OR EXISTS (
                SELECT 1 FROM prospect_channels pc JOIN list_members lm ON lm.contact_id=pc.contact_id
                WHERE pc.prospect_id=p.id AND lm.list_id=?
            )
        )""")
        params.extend([list_id, list_id])
    if search:
        clause, values = search_scope(search, include_location=True)
        clauses.append(clause)
        params.extend(values)
    if niche:
        clauses.append("lower(COALESCE(pp.niche,''))=lower(?)")
        params.append(niche)
    return clauses, params


def _territory_base(list_id, search, niche, region=""):
    clauses, params = _scope(list_id, search, niche)
    if region:
        clauses.append("COALESCE(pp.region,'')=?")
        params.append(region)
    scope = " WHERE " + " AND ".join(clauses) if clauses else ""
    sql = f"""WITH base AS (
        SELECT {SUMMARY_COLUMNS},
               COALESCE(pp.region,'') AS region,
               COALESCE(pp.city,'') AS city,
               COALESCE(pp.niche,'') AS niche
        FROM prospects p
        LEFT JOIN prospect_profiles pp ON pp.prospect_id=p.id
        {scope}
    )"""
    return sql, params


def territory(db, list_id, search, niche, call_filter, stage):
    sql, params = _territory_base(list_id, search, niche)
    call_predicate = {"called": "called=1", "uncalled": "called=0"}.get(call_filter, "1=1")
    grouped = db.execute(
        sql + f"""
        SELECT region, stage, COUNT(*) AS total, COALESCE(SUM(called),0) AS called
        FROM base WHERE {call_predicate} AND (?='' OR stage=?)
        GROUP BY region, stage
        """,
        (*params, stage, stage),
    ).fetchall()
    regions = {}
    unlocated = 0
    for row in grouped:
        if not row["region"]:
            unlocated += row["total"]
            continue
        bucket = regions.setdefault(row["region"], {
            "id": row["region"], "name": region_name(row["region"]),
            "country": row["region"].split("-", 1)[0],
            "total": 0, "called": 0, "stages": {key: 0 for key in STAGES},
        })
        bucket["total"] += row["total"]
        bucket["called"] += row["called"]
        if row["stage"] in bucket["stages"]:
            bucket["stages"][row["stage"]] = row["total"]
    cities = []
    for row in db.execute(
        sql + f"""
        SELECT region, city, COUNT(*) AS total
        FROM base
        WHERE region!='' AND city!='' AND {call_predicate} AND (?='' OR stage=?)
        GROUP BY region, city
        ORDER BY total DESC, city
        LIMIT 500
        """,
        (*params, stage, stage),
    ):
        coordinates = city_coordinates(row["region"], row["city"])
        point = city_point(row["region"], row["city"], coordinates) if coordinates else None
        cities.append({
            "region": row["region"], "city": row["city"], "total": row["total"],
            "x": point[0] if point else None, "y": point[1] if point else None,
            "lon": coordinates[0] if coordinates else None,
            "lat": coordinates[1] if coordinates else None,
        })
    niches = [row["niche"] for row in db.execute(
        """SELECT niche FROM prospect_profiles WHERE niche!=''
           GROUP BY niche ORDER BY COUNT(*) DESC, niche LIMIT 60"""
    )]
    located = sum(item["total"] for item in regions.values())
    return {
        "regions": list(regions.values()),
        "cities": cities,
        "unlocated": unlocated,
        "located": located,
        "total": located + unlocated,
        "niches": niches,
    }


def territory_prospects(db, region, list_id, search, niche, call_filter, stage, after):
    sql, params = _territory_base(list_id, search, niche, region)
    call_predicate = {"called": "called=1", "uncalled": "called=0"}.get(call_filter, "1=1")
    rows = [dict(row) for row in db.execute(
        sql + f"""
        SELECT page.*,
          (SELECT e.value FROM prospect_events e WHERE e.prospect_id=page.id AND e.kind='call'
           ORDER BY e.created DESC, e.id DESC LIMIT 1) AS last_outcome
        FROM (
          SELECT id, name, company, stage, called, city, niche FROM base
          WHERE {call_predicate} AND (?='' OR stage=?) AND id>?
          ORDER BY id LIMIT ?
        ) page ORDER BY page.id
        """,
        (*params, stage, stage, after, PAGE_SIZE + 1),
    )]
    total = db.execute(
        sql + f"SELECT COUNT(*) AS total FROM base WHERE {call_predicate} AND (?='' OR stage=?)",
        (*params, stage, stage),
    ).fetchone()["total"]
    page = rows[:PAGE_SIZE]
    add_identity_labels(db, page)
    add_contact_methods(db, page)
    return {
        "region": region,
        "name": region_name(region),
        "total": total,
        "records": page,
        "next": rows[PAGE_SIZE - 1]["id"] if len(rows) > PAGE_SIZE else None,
    }
