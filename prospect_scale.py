"""SQLite read models maintained in the same transaction as CRM writes.

The source tables remain authoritative. An upgrade fills these models in
bounded batches. Until the checkpoint reaches the end, readers use the source
queries. Reprocessing a batch replaces its contribution rather than counting it
again.
"""
from collections import OrderedDict
from contextlib import nullcontext
import copy
import sqlite3
import threading
import time

from geography import backfill_places, region_name
import segments

_CACHE_LOCK = threading.Lock()
_CACHE = OrderedDict()
_CACHE_LIMIT = 128


DIMENSIONS = ("region", "city", "country", "niche_slug", "niche", "sub_niche",
              "email_verification", "outreach_status", "owner", "headcount")
METRICS = ("total", "email_total", "email", "email_out", "sms_total", "sms", "sms_out")
KEYS = ("list_id", "dimension", "stage", "called")
FACT = ", ".join((*KEYS, *METRICS))
DIMENSION_SQL = ", ".join(DIMENSIONS)
METRIC_SQL = ", ".join(f"{key} INTEGER NOT NULL" for key in METRICS)
KEY_SQL = "list_id INTEGER NOT NULL, dimension INTEGER NOT NULL, stage TEXT NOT NULL, called INTEGER NOT NULL"

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS scale_checkpoint (
    id INTEGER PRIMARY KEY CHECK(id=1),
    last_prospect INTEGER NOT NULL DEFAULT 0,
    through_prospect INTEGER NOT NULL,
    last_contact INTEGER NOT NULL DEFAULT 0,
    through_contact INTEGER NOT NULL,
    ready INTEGER NOT NULL,
    bulk INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS scale_dirty (prospect_id INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS scale_dimensions (
    id INTEGER PRIMARY KEY,
    {", ".join(f"{key} TEXT NOT NULL" for key in DIMENSIONS)},
    UNIQUE({DIMENSION_SQL})
);
CREATE TABLE IF NOT EXISTS scale_contributions (
    prospect_id INTEGER NOT NULL, {KEY_SQL}, {METRIC_SQL},
    PRIMARY KEY(prospect_id,list_id)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS scale_totals (
    {KEY_SQL}, {METRIC_SQL},
    PRIMARY KEY({", ".join(KEYS)})
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS scale_directory (
    id INTEGER PRIMARY KEY,
    niche TEXT NOT NULL COLLATE NOCASE,
    region TEXT NOT NULL COLLATE NOCASE,
    name TEXT NOT NULL COLLATE NOCASE
);
CREATE INDEX IF NOT EXISTS scale_default_order ON scale_directory(niche,region,name);
CREATE INDEX IF NOT EXISTS scale_name_order ON scale_directory(name);
CREATE TABLE IF NOT EXISTS scale_eligible (
    id INTEGER PRIMARY KEY, channel TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS scale_eligible_channel ON scale_eligible(channel);
CREATE TABLE IF NOT EXISTS scale_revision (
    id INTEGER PRIMARY KEY CHECK(id=1),
    rev INTEGER NOT NULL DEFAULT 0
);
INSERT OR IGNORE INTO scale_revision(id,rev) VALUES (1,0);
CREATE INDEX IF NOT EXISTS scale_totals_stage_cov ON scale_totals(list_id,stage,called,total);
CREATE INDEX IF NOT EXISTS scale_dim_niche ON scale_dimensions(niche_slug,id);
CREATE INDEX IF NOT EXISTS scale_dim_sub_niche ON scale_dimensions(sub_niche,id);
CREATE INDEX IF NOT EXISTS scale_dim_country ON scale_dimensions(country,id);
CREATE INDEX IF NOT EXISTS scale_dim_verification ON scale_dimensions(email_verification,id);
CREATE INDEX IF NOT EXISTS scale_dim_outreach ON scale_dimensions(outreach_status,id);
CREATE INDEX IF NOT EXISTS scale_dim_owner ON scale_dimensions(owner,id);
CREATE INDEX IF NOT EXISTS scale_dim_headcount ON scale_dimensions(headcount,id);
INSERT OR IGNORE INTO scale_checkpoint(id,through_prospect,through_contact,ready)
SELECT 1,p,c,p=0 AND c=0 FROM (
    SELECT COALESCE((SELECT MAX(id) FROM prospects),0) AS p,
           COALESCE((SELECT MAX(id) FROM contacts),0) AS c
);
"""


def dirty(select):
    return f"INSERT INTO scale_dirty(prospect_id) SELECT * FROM ({select}) WHERE 1 ON CONFLICT(prospect_id) DO NOTHING;"


def for_contact(value):
    return f"SELECT COALESCE((SELECT prospect_id FROM prospect_channels WHERE contact_id={value}),-{value})"


def trigger(name, table, event, content, condition=""):
    enabled = "(SELECT bulk FROM scale_checkpoint WHERE id=1)=0"
    if condition:
        enabled += " AND (" + condition.removeprefix("WHEN ") + ")"
    return f"CREATE TRIGGER IF NOT EXISTS scale_{name} AFTER {event} ON {table} WHEN {enabled} BEGIN {content} END;"


def triggers():
    statements = []
    for table, key, watched in (
        ("prospects", "id", "name,company,stage"),
        ("prospect_profiles", "prospect_id", ""),
        ("prospect_lists", "prospect_id", ""),
        ("prospect_events", "prospect_id", "prospect_id,kind,value"),
    ):
        for action, row in (("INSERT", "NEW"), ("UPDATE", "NEW"), ("DELETE", "OLD")):
            event = f"{action} OF {watched}" if watched and action == "UPDATE" else action
            select = f"SELECT {row}.{key}"
            if action == "UPDATE" and key != "id":
                select += f" UNION SELECT OLD.{key}"
            statements.append(trigger(f"{table}_{action}", table, event, dirty(select)))
    for table, watched in (
        ("list_members", ""),
        ("messages", "contact_id,kind,status,detail"),
        ("slots", "contact_id,booked"),
    ):
        for action, row in (("INSERT", "NEW"), ("UPDATE", "NEW"), ("DELETE", "OLD")):
            event = f"{action} OF {watched}" if watched and action == "UPDATE" else action
            statements.append(trigger(f"{table}_{action}", table, event,
                                      dirty(for_contact(f"{row}.contact_id") + f" WHERE {row}.contact_id IS NOT NULL") +
                                      (dirty(for_contact("OLD.contact_id") + " WHERE OLD.contact_id IS NOT NULL")
                                       if action == "UPDATE" else "")))
    for action, row in (("INSERT", "NEW"), ("UPDATE", "NEW"), ("DELETE", "OLD")):
        select = f"SELECT {row}.prospect_id UNION ALL SELECT -{row}.contact_id"
        if action == "UPDATE":
            select += " UNION ALL SELECT OLD.prospect_id UNION ALL SELECT -OLD.contact_id"
        statements.append(trigger(f"channels_{action}", "prospect_channels", action, dirty(select)))
    eligible = """INSERT INTO scale_eligible(id,channel)
                  SELECT NEW.id,NEW.channel WHERE NEW.opted_in=1 AND NEW.suppressed=0
                  ON CONFLICT(id) DO UPDATE SET channel=excluded.channel;"""
    statements.extend((
        trigger("consent_insert", "contacts", "INSERT", eligible),
        trigger("consent_update", "contacts", "UPDATE OF opted_in,suppressed,channel,name,address",
                "DELETE FROM scale_eligible WHERE id=OLD.id;" + eligible + dirty(for_contact("NEW.id")),
                """WHEN NEW.opted_in IS NOT OLD.opted_in OR NEW.suppressed IS NOT OLD.suppressed
                   OR NEW.channel IS NOT OLD.channel OR NEW.name IS NOT OLD.name OR NEW.address IS NOT OLD.address"""),
        trigger("consent_delete", "contacts", "DELETE",
                "DELETE FROM scale_eligible WHERE id=OLD.id;" + dirty(for_contact("OLD.id"))),
    ))
    return "\n".join(statements)


def install(db):
    db.executescript("BEGIN IMMEDIATE;\n" + SCHEMA + triggers() + "\nCOMMIT;")
    storage = ",content='',contentless_delete=1" if sqlite3.sqlite_version_info >= (3, 43, 0) else ""
    try:
        db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS scale_search USING fts5("
                   "body,places,tokenize='trigram case_sensitive 1',detail='none'" + storage + ")")
    except sqlite3.OperationalError as error:
        if "no such tokenizer" not in str(error) and "no such module" not in str(error):
            raise


def ready(db):
    try:
        return bool(db.execute("SELECT ready FROM scale_checkpoint WHERE id=1").fetchone()[0])
    except sqlite3.OperationalError as error:
        if "no such table: scale_checkpoint" not in str(error):
            raise
        return False


def indexed_search(db):
    return ready(db) and db.execute(
        "SELECT 1 FROM sqlite_schema WHERE name='scale_search' AND type='table'"
    ).fetchone() is not None


def flush(db):
    if db.execute("SELECT 1 FROM scale_dirty LIMIT 1").fetchone() is None:
        return
    import prospects

    backfill_places(db, dirty_only=True)
    db.create_function("scale_region_label", 1, lambda value: region_name(value) or "No state", deterministic=True)
    values = ", ".join(f"COALESCE(pp.{key},'')" for key in DIMENSIONS)
    calls, activity = db.execute("""
        SELECT EXISTS(SELECT 1 FROM prospect_events WHERE kind='call'),
               EXISTS(SELECT 1 FROM messages WHERE status='accepted' OR kind='inbound')
               OR EXISTS(SELECT 1 FROM slots WHERE booked IS NOT NULL)
               OR EXISTS(SELECT 1 FROM contacts WHERE bad_email=1)
    """).fetchone()
    stage_sql = prospects.STAGE_SQL if calls or activity else "COALESCE(p.stage,'new')"
    called_sql = prospects.CALLED_SQL if calls else "0"
    relation = """FROM scale_dirty dirty CROSS JOIN prospects p ON p.id=dirty.prospect_id
                  LEFT JOIN prospect_profiles pp ON pp.prospect_id=p.id"""
    db.execute(f"INSERT OR IGNORE INTO scale_dimensions({DIMENSION_SQL}) SELECT DISTINCT {values} {relation}")
    db.execute(f"""
        CREATE TEMP TABLE scale_touched AS
        SELECT p.id, dim.id AS dimension, {stage_sql} AS stage, {called_sql} AS called,
               COALESCE(NULLIF(p.name,''),p.company) AS display,
               COALESCE(NULLIF(pp.niche,''),'Unassigned') AS niche,
               scale_region_label(pp.region) AS region,
               lower(p.name || char(1) || p.company) AS body,
               lower(COALESCE(pp.city,'') || char(1) || COALESCE(pp.location,'')) AS places
        {relation}
        JOIN scale_dimensions dim ON ({", ".join("dim." + key for key in DIMENSIONS)})=({values})
    """)
    db.execute("""
        CREATE TEMP TABLE scale_channels AS
        SELECT pc.prospect_id,c.id,c.channel,c.opted_in,c.suppressed
        FROM scale_touched t CROSS JOIN prospect_channels pc ON pc.prospect_id=t.id
        CROSS JOIN contacts c ON c.id=pc.contact_id
    """)
    db.execute("""
        CREATE TEMP TABLE scale_new AS
        WITH membership(prospect_id,list_id,channel,opted_in,suppressed) AS (
            SELECT id,0,'',0,0 FROM scale_touched
            UNION ALL SELECT prospect_id,0,channel,opted_in,suppressed FROM scale_channels
            UNION ALL SELECT c.prospect_id,lm.list_id,c.channel,c.opted_in,c.suppressed
                      FROM scale_channels c CROSS JOIN list_members lm ON lm.contact_id=c.id
            UNION ALL SELECT pl.prospect_id,pl.list_id,'',0,0
                      FROM scale_touched t CROSS JOIN prospect_lists pl ON pl.prospect_id=t.id
        ), counts AS (
            SELECT prospect_id,list_id,COUNT(*) FILTER (WHERE channel='email') AS email_total,
                COUNT(*) FILTER (WHERE channel='email' AND opted_in=1 AND suppressed=0) AS email,
                COUNT(*) FILTER (WHERE channel='email' AND suppressed!=0) AS email_out,
                COUNT(*) FILTER (WHERE channel='sms') AS sms_total,
                COUNT(*) FILTER (WHERE channel='sms' AND opted_in=1 AND suppressed=0) AS sms,
                COUNT(*) FILTER (WHERE channel='sms' AND suppressed!=0) AS sms_out
            FROM membership GROUP BY prospect_id,list_id
        )
        SELECT t.id AS prospect_id,c.list_id,t.dimension,t.stage,t.called,1 AS total,
               c.email_total,c.email,c.email_out,c.sms_total,c.sms,c.sms_out
        FROM counts c JOIN scale_touched t ON t.id=c.prospect_id
        UNION ALL
        SELECT d.prospect_id,lm.list_id,0,'new',0,0,
               c.channel='email',c.channel='email' AND c.opted_in=1 AND c.suppressed=0,c.channel='email' AND c.suppressed!=0,
               c.channel='sms',c.channel='sms' AND c.opted_in=1 AND c.suppressed=0,c.channel='sms' AND c.suppressed!=0
        FROM scale_dirty d CROSS JOIN contacts c ON c.id=-d.prospect_id
        CROSS JOIN list_members lm ON lm.contact_id=c.id
        WHERE d.prospect_id<0 AND NOT EXISTS(SELECT 1 FROM prospect_channels pc WHERE pc.contact_id=c.id)
    """)
    key_sql = ", ".join(KEYS)
    sums = ", ".join(f"SUM({x}) AS {x}" for x in METRICS)
    negative = ", ".join(f"-c.{x}" for x in METRICS)
    update = ", ".join(f"{x}=scale_totals.{x}+excluded.{x}" for x in METRICS)
    db.execute(f"""
        INSERT INTO scale_totals({FACT})
        SELECT {key_sql}, {sums}
        FROM (
            SELECT {FACT} FROM scale_new
            UNION ALL
            SELECT {", ".join("c." + key for key in KEYS)}, {negative}
            FROM scale_dirty d CROSS JOIN scale_contributions c ON c.prospect_id=d.prospect_id
        ) GROUP BY {key_sql}
        HAVING {" OR ".join(f"SUM({key})!=0" for key in METRICS)}
        ON CONFLICT({key_sql}) DO UPDATE SET {update}
    """)
    db.execute("DELETE FROM scale_totals WHERE total=0 AND email_total=0 AND sms_total=0")
    db.execute("DELETE FROM scale_contributions WHERE prospect_id IN (SELECT prospect_id FROM scale_dirty)")
    db.execute(f"INSERT INTO scale_contributions(prospect_id,{FACT}) SELECT prospect_id,{FACT} FROM scale_new")

    db.execute("DELETE FROM scale_directory WHERE id IN (SELECT prospect_id FROM scale_dirty) AND id NOT IN (SELECT id FROM scale_touched)")
    db.execute("""INSERT INTO scale_directory(id,niche,region,name) SELECT id,niche,region,display FROM scale_touched WHERE 1
                  ON CONFLICT(id) DO UPDATE SET niche=excluded.niche,region=excluded.region,name=excluded.name
                  WHERE scale_directory.niche IS NOT excluded.niche OR scale_directory.region IS NOT excluded.region
                        OR scale_directory.name IS NOT excluded.name""")
    if db.execute("SELECT 1 FROM sqlite_schema WHERE name='scale_search'").fetchone():
        db.execute("DELETE FROM scale_search WHERE rowid IN (SELECT prospect_id FROM scale_dirty WHERE prospect_id>0)")
        db.execute("""
            INSERT INTO scale_search(rowid,body,places)
            SELECT t.id,t.body || char(1) || COALESCE(group_concat(lower(c.address || char(1) || c.name),char(1)),''),
                   t.places
            FROM scale_touched t LEFT JOIN scale_channels ch ON ch.prospect_id=t.id
            LEFT JOIN contacts c ON c.id=ch.id GROUP BY t.id
        """)
    db.execute("DELETE FROM scale_dirty")
    for table in ("scale_new", "scale_channels", "scale_touched"):
        db.execute(f"DROP TABLE {table}")
    bump_revision(db)


def bump_revision(db):
    db.execute("UPDATE scale_revision SET rev=rev+1 WHERE id=1")


def _cache_token(db):
    try:
        db_row = db.execute("PRAGMA database_list").fetchone()
        db_path = db_row[2] if db_row else ""
        if not db_path:
            return None
        row = db.execute(
            """SELECT r.rev, c.ready, EXISTS(SELECT 1 FROM scale_dirty) AS dirty
               FROM scale_revision r JOIN scale_checkpoint c ON c.id=1 WHERE r.id=1"""
        ).fetchone()
    except sqlite3.OperationalError:
        return None
    if not row or not row["ready"] or row["dirty"]:
        return None
    return (db_path, row["rev"])


def cached(db, namespace, key, loader, *, copy_result=True):
    token = _cache_token(db)
    if token is None:
        return loader()
    full_key = (token[0], token[1], namespace, key)
    with _CACHE_LOCK:
        if full_key in _CACHE:
            _CACHE.move_to_end(full_key)
            entry = _CACHE[full_key]
            return copy.deepcopy(entry) if copy_result else entry
    value = loader()
    with _CACHE_LOCK:
        _CACHE[full_key] = copy.deepcopy(value) if copy_result else value
        _CACHE.move_to_end(full_key)
        while len(_CACHE) > _CACHE_LIMIT:
            _CACHE.popitem(last=False)
    return value


def backfill_step(desk, batch=4000, *, connection=None):
    with desk.bulk_writer() if connection is None else nullcontext(connection) as db:
        if ready(db):
            return False
        with desk.write_transaction(db):
            state = db.execute("SELECT * FROM scale_checkpoint").fetchone()
            if state["ready"]:
                return False
            upper = db.execute("""SELECT MAX(id) FROM (SELECT id FROM prospects
                              WHERE id>? AND id<=? ORDER BY id LIMIT ?)""",
                               (state["last_prospect"], state["through_prospect"], batch)).fetchone()[0]
            if upper is not None:
                db.execute("""INSERT OR IGNORE INTO scale_dirty
                              SELECT id FROM prospects WHERE id>? AND id<=?""", (state["last_prospect"], upper))
                db.execute("UPDATE scale_checkpoint SET last_prospect=?", (upper,))
                return True
            upper = db.execute("""SELECT MAX(id) FROM (SELECT id FROM contacts WHERE id>? AND id<=? ORDER BY id LIMIT ?)""",
                               (state["last_contact"], state["through_contact"], batch)).fetchone()[0]
            if upper is not None:
                span = (state["last_contact"], upper)
                db.execute("""INSERT OR REPLACE INTO scale_eligible SELECT id,channel FROM contacts
                              WHERE id>? AND id<=? AND opted_in=1 AND suppressed=0""", span)
                # Older databases sometimes recorded contacts in a list before
                # prospect-channel linking existed. Link those rows in this batch.
                legacy = db.execute("""SELECT id,name FROM contacts c WHERE id>? AND id<=?
                              AND NOT EXISTS (SELECT 1 FROM prospect_channels pc WHERE pc.contact_id=c.id)
                              AND EXISTS (SELECT 1 FROM list_members lm WHERE lm.contact_id=c.id)""", span).fetchall()
                for contact in legacy:
                    prospect_id = db.execute("INSERT INTO prospects(name,created) VALUES (?,?)",
                                             (contact["name"], int(time.time()))).lastrowid
                    db.execute("INSERT INTO prospect_channels VALUES (?,?)", (contact["id"], prospect_id))
                db.execute("UPDATE scale_checkpoint SET last_contact=?", (upper,))
                return True
            db.execute("UPDATE scale_checkpoint SET ready=1")
            bump_revision(db)
    return False


def _uses_dimensions(filters=None, *, niche="", region="", exclude=None):
    if niche or region:
        return True
    return any(key != exclude for key in (filters or {}))


def scope(list_id=0, called="", stage="", filters=None, *, niche="", region="", exclude=None,
          contact_totals=False, include_orphans=False, join_dimensions=True):
    clauses, params = ["s.list_id=?"], [list_id]
    if not include_orphans:
        clauses.append("s.total>0")
    if called:
        clauses.append("s.called=?")
        params.append(int(called == "called"))
    if stage:
        clauses.append("s.stage=?")
        params.append(stage)
    needs_dim = join_dimensions or _uses_dimensions(filters, niche=niche, region=region, exclude=exclude)
    if niche:
        clauses.append("lower(d.niche)=lower(?)")
        params.append(niche)
    if region:
        clauses.append("d.region=?")
        params.append(region)
    for key, options in (filters or {}).items():
        if key == exclude:
            continue
        clauses.append("d." + segments.FACETS[key] + " IN (" + ",".join("?" for _ in options) + ")")
        params.extend(options)
    if not needs_dim:
        return "FROM scale_totals s" + segments.where(clauses), params
    join = "LEFT JOIN" if contact_totals else "JOIN"
    return f"FROM scale_totals s {join} scale_dimensions d ON d.id=s.dimension" + segments.where(clauses), params


def list_totals(db):
    def _load():
        return {
            row["list_id"]: {
                "sms_total": row["sms_total"],
                "email_total": row["email_total"],
                "sms": row["sms"],
                "email": row["email_total"] - row["email_out"],
            }
            for row in db.execute(
                """SELECT list_id, SUM(sms_total) AS sms_total, SUM(email_total) AS email_total,
                          SUM(sms) AS sms, SUM(email_out) AS email_out
                   FROM scale_totals WHERE list_id>0 GROUP BY list_id"""
            )
        }
    return cached(db, "list_totals", (), _load)


def top_niches(db, limit=60):
    def _load():
        source, args = scope()
        return [row["niche"] for row in db.execute(
            f"SELECT d.niche {source} AND d.niche!='' GROUP BY d.niche ORDER BY SUM(s.total) DESC,d.niche LIMIT ?",
            (*args, limit),
        )]
    return cached(db, "top_niches", (limit,), _load)


def stage_counts(db, **criteria):
    def _load():
        sql, params = scope(**criteria, join_dimensions=False)
        return {
            row["stage"]: {"stage": row["stage"], "total": row["total"], "called": row["called"]}
            for row in db.execute(
                "SELECT s.stage,SUM(s.total) AS total,SUM(s.total*s.called) AS called " + sql + " GROUP BY s.stage",
                params,
            )
        }
    if not criteria.get("filters") and not criteria.get("niche") and not criteria.get("region"):
        key = (criteria.get("list_id", 0), criteria.get("called", ""), criteria.get("stage", ""))
        return cached(db, "stage_counts", key, _load)
    return _load()


def audition(db, channel, args, *, include_orphans=False):
    sql, params = scope(**args, contact_totals=True, include_orphans=include_orphans, join_dimensions=False)
    if channel not in ("email", "sms"):
        raise ValueError("Unknown channel")
    return db.execute(
        f"""SELECT COALESCE(SUM(s.{channel}_total),0) AS channel_total,
                   COALESCE(SUM(s.{channel}),0) AS eligible,COALESCE(SUM(s.{channel}_out),0) AS opted_out,
                   COALESCE(SUM(s.total),0) AS prospect_total
            {sql}""", params
    ).fetchone()


def niche_counts(db, **criteria):
    sql, args = scope(**criteria)
    return db.execute(f"""SELECT d.niche_slug AS value,MIN(NULLIF(d.niche,'')) AS label,SUM(s.total) AS total
                          {sql} GROUP BY d.niche_slug ORDER BY total DESC,COALESCE(label,'Unassigned') COLLATE NOCASE,value""",
                      args)


def _all_facet_tallies(db, list_id=0, called="", stage=""):
    """Single-pass aggregation across all 8 facet dimensions for unscoped/lightly-scoped views."""
    def _load():
        source, args = scope(list_id=list_id, called=called, stage=stage)
        tallies = {key: {} for key in segments.FACETS}
        niche_labels = {}
        rows = db.execute(
            f"""SELECT d.niche_slug, d.niche, d.sub_niche, d.region, d.country,
                       d.email_verification, d.outreach_status, d.owner, d.headcount,
                       SUM(s.total) AS total
                {source} GROUP BY s.dimension""",
            args,
        )
        for row in rows:
            cnt = row[9]
            if not cnt:
                continue
            slug, niche_label = row[0], row[1]
            tallies["niche"][slug] = tallies["niche"].get(slug, 0) + cnt
            if niche_label:
                prev = niche_labels.get(slug)
                if prev is None or niche_label < prev:
                    niche_labels[slug] = niche_label
            tallies["sub_niche"][row[2]] = tallies["sub_niche"].get(row[2], 0) + cnt
            tallies["region"][row[3]] = tallies["region"].get(row[3], 0) + cnt
            tallies["country"][row[4]] = tallies["country"].get(row[4], 0) + cnt
            tallies["email_verification"][row[5]] = tallies["email_verification"].get(row[5], 0) + cnt
            tallies["outreach_status"][row[6]] = tallies["outreach_status"].get(row[6], 0) + cnt
            tallies["owner"][row[7]] = tallies["owner"].get(row[7], 0) + cnt
            tallies["headcount"][row[8]] = tallies["headcount"].get(row[8], 0) + cnt
        return {"tallies": tallies, "niche_labels": niche_labels}
    return cached(db, "all_facet_tallies", (list_id, called, stage), _load)


def facet_labels(db, key):
    global_data = _all_facet_tallies(db, 0, "", "")
    if key == "niche":
        return {value: global_data["niche_labels"].get(value, "") for value in global_data["tallies"]["niche"]}
    return {value: "" for value in global_data["tallies"][key]}


def facets(db, criteria, keys, *, available_only=False):
    options = {}
    filters = criteria.get("filters") or {}
    list_id = criteria.get("list_id", 0)
    called = criteria.get("called", "")
    stage = criteria.get("stage", "")
    unfiltered_tallies = None
    if not filters:
        unfiltered_tallies = _all_facet_tallies(db, list_id, called, stage)
    global_data = None if available_only else _all_facet_tallies(db, 0, "", "")
    for key in keys:
        other_filters = {k: v for k, v in filters.items() if k != key}
        if not other_filters:
            bundle = unfiltered_tallies if unfiltered_tallies is not None else _all_facet_tallies(db, list_id, called, stage)
            selected = {
                value: {"value": value, "count": cnt, **({"label": bundle["niche_labels"].get(value, "")} if key == "niche" else {})}
                for value, cnt in bundle["tallies"][key].items()
            }
        else:
            field = "d." + segments.FACETS[key]
            label = ",MIN(NULLIF(d.niche,'')) AS label" if key == "niche" else ""
            selected_sql, args = scope(**criteria, exclude=key)
            selected = {row["value"]: dict(row) for row in db.execute(
                f"SELECT {field} AS value,SUM(s.total) AS count{label} {selected_sql} GROUP BY 1", args,
            )}
        if available_only:
            labels = {}
        elif key == "niche":
            labels = {value: global_data["niche_labels"].get(value, "") for value in global_data["tallies"]["niche"]}
        else:
            labels = {value: "" for value in global_data["tallies"][key]}
        options[key] = segments.format_options(key, filters, selected, labels, available_only=available_only)
    return options


def total(db, **criteria):
    def _load():
        sql, args = scope(**criteria, join_dimensions=False)
        return db.execute("SELECT COALESCE(SUM(s.total),0) " + sql, args).fetchone()[0]
    if not criteria.get("filters") and not criteria.get("niche") and not criteria.get("region"):
        key = (criteria.get("list_id", 0), criteria.get("called", ""), criteria.get("stage", ""))
        return cached(db, "total", key, _load)
    return _load()


def facet_keys(data, invalid):
    if "facet" in data:
        key = data["facet"]
        if not isinstance(key, str) or key not in segments.FACETS:
            raise invalid("Choose a valid facet.")
        return (key,)
    return () if data.get("options") is False else tuple(segments.FACETS)


def append_csv_batch(db, list_id):
    """Record a batch of brand-new unconsented email-only prospects.

    The import staging table has already excluded reused contact addresses.
    These records have no history, suppressions, or other list memberships.
    """
    fields = ", ".join("b." + key for key in DIMENSIONS)
    db.execute(f"INSERT OR IGNORE INTO scale_dimensions({DIMENSION_SQL}) SELECT DISTINCT {DIMENSION_SQL} FROM csv_batch")
    db.execute("CREATE TEMP TABLE IF NOT EXISTS csv_dimensions(prospect_id INTEGER,dimension INTEGER)")
    db.execute("DELETE FROM csv_dimensions")
    db.execute(f"""
        INSERT INTO csv_dimensions
        SELECT b.prospect_id,d.id
        FROM csv_batch b JOIN scale_dimensions d ON ({", ".join("d." + key for key in DIMENSIONS)})=({fields})
    """)
    for scope_id in (0, list_id):
        db.execute(f"""
            INSERT INTO scale_contributions(prospect_id,{FACT})
            SELECT prospect_id,?,dimension,'new',0,1,1,0,0,0,0,0 FROM csv_dimensions
        """, (scope_id,))
        db.execute(f"""
            INSERT INTO scale_totals({FACT})
            SELECT ?,dimension,'new',0,COUNT(*),COUNT(*),0,0,0,0,0 FROM csv_dimensions GROUP BY dimension
            ON CONFLICT({", ".join(KEYS)}) DO UPDATE SET
                total=scale_totals.total+excluded.total,email_total=scale_totals.email_total+excluded.email_total
        """, (scope_id,))
    db.create_function("scale_region_label", 1, lambda value: region_name(value) or "No state", deterministic=True)
    db.execute("""INSERT INTO scale_directory(id,niche,region,name)
                  SELECT prospect_id,COALESCE(NULLIF(niche,''),'Unassigned'),scale_region_label(region),company
                  FROM csv_batch""")
    if db.execute("SELECT 1 FROM sqlite_schema WHERE name='scale_search'").fetchone():
        db.execute("""INSERT INTO scale_search(rowid,body,places)
                      SELECT prospect_id,lower(char(1)||company||char(1)||address||char(1)),lower(city||char(1)||location)
                      FROM csv_batch""")
    bump_revision(db)


def warm_caches(db):
    """Pre-populate the most frequent read-model aggregations after startup."""
    if not ready(db):
        return
    import prospects
    import users
    list_totals(db)
    total(db, stage="won")
    users.leaderboard(db)
    _all_facet_tallies(db, 0, "", "")
    top_niches(db)
    prospects.territory(db, 0, "", "", "", "", "", include_options=False)
    prospects.territory(db, 0, "", "", "", "", "", include_options=True)
