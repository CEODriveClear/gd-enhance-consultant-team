"""Prospect identity, current pipeline stage and engagement history."""

from collections import defaultdict

from geography import (
    city_coordinates,
    city_point,
    country_coordinates,
    country_point,
    infer_city_region,
    region_coordinates,
    region_name,
    region_point,
)
import segments
import prospect_scale as scale

STAGES = {
    "new": "New",
    "attempted": "Attempted",
    "engaged": "Engaged",
    "qualified": "Qualified",
    "booked": "Booked",
    "won": "Won",
    "lost": "Closed",
    "bad_email": "Bad email",
}
# Bad email is set only by the system (a hard bounce or refused address); people cannot pick it.
MANUAL_STAGES = {key: label for key, label in STAGES.items() if key != "bad_email"}
# The pipeline board lists only people who responded or were moved on by hand. Prospects who were
# just emailed stay in the prospect list (New / Attempted), and bounced addresses have their own tab.
BOARD_STAGES = ("engaged", "qualified", "booked", "won", "lost")
CALL_OUTCOMES = {
    "connected": "Connected",
    "voicemail": "Left voicemail",
    "no_answer": "No answer",
    "callback": "Callback requested",
    "wrong_number": "Wrong number",
}
PAGE_SIZE = 32
DIRECTORY_ORDER_WINDOW = 8192
GRAPH_PAGE_SIZE = 2500
CSV_PROFILE_FIELDS = ("title", "website", "linkedin", "email_verification", "source", "notes", "outreach_status", "owner")
PROFILE_FIELDS = (*CSV_PROFILE_FIELDS, *segments.DERIVED_FIELDS)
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
    SELECT 1 FROM prospect_channels pc JOIN contacts c ON c.id=pc.contact_id
    WHERE pc.prospect_id=p.id AND c.channel='email' AND c.bad_email=1
  ) AND NOT EXISTS (
    SELECT 1 FROM prospect_channels pc JOIN contacts c ON c.id=pc.contact_id
    WHERE pc.prospect_id=p.id AND c.channel='email' AND c.bad_email=0
  ) THEN 'bad_email'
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
COALESCE(p.deal_value_cents, 0) AS deal_value_cents,
COALESCE(p.deal_probability, 0) AS deal_probability,
COALESCE(p.expected_close, '') AS expected_close,
EXISTS(SELECT 1 FROM prospect_events e WHERE e.prospect_id=p.id AND e.kind='call') AS called,
{STAGE_SQL} AS stage
"""
CALLED_SQL = "EXISTS(SELECT 1 FROM prospect_events e WHERE e.prospect_id=p.id AND e.kind='call')"
DIRECTORY_FIELDS = {
    "name": "COALESCE(NULLIF(p.name,''),p.company)", "company": "p.company", "title": "pp.title",
    "niche": "COALESCE(NULLIF(pp.niche,''),'Unassigned')", "sub_niche": "pp.sub_niche",
    "city": "pp.city", "region": "region_label(pp.region)", "country": "country_label(pp.country)",
    "email": """(SELECT c.address FROM prospect_channels pc JOIN contacts c ON c.id=pc.contact_id
                  WHERE pc.prospect_id=p.id AND c.channel='email' ORDER BY c.suppressed,c.id LIMIT 1)""",
    "email_verification": "pp.email_verification", "outreach_status": "pp.outreach_status",
    "owner": "pp.owner", "headcount": "headcount_rank(pp.headcount)", "stage": STAGE_SQL,
}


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


def search_scope(search, *, include_location=False, indexed=False):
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
    if (indexed and len(needle) >= 3 and all(ord(char) >= 32 for char in needle)
            and (not match_phone or len(digits) >= 3)):
        def terms(value):
            trigrams = dict.fromkeys(value[i:i+3] for i in range(len(value)-2))
            return "(" + " AND ".join('"' + part.replace('"', '""') + '"' for part in trigrams) + ")"
        query = " OR ".join(map(terms, dict.fromkeys((needle, digits) if match_phone else (needle,))))
        return f"p.id IN (SELECT rowid FROM scale_search WHERE scale_search MATCH ?) AND ({clause})", (query, *params)
    return f"({clause})", params


def graph_matches(db, search, through=0):
    clause, values = search_scope(search, indexed=not through and scale.indexed_search(db))
    if through:
        clause = f"({clause}) AND p.id<=?"
        values += (through,)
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
    indexed = scale.ready(db)
    if list_id:
        if indexed:
            clauses.append("EXISTS(SELECT 1 FROM scale_contributions c WHERE c.prospect_id=p.id AND c.list_id=?)")
            params.append(list_id)
        else:
            clauses.append("""p.id IN (
                SELECT prospect_id FROM prospect_lists WHERE list_id=?
                UNION SELECT pc.prospect_id FROM list_members lm JOIN prospect_channels pc ON pc.contact_id=lm.contact_id
                WHERE lm.list_id=?
            )""")
            params.extend([list_id, list_id])
    if search:
        clause, values = search_scope(search, indexed=scale.indexed_search(db))
        clauses.append(clause)
        params.extend(values)
    scope = " WHERE " + " AND ".join(clauses) if clauses else ""
    sql = f"WITH base AS (SELECT {SUMMARY_COLUMNS} FROM prospects p {scope})"
    call_predicate = {"called": "called=1", "uncalled": "called=0"}.get(call_filter, "1=1")
    counts = (scale.stage_counts(db, list_id=list_id, called=call_filter)
              if not search and indexed else {row["stage"]: row for row in db.execute(
        sql + f" SELECT stage,COUNT(*) AS total,SUM(called) AS called FROM base WHERE {call_predicate} GROUP BY stage",
        params,
    )})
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
        """SELECT c.id,c.channel,c.address,c.opted_in,c.suppressed,c.phone,c.bad_email,c.bad_email_reason
           FROM prospect_channels pc JOIN contacts c ON c.id=pc.contact_id
           WHERE pc.prospect_id=? ORDER BY c.channel,c.id""", (prospect_id,),
    ).fetchall()
    resolved_phone = ""
    for m in methods:
        if m["channel"] == "sms" and m["address"]:
            resolved_phone = m["address"]
            break
    if not resolved_phone:
        for m in methods:
            if m["phone"]:
                resolved_phone = m["phone"]
                break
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
    tasks = [dict(t) for t in db.execute(
        """SELECT id, kind, title, note, due_at, completed_at FROM tasks
           WHERE prospect_id=? ORDER BY (completed_at IS NOT NULL), due_at ASC LIMIT 12""",
        (prospect_id,),
    ).fetchall()]
    return {
        **record,
        **place,
        "phone": resolved_phone,
        "region_name": region_name(place.get("region", "")),
        "last_call": dict(last_call) if last_call else None,
        "channels": [dict(x) for x in methods],
        "lists": [x["name"] for x in lists],
        "activity": [dict(x) for x in activity],
        "tasks": tasks,
    }


def _scope(list_id, search, niche, *, indexed=False, indexed_membership=False):
    clauses, params = [], []
    if list_id and indexed_membership:
        clauses.append("EXISTS(SELECT 1 FROM scale_contributions c WHERE c.prospect_id=p.id AND c.list_id=?)")
        params.append(list_id)
    elif list_id:
        clauses.append("""p.id IN (
            SELECT prospect_id FROM prospect_lists WHERE list_id=?
            UNION SELECT pc.prospect_id FROM list_members lm JOIN prospect_channels pc ON pc.contact_id=lm.contact_id
            WHERE lm.list_id=?
        )""")
        params.extend([list_id, list_id])
    if search:
        clause, values = search_scope(search, include_location=True, indexed=indexed)
        clauses.append(clause)
        params.extend(values)
    if niche:
        clauses.append("lower(COALESCE(pp.niche,''))=lower(?)")
        params.append(niche)
    return clauses, params


def criteria_scope(criteria, *, include_stage=True, indexed=False, indexed_membership=False):
    clauses, params = _scope(criteria["list_id"], criteria["q"], "", indexed=indexed, indexed_membership=indexed_membership)
    call_filter = criteria["called"]
    if call_filter:
        clauses.append(CALLED_SQL if call_filter == "called" else "NOT " + CALLED_SQL)
    if include_stage and criteria["stage"]:
        clauses.append(f"{STAGE_SQL}=?")
        params.append(criteria["stage"])
    return clauses, params


def directory_options(db, criteria, keys, *, available_only=False):
    if not keys:
        return {}
    if scale.ready(db) and not criteria["q"]:
        scope = {key: criteria[key] for key in ("list_id", "called", "stage", "filters")}
        return scale.facets(db, scope, keys, available_only=available_only)
    indexed_search = bool(criteria["q"] and scale.indexed_search(db))
    clauses, args = criteria_scope(criteria, indexed=indexed_search, indexed_membership=indexed_search)
    return segments.facet_options(db, clauses, args, criteria["filters"], keys, available_only=available_only)


def directory(db, criteria, sort, direction, offset, *, grouped=False, group=None, cursor=None, facet_keys=segments.FACETS):
    indexed = scale.ready(db)
    search_index = bool(criteria["q"] and scale.indexed_search(db))
    clauses, params = criteria_scope(criteria, include_stage=False, indexed=search_index, indexed_membership=indexed)
    rollup = {k: criteria[k] for k in ("list_id", "called", "stage", "filters")} if indexed and not criteria["q"] else None
    filters = criteria["filters"]
    filter_where, filter_params = segments.predicates(filters)
    scoped = clauses + filter_where
    values = params + filter_params
    branches, options = [], {}
    if group is None:
        stage_rows = () if rollup is not None else db.execute(
            f"SELECT {STAGE_SQL} AS stage,COUNT(*) AS total,COALESCE(SUM({CALLED_SQL}),0) AS called "
            + segments.PROSPECT_SOURCE + segments.where(scoped) + " GROUP BY 1", values,
        )
        branch_counts = (scale.stage_counts(db, **{**rollup, "stage": ""}) if rollup is not None else
                         {row["stage"]: row for row in stage_rows})
        branches = [{"id": key, "label": label, "total": branch_counts[key]["total"] if key in branch_counts else 0,
                     "called": branch_counts[key]["called"] if key in branch_counts else 0} for key, label in STAGES.items()]
        options = directory_options(db, criteria, facet_keys)
    if criteria["stage"]:
        scoped.append(f"{STAGE_SQL}=?")
        values.append(criteria["stage"])
    if group is not None:
        scoped.append(f"{segments.expression('niche')}=?")
        values.append(group)
    source = segments.PROSPECT_SOURCE + segments.where(scoped)
    if group is None:
        matched = sum(row["total"] for stage, row in branch_counts.items()
                      if not criteria["stage"] or stage == criteria["stage"])
    elif rollup is None:
        matched = db.execute(f"SELECT COUNT(*) {source}", values).fetchone()[0]
    elif "niche" not in filters or group in filters["niche"]:
        matched = scale.total(db, **{**rollup, "filters": {**filters, "niche": [group]}})
    else:
        matched = 0

    groups = []
    records, next_page, next_cursor = [], None, None
    if matched and grouped and group is None:
        group_rows = scale.niche_counts(db, **rollup) if rollup is not None else db.execute(
            f"""SELECT {segments.expression('niche')} AS value, MIN(NULLIF(pp.niche,'')) AS label,COUNT(*) AS total
                {source} GROUP BY 1 ORDER BY total DESC, COALESCE(label,'Unassigned') COLLATE NOCASE, value""", values)
        groups = [
            {"value": row["value"], "label": segments.option_label("niche", row["value"], row["label"]),
             "count": row["total"]}
            for row in group_rows
        ]
    elif matched:
        use_order = indexed and not criteria["q"] and sort in {"default", "name"}
        list_id = criteria["list_id"]
        window_scope = None
        if list_id and use_order and direction == "ASC" and (not offset or cursor):
            # The rollup records both direct and channel-linked memberships.
            membership = "EXISTS(SELECT 1 FROM scale_contributions c WHERE c.prospect_id=d.id AND c.list_id=?)"
            list_param_count = 1 if indexed else 2
            window_scope = (segments.where([membership, *scoped[1:]]), [list_id, *values[list_param_count:]])
        records, next_page, next_cursor = directory_page(
            db, source, values, sort, direction, offset, cursor=cursor, use_order=use_order,
            list_scoped=bool(list_id), window_scope=window_scope, matched=matched,
        )
    total = sum(branch["total"] for branch in branches)
    return {"records": records, "next": next_page, "total": total, "matched": matched, "stages": branches,
            "called": sum(branch["called"] for branch in branches),
            "options": options, "groups": groups, **({"cursor": next_cursor} if next_cursor else {})}


def directory_page(db, source, values, sort, direction, offset, *, cursor=None, use_order=False,
                   list_scoped=False, window_scope=None, matched=0):
    db.create_function("region_label", 1, lambda code: region_name(code) or "No state", deterministic=True)
    db.create_function("country_label", 1, lambda code: segments.COUNTRIES.get(code, "Unassigned"), deterministic=True)
    bands = {value: index for index, value in enumerate(segments.DEFAULT_VALUES["headcount"])}
    db.create_function("headcount_rank", 1, lambda value: bands.get(value, len(bands)), deterministic=True)
    keys = ("niche", "region", "name") if sort == "default" else (sort, "name")
    order = ", ".join(f"{DIRECTORY_FIELDS[key]} COLLATE NOCASE {direction}" for key in dict.fromkeys(keys))
    sort_columns = ("d.niche", "d.region", "d.name") if sort == "default" else ("d.name",)
    cursor_columns = ""
    seek = bool(cursor and use_order and direction == "ASC" and len(cursor) == len(sort_columns) + 1)
    seek_clause = ""
    if use_order:
        index = "scale_default_order" if sort == "default" else "scale_name_order"
        # Selective lists can start from membership instead of scanning the global order.
        ordered_source = f"FROM scale_directory d INDEXED BY {index} CROSS JOIN prospects p ON p.id=d.id"
        source = source.replace("FROM prospects p", "FROM prospects p JOIN scale_directory d ON d.id=p.id"
                                if list_scoped else ordered_source)
        order = ", ".join(f"{col} {direction}" for col in sort_columns)
        cursor_columns = "," + ", ".join(f"{col} AS _sort_{i}" for i, col in enumerate(sort_columns))
        if seek:
            seek_clause = f"({', '.join((*sort_columns, 'd.id'))}) > ({','.join('?' for _ in cursor)})"
            source += (" AND " if " WHERE " in source else " WHERE ") + seek_clause
            values += cursor
    fields = ("title", "niche", "niche_slug", "sub_niche", "city", "region", "country", "location",
              "email_verification", "outreach_status", "owner", "headcount")
    columns = ",".join(f"COALESCE(pp.{key},'') AS {key}" for key in fields)
    select = f"SELECT {SUMMARY_COLUMNS},{columns}{cursor_columns}"
    sorted_by = f"ORDER BY {order},{'d.id' if use_order else 'p.id'}"
    rows = []
    if offset and not seek:
        window_scope = None
    page_minimum = min(PAGE_SIZE + 1, matched) if not offset and not seek else PAGE_SIZE + 1
    if window_scope:
        where, args = window_scope
        window = (f"SELECT d.* FROM scale_directory d INDEXED BY {index}"
                  + (" WHERE " + seek_clause if seek else "") + f" {sorted_by} LIMIT ?")
        candidate_source = segments.PROSPECT_SOURCE.replace("FROM prospects p", f"FROM ({window}) d CROSS JOIN prospects p ON p.id=d.id")
        rows = db.execute(f"{select} {candidate_source}{where} {sorted_by} LIMIT ?",
                          (*(cursor if seek else ()), DIRECTORY_ORDER_WINDOW, *args, PAGE_SIZE + 1)).fetchall()
    if not window_scope or len(rows) < page_minimum:
        rows = db.execute(f"{select} {source} {sorted_by} LIMIT ? OFFSET ?",
                          (*values, PAGE_SIZE + 1, 0 if seek else offset)).fetchall()
    rows = [dict(row) for row in rows]
    page = rows[:PAGE_SIZE]
    add_identity_labels(db, page)
    add_contact_methods(db, page)
    for row in page:
        row["region_name"] = region_name(row["region"])
    more = len(rows) > PAGE_SIZE
    next_cursor = None
    if use_order:
        if more and direction == "ASC":
            next_cursor = [*(page[-1][f"_sort_{i}"] for i in range(len(sort_columns))), page[-1]["id"]]
        for row in page:
            for i in range(len(sort_columns)):
                row.pop(f"_sort_{i}")
    return page, offset + PAGE_SIZE if more else None, next_cursor


def _territory_base(list_id, search, niche, region="", niche_slug="", *, indexed=False, indexed_membership=False):
    clauses, params = _scope(list_id, search, niche, indexed=indexed, indexed_membership=indexed_membership)
    if niche_slug:
        clauses.append("pp.niche_slug=?")
        params.append(niche_slug)
    if region:
        clauses.append("pp.region=?")
        params.append(region)
    scope = " WHERE " + " AND ".join(clauses) if clauses else ""
    sql = f"""WITH base AS (
        SELECT {SUMMARY_COLUMNS},
               COALESCE(pp.region,'') AS region,
               COALESCE(pp.country,'') AS country,
               COALESCE(pp.city,'') AS city,
               COALESCE(pp.niche,'') AS niche
        FROM prospects p
        LEFT JOIN prospect_profiles pp ON pp.prospect_id=p.id
        {scope}
    )"""
    return sql, params


def _city_label_rank(name):
    """Prefer mixed-case, unabbreviated city labels when merging variants."""
    has_upper = any(ch.isupper() for ch in name)
    has_lower = any(ch.islower() for ch in name)
    return 2 if (has_upper and has_lower) else 1 if has_upper else 0


def _build_territory_result(grouped, city_rows, niches):
    regions = {}
    unlocated = 0
    country_unlocated = defaultdict(int)
    for row in grouped:
        reg = row["region"]
        if not reg:
            unlocated += row["total"]
            country = row["country"]
            if country:
                country_unlocated[country] += row["total"]
            continue
        bucket = regions.setdefault(reg, {
            "id": reg, "name": region_name(reg),
            "country": reg.split("-", 1)[0],
            "total": 0, "called": 0, "stages": {key: 0 for key in STAGES},
        })
        bucket["total"] += row["total"]
        bucket["called"] += row["called"]
        if row["stage"] in bucket["stages"]:
            bucket["stages"][row["stage"]] += row["total"]

    merged_cities = {}
    region_city_plotted = defaultdict(int)
    for row in city_rows:
        raw_region = row["region"]
        raw_country = row["country"]
        raw_city = row["city"]
        count = row["total"]
        if not count:
            continue
        target_region = raw_region or infer_city_region(raw_city, raw_country)
        if not target_region:
            continue
        coordinates = city_coordinates(target_region, raw_city)
        if not coordinates:
            continue
        key = (target_region, coordinates[0], coordinates[1])
        label_score = (_city_label_rank(raw_city), count, int("." not in raw_city), len(raw_city), raw_city)
        existing = merged_cities.get(key)
        if existing is None:
            merged_cities[key] = [count, label_score, raw_city]
        else:
            existing[0] += count
            if label_score > existing[1]:
                existing[1] = label_score
                existing[2] = raw_city
        if raw_region:
            region_city_plotted[raw_region] += count
        elif raw_country and raw_country in country_unlocated:
            country_unlocated[raw_country] = max(0, country_unlocated[raw_country] - count)

    cities = []
    for (reg, lon, lat), (total, _, label) in merged_cities.items():
        point = city_point(reg, label, (lon, lat))
        cities.append({
            "region": reg, "city": label, "total": total,
            "x": point[0] if point else None, "y": point[1] if point else None,
            "lon": lon, "lat": lat,
        })

    # Plot any prospects in a known state/province whose city was blank or not in the gazetteer.
    for reg, bucket in regions.items():
        remainder = bucket["total"] - region_city_plotted.get(reg, 0)
        if remainder <= 0:
            continue
        coordinates = region_coordinates(reg)
        if not coordinates:
            continue
        point = region_point(reg)
        rname = bucket["name"] or reg
        label = f"{rname} (other areas)" if region_city_plotted.get(reg, 0) > 0 else rname
        cities.append({
            "region": reg, "city": label, "total": remainder,
            "x": point[0] if point else None, "y": point[1] if point else None,
            "lon": coordinates[0], "lat": coordinates[1],
            "scope": "region",
        })

    # Plot any prospects with a known country (US/CA) but no state/province.
    country_labels = {
        "US": "United States (state unspecified)",
        "CA": "Canada (province unspecified)",
    }
    for country, remaining in country_unlocated.items():
        if remaining <= 0:
            continue
        coordinates = country_coordinates(country)
        if not coordinates:
            continue
        point = country_point(country)
        cities.append({
            "region": "", "city": country_labels.get(country, country), "total": remaining,
            "x": point[0] if point else None, "y": point[1] if point else None,
            "lon": coordinates[0], "lat": coordinates[1],
            "scope": "country",
            "country": country,
        })

    cities.sort(key=lambda item: (-item["total"], item.get("scope", ""), item["city"].casefold(), item["region"]))
    located = sum(item["total"] for item in regions.values())
    plotted = sum(item["total"] for item in cities if item["lon"] is not None and item["lat"] is not None)
    return {
        "regions": list(regions.values()),
        "cities": cities,
        "unlocated": unlocated,
        "located": located,
        "plotted": plotted,
        "total": located + unlocated,
        "niches": niches,
    }


def _territory_rollup(db, list_id, niche, call_filter, stage, niche_slug, include_options):
    chosen = {"niche": [niche_slug]} if niche_slug else {}
    criteria = {"list_id": list_id, "called": call_filter, "stage": stage, "filters": chosen}
    selected, args = scale.scope(**criteria, niche=niche)
    grouped = db.execute(
        f"""SELECT d.region,d.country,s.stage,SUM(s.total) AS total,SUM(s.total*s.called) AS called
            {selected} GROUP BY d.region,d.country,s.stage""", args).fetchall()
    city_rows = db.execute(
        f"""SELECT d.region,d.country,d.city,SUM(s.total) AS total {selected}
            AND d.city!='' GROUP BY d.region,d.country,d.city""", args)
    result = _build_territory_result(grouped, city_rows, scale.top_niches(db, 60))
    if include_options:
        result["options"] = scale.facets(db, criteria, ("niche", "region"))
    return result


def territory(db, list_id, search, niche, call_filter, stage, niche_slug="", include_options=False):
    chosen = {"niche": [niche_slug]} if niche_slug else {}
    criteria = {"list_id": list_id, "called": call_filter, "stage": stage, "filters": chosen}
    rollup = scale.ready(db) and not search
    if rollup:
        cache_key = (list_id, niche.lower(), call_filter, stage, niche_slug, include_options)
        return scale.cached(
            db, "territory", cache_key,
            lambda: _territory_rollup(db, list_id, niche, call_filter, stage, niche_slug, include_options),
            copy_result=False,
        )
    sql, params = _territory_base(
        list_id, search, niche, niche_slug=niche_slug,
        indexed=scale.indexed_search(db), indexed_membership=scale.ready(db),
    )
    call_predicate = {"called": "called=1", "uncalled": "called=0"}.get(call_filter, "1=1")
    filtered = f"{call_predicate} AND (?='' OR stage=?)"
    grouped = db.execute(
        sql + f""" SELECT region,country,stage,COUNT(*) AS total,COALESCE(SUM(called),0) AS called
                   FROM base WHERE {filtered} GROUP BY region,country,stage""",
        (*params, stage, stage)).fetchall()
    city_rows = db.execute(
        sql + f""" SELECT region,country,city,COUNT(*) AS total FROM base
                   WHERE city!='' AND {filtered} GROUP BY region,country,city""", (*params, stage, stage))
    if scale.ready(db):
        niches = scale.top_niches(db, 60)
    else:
        niches = [row["niche"] for row in db.execute(
            "SELECT niche FROM prospect_profiles WHERE niche!='' GROUP BY niche ORDER BY COUNT(*) DESC,niche LIMIT 60")]
    result = _build_territory_result(grouped, city_rows, niches)
    if include_options:
        clauses, args = criteria_scope({**criteria, "q": search}, indexed=scale.indexed_search(db),
                                       indexed_membership=scale.ready(db))
        result["options"] = segments.facet_options(db, clauses, args, chosen, ("niche", "region"))
    return result


def territory_prospects(db, region, list_id, search, niche, call_filter, stage, after, niche_slug=""):
    sql, params = _territory_base(
        list_id, search, niche, region, niche_slug,
        indexed=scale.indexed_search(db), indexed_membership=scale.ready(db),
    )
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
    total = (scale.total(db, list_id=list_id, called=call_filter, stage=stage,
                         filters={"niche": [niche_slug]} if niche_slug else None, region=region, niche=niche) if scale.ready(db) and not search else db.execute(
        sql + f"SELECT COUNT(*) AS total FROM base WHERE {call_predicate} AND (?='' OR stage=?)",
        (*params, stage, stage),
    ).fetchone()["total"])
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


def board(db, criteria, limit_per_stage=40):
    """Return Kanban board columns grouped by stage with deal totals and quick-call metadata."""
    clauses, params = criteria_scope(
        criteria, include_stage=False,
        indexed=scale.indexed_search(db),
        indexed_membership=scale.ready(db),
    )
    where_sql = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    summary_rows = db.execute(
        f"""SELECT {STAGE_SQL} AS stage,
                   COUNT(*) AS total,
                   COALESCE(SUM(p.deal_value_cents), 0) AS value_cents,
                   COALESCE(SUM((p.deal_value_cents * CASE WHEN p.deal_probability>0 THEN p.deal_probability ELSE 25 END) / 100), 0) AS weighted_cents
            FROM prospects p LEFT JOIN prospect_profiles pp ON pp.prospect_id=p.id
            {where_sql}
            GROUP BY stage""",
        params,
    ).fetchall()
    by_stage = {r["stage"]: dict(r) for r in summary_rows}
    columns = []
    for stage_key in BOARD_STAGES:
        stage_label = STAGES[stage_key]
        st_clauses = [*clauses, f"({STAGE_SQL})=?"]
        st_where = " WHERE " + " AND ".join(st_clauses)
        card_rows = [dict(r) for r in db.execute(
            f"""SELECT p.id, p.name, p.company, p.stage AS override,
                       COALESCE(p.deal_value_cents,0) AS deal_value_cents,
                       COALESCE(p.deal_probability,0) AS deal_probability,
                       COALESCE(p.expected_close,'') AS expected_close,
                       {CALLED_SQL} AS called,
                       {STAGE_SQL} AS stage,
                       COALESCE(pp.niche,'') AS niche,
                       COALESCE(pp.city,'') AS city,
                       COALESCE(pp.region,'') AS region,
                       COALESCE(pp.owner,'') AS owner,
                       COALESCE(pp.title,'') AS title,
                       COALESCE(
                           (SELECT c.address FROM prospect_channels pc JOIN contacts c ON c.id=pc.contact_id
                            WHERE pc.prospect_id=p.id AND c.channel='sms' ORDER BY c.suppressed,c.id LIMIT 1),
                           (SELECT c.phone FROM prospect_channels pc JOIN contacts c ON c.id=pc.contact_id
                            WHERE pc.prospect_id=p.id AND c.phone!='' ORDER BY c.id LIMIT 1),
                           ''
                       ) AS phone
                FROM prospects p LEFT JOIN prospect_profiles pp ON pp.prospect_id=p.id
                {st_where}
                ORDER BY p.deal_value_cents DESC, p.id DESC
                LIMIT ?""",
            (*params, stage_key, limit_per_stage),
        ).fetchall()]
        add_identity_labels(db, card_rows)
        add_contact_methods(db, card_rows)
        for card in card_rows:
            card["region_name"] = region_name(card["region"])
        info = by_stage.get(stage_key, {"total": 0, "value_cents": 0, "weighted_cents": 0})
        columns.append({
            "id": stage_key,
            "label": stage_label,
            "total": int(info["total"] or 0),
            "value_cents": int(info["value_cents"] or 0),
            "weighted_cents": int(info["weighted_cents"] or 0),
            "cards": card_rows,
        })
    return {
        "columns": columns,
        "total": sum(c["total"] for c in columns),
        "pipeline_cents": sum(c["value_cents"] for c in columns if c["id"] not in ("won", "lost")),
        "weighted_cents": sum(c["weighted_cents"] for c in columns if c["id"] not in ("won", "lost")),
        "won_cents": next((c["value_cents"] for c in columns if c["id"] == "won"), 0),
    }
