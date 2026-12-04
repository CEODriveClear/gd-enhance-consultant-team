"""Shared campaign performance metrics.

Every campaign, whether built in the sequence builder (``campaigns`` table) or
launched from Campaign Studio / Bulk email (``bulk_runs`` table), reports the
same funnel so the Campaigns page can compare them side by side:

audience -> reached (sent) -> delivered -> opened -> clicked -> replied -> booked -> closed

Rates use unique recipients where that is what people mean by the rate. Every
engagement rate is a percentage of ``sent`` (accepted messages minus bounced /
failed / rejected ones), the industry convention:

- send rate:  recipients reached / audience
- fail rate:  failed sends / send attempts (sent + failed)
- delivery rate: delivered messages / sent messages
- open rate:  recipients with a human open (or human click) / sent
- click rate: recipients with a human click / sent
- click-to-open (ctor): recipients who clicked / recipients who opened
- reply rate: recipients who replied / sent
- unsubscribe rate: recipients who opted out / sent
- bounce / complaint rate: bounced (complained) messages / send attempts
- close rate: recipients closed (won or paid) / recipients reached

Opens and clicks come from ``email_events`` rows classified ``human`` (bots and
scanners are ignored, Apple Mail Privacy Protection opens are counted apart as
``machine_opens``). A human click implies an open. Messages with no events at
all (sent before tracking existed) fall back to the ``messages.opened`` /
``messages.clicked`` timestamps, one open / click each.
"""

import time
from collections import Counter, defaultdict

FAIL_STATUSES = ("failed", "unknown")
FAIL_DELIVERY = ("failed", "bounced", "complained", "rejected")
BOOKED_STATUSES = ("meeting_booked", "meeting_completed")
BOOKED_STAGES = ("booked", "qualified")
BOUNCE_DELIVERY = ("bounced", "rejected")
OPTOUT_DETAIL = ("Opted out", "Contact opted out")
HONEYPOT_IDX = 999
RECENT_LIMIT = 50
CONTACT_RECENT_LIMIT = 100
LINK_LIMIT = 50
TIMELINE_MAX_POINTS = 1000
HOUR_WINDOW = 72 * 3600
COUNT_KEYS = ("audience", "reached", "recipients", "sent", "failed", "delivered", "opened", "opens_total", "machine_opens",
              "clicked", "clicks_total", "replied", "unsubscribed", "bounced", "complained", "booked", "closed",
              "queued")
PUBLIC_KEYS = ("recipients", "sent", "delivered", "opened", "opens_total", "machine_opens", "clicked", "clicks_total", "replied",
               "unsubscribed", "bounced", "complained", "open_rate", "click_rate", "ctor", "reply_rate",
               "unsubscribe_rate", "bounce_rate", "complaint_rate")


def _pct(part, whole):
    return round(100.0 * part / whole, 1) if whole else 0.0


def finalize(row):
    """Add rate fields to a dict of raw counts."""
    m = {key: int(row.get(key) or 0) for key in COUNT_KEYS}
    m["audience"] = max(m["audience"], m["reached"])
    m["delivered"] = min(m["delivered"], m["sent"])
    attempts = m["sent"] + m["failed"]
    m["attempts"] = attempts
    m["send_rate"] = _pct(m["reached"], m["audience"])
    m["fail_rate"] = _pct(m["failed"], attempts)
    m["delivery_rate"] = _pct(m["delivered"], m["sent"])
    # Opened / clicked / replied / unsubscribed are unique people, so divide by unique people who were
    # sent at least one email (not by messages: a 3-step sequence sends 3 messages per person).
    m["recipients"] = min(m["recipients"], m["sent"]) if m["recipients"] else m["sent"]
    people = m["recipients"]
    m["open_rate"] = _pct(m["opened"], people)
    m["click_rate"] = _pct(m["clicked"], people)
    m["ctor"] = _pct(m["clicked"], m["opened"])
    m["reply_rate"] = _pct(m["replied"], people)
    m["unsubscribe_rate"] = _pct(m["unsubscribed"], people)
    m["bounce_rate"] = _pct(m["bounced"], attempts)
    m["complaint_rate"] = _pct(m["complained"], attempts)
    m["booked_rate"] = _pct(m["booked"], m["reached"])
    m["close_rate"] = _pct(m["closed"], m["reached"])
    return m


def _outcome_sql(paid=""):
    """Booked / closed counts, credited only when the outcome happened after the first send.

    ``r`` must expose ``id``, ``contact_id`` and ``sent_at``. A pipeline stage change logged
    after the send counts. A lead status set on the contact (from the inbox or AI reply
    triage, which are not timestamped) counts when the contact replied after the send and
    the prospect was not already at that stage before it.
    """
    def reached(stages, statuses):
        stage_list = "(" + ",".join(f"'{x}'" for x in stages) + ")"
        status_list = "(" + ",".join(f"'{x}'" for x in statuses) + ")"
        return f"""(EXISTS (SELECT 1 FROM prospect_events e WHERE e.prospect_id=pc.prospect_id AND e.kind='stage'
                            AND e.value IN {stage_list} AND e.created>=r.sent_at)
                OR (c.lead_status IN {status_list}
                    AND EXISTS (SELECT 1 FROM messages i WHERE i.contact_id=c.id AND i.kind='inbound'
                                AND i.status!='ignored' AND i.created>=r.sent_at)
                    AND NOT EXISTS (SELECT 1 FROM prospect_events e WHERE e.prospect_id=pc.prospect_id
                                AND e.kind='stage' AND e.value IN {stage_list} AND e.created<r.sent_at)))"""
    booked = reached(BOOKED_STAGES + ("won",), BOOKED_STATUSES + ("won",))
    closed = reached(("won",), ("won",))
    return f"""SUM(CASE WHEN {booked} {paid} THEN 1 ELSE 0 END) AS booked,
               SUM(CASE WHEN {closed} {paid} THEN 1 ELSE 0 END) AS closed"""


# --------------------------------------------------------------------------- engagement helpers
# A "scope" is one campaign family: kind 'campaign' (sequence builder, ``messages.campaign_id`` /
# ``email_events.campaign_id``) or 'bulk' (Campaign Studio, ``messages.bulk_run_id`` /
# ``email_events.bulk_run_id``). ``ids=None`` means every campaign of that kind.

def _scope(kind, ids):
    if kind not in ("campaign", "bulk"):
        raise ValueError("kind must be 'campaign' or 'bulk'")
    col = "campaign_id" if kind == "campaign" else "bulk_run_id"
    if ids is None:
        return col, "IS NOT NULL", ()
    ids = tuple(int(x) for x in ids)
    return col, f"IN ({','.join('?' * len(ids))})", ids


def bulk_reached_sql(cond):
    """``(run_id, contact_id, sent_at)`` for each contact a bulk run actually sent to (first accepted send).

    Inbound replies are not linked to a bulk run, so they are credited by contact and time. Joining on this
    (not on ``bulk_members``) keeps replies / opt-outs from people the run has not emailed yet -- still
    queued, skipped, failed -- or from before its first email reached them out of the run's numbers.
    """
    return (f"SELECT run_id, contact_id, MIN(tried) AS sent_at FROM bulk_attempts "
            f"WHERE run_id {cond} AND status='accepted' GROUP BY run_id, contact_id")


# The ref an event row carries for message ``m``: tracking ref, else the bulk attempt, else ``m{id}``.
_MESSAGE_REF = ("CASE WHEN m.track_ref!='' THEN m.track_ref "
                "WHEN m.source_id LIKE 'bulk-attempt:%' THEN 'b'||substr(m.source_id,14) "
                "ELSE 'm'||m.id END")


def _engagement_rollup(db, kind, ids=None):
    """Human engagement per scope id, in total and split by step and by variant.

    Returns ``{scope_id: {"total": c, "steps": {step: c}, "variants": {variant: c}}}`` where each ``c``
    holds ``opened`` / ``clicked`` (unique contacts), ``opens_total`` / ``clicks_total`` (events) and
    ``machine_opens``. Counts come from human ``email_events`` in one grouped pass; messages that have
    no events at all (pre-tracking history) contribute their ``messages.opened`` / ``messages.clicked``
    cache instead, one open / click each.
    """
    col, cond, args = _scope(kind, ids)
    aggs = ("COUNT(DISTINCT CASE WHEN o>0 OR c>0 THEN contact_id END) AS opened, "
            "COUNT(DISTINCT CASE WHEN c>0 THEN contact_id END) AS clicked, "
            "SUM(o) AS opens_total, SUM(c) AS clicks_total, SUM(mo) AS machine_opens")
    rows = db.execute(
        f"""WITH g AS (
                SELECT e.{col} AS id, e.contact_id AS contact_id, e.step AS step, e.variant AS variant,
                       SUM(e.kind='open' AND e.agent='human') AS o,
                       SUM(e.kind='click' AND e.agent='human') AS c,
                       SUM(e.kind='open' AND e.agent='proxy') AS mo
                FROM email_events e WHERE e.{col} {cond} GROUP BY e.{col}, e.contact_id, e.step, e.variant
                UNION ALL
                SELECT m.{col}, m.contact_id, m.step, m.variant, 1, (m.clicked IS NOT NULL), 0
                FROM messages m
                WHERE m.{col} {cond} AND m.kind!='inbound' AND (m.opened IS NOT NULL OR m.clicked IS NOT NULL)
                  AND NOT EXISTS (SELECT 1 FROM email_events x WHERE x.ref={_MESSAGE_REF}))
            SELECT 'total' AS level, id, NULL AS part, {aggs} FROM g GROUP BY id
            UNION ALL SELECT 'steps', id, step, {aggs} FROM g GROUP BY id, step
            UNION ALL SELECT 'variants', id, variant, {aggs} FROM g GROUP BY id, variant""", args + args,
    ).fetchall()
    out = defaultdict(lambda: {"total": {}, "steps": {}, "variants": {}})
    for row in rows:
        counts = {key: row[key] or 0 for key in ("opened", "clicked", "opens_total", "clicks_total", "machine_opens")}
        if row["level"] == "total":
            out[row["id"]]["total"] = counts
        else:
            out[row["id"]][row["level"]][row["part"]] = counts
    return dict(out)


def _unsub_times(db, kind, ids=None):
    """``{scope_id: {contact_id: at}}`` of contacts who opted out of a campaign.

    Opted out = replied with an opt-out (``at`` is that reply's time), or is a recipient who is now
    suppressed for a reason other than a bounce / complaint (``at`` None: suppression has no timestamp).
    """
    _, cond, args = _scope(kind, ids)
    optout = f"m.kind='inbound' AND (m.unsubscribe=1 OR m.detail IN {OPTOUT_DETAIL})"
    if kind == "campaign":
        rows = db.execute(f"SELECT m.campaign_id AS id, m.contact_id AS contact_id, m.created AS at FROM messages m "
                          f"WHERE m.campaign_id {cond} AND {optout}", args).fetchall()
        suppressed = db.execute(
            f"""SELECT DISTINCT m.campaign_id AS id, m.contact_id AS contact_id
                FROM messages m JOIN contacts c ON c.id=m.contact_id
                WHERE m.campaign_id {cond} AND m.kind!='inbound' AND m.status='accepted' AND c.suppressed=1""",
            args).fetchall()
        bounce_sql = ("SELECT DISTINCT campaign_id AS id, contact_id FROM messages "
                      "WHERE campaign_id {cond} AND delivery IN ('bounced','complained','rejected') "
                      "AND contact_id IN ({marks})")
    else:
        rows = db.execute(
            f"""SELECT s.run_id AS id, m.contact_id AS contact_id, m.created AS at
                FROM ({bulk_reached_sql(cond)}) s
                JOIN messages m ON m.contact_id=s.contact_id AND m.created>=s.sent_at AND {optout}""",
            args).fetchall()
        suppressed = db.execute(
            f"""SELECT DISTINCT a.run_id AS id, a.contact_id AS contact_id
                FROM bulk_attempts a JOIN contacts c ON c.id=a.contact_id
                WHERE a.run_id {cond} AND a.status='accepted' AND c.suppressed=1""", args).fetchall()
        bounce_sql = ("SELECT DISTINCT run_id AS id, contact_id FROM bulk_attempts "
                      "WHERE run_id {cond} AND delivery IN ('bounced','complained','rejected') "
                      "AND contact_id IN ({marks})")
    found = defaultdict(dict)
    for row in rows:
        known = found[row["id"]]
        if known.get(row["contact_id"]) is None or row["at"] < known[row["contact_id"]]:
            known[row["contact_id"]] = row["at"]
    # a suppressed recipient whose mail bounced / drew a complaint was suppressed for that, not by choice
    bounced = set()
    wanted = sorted({row["contact_id"] for row in suppressed})
    for start in range(0, len(wanted), 500):
        chunk = wanted[start:start + 500]
        bounced.update((r["id"], r["contact_id"]) for r in db.execute(
            bounce_sql.format(cond=cond, marks=",".join("?" * len(chunk))), args + tuple(chunk)))
    for row in suppressed:
        if (row["id"], row["contact_id"]) not in bounced:
            found[row["id"]].setdefault(row["contact_id"], None)
    return found


def _unsubscribed(db, kind, ids=None):
    return {scope_id: len(contacts) for scope_id, contacts in _unsub_times(db, kind, ids).items()}


def _merge_engagement(db, kind, ids, result):
    """Add opens / clicks / unsubscribes to the per-scope raw count dicts in ``result``."""
    for scope_id, parts in _engagement_rollup(db, kind, ids).items():
        result.setdefault(scope_id, {}).update(parts["total"])
    for scope_id, count in _unsubscribed(db, kind, ids).items():
        result.setdefault(scope_id, {})["unsubscribed"] = count


def desk_metrics(db, campaign_ids=None):
    """Metrics for sequence-builder campaigns, keyed by campaign id."""
    where, args = "", ()
    if campaign_ids is not None:
        ids = [int(x) for x in campaign_ids]
        if not ids:
            return {}
        where = f"AND m.campaign_id IN ({','.join('?' * len(ids))})"
        args = tuple(ids)
    sends = db.execute(
        f"""SELECT m.campaign_id AS id,
                   COUNT(DISTINCT CASE WHEN m.kind='initial' THEN m.contact_id END) AS audience,
                   COUNT(DISTINCT CASE WHEN m.kind!='inbound' AND m.status='accepted' THEN m.contact_id END) AS reached,
                   COUNT(DISTINCT CASE WHEN m.kind!='inbound' AND m.status='accepted'
                            AND m.delivery NOT IN {FAIL_DELIVERY} THEN m.contact_id END) AS recipients,
                   SUM(CASE WHEN m.kind!='inbound' AND m.status='accepted'
                            AND m.delivery NOT IN {FAIL_DELIVERY} THEN 1 ELSE 0 END) AS sent,
                   SUM(CASE WHEN m.kind!='inbound' AND (m.status IN {FAIL_STATUSES}
                            OR m.delivery IN {FAIL_DELIVERY}) THEN 1 ELSE 0 END) AS failed,
                   SUM(CASE WHEN m.kind!='inbound' AND m.delivery='delivered' THEN 1 ELSE 0 END) AS delivered,
                   SUM(CASE WHEN m.kind!='inbound' AND m.delivery IN {BOUNCE_DELIVERY} THEN 1 ELSE 0 END) AS bounced,
                   SUM(CASE WHEN m.kind!='inbound' AND m.delivery='complained' THEN 1 ELSE 0 END) AS complained,
                   COUNT(DISTINCT CASE WHEN m.kind='inbound' AND m.status!='ignored' AND m.unsubscribe=0
                         AND m.detail NOT IN ('Opted out','Contact opted out') THEN m.contact_id END) AS replied,
                   SUM(CASE WHEN m.status IN ('queued','sending') THEN 1 ELSE 0 END) AS queued
            FROM messages m WHERE m.campaign_id IS NOT NULL {where} GROUP BY m.campaign_id""",
        args,
    ).fetchall()
    result = {row["id"]: dict(row) for row in sends}
    _merge_engagement(db, "campaign", None if campaign_ids is None else [int(x) for x in campaign_ids], result)
    paid = """OR EXISTS (SELECT 1 FROM payments pay JOIN links l ON l.token=pay.token
                          WHERE l.campaign_id=r.id AND l.contact_id=c.id)"""
    outcomes = db.execute(
        f"""SELECT r.id, {_outcome_sql(paid)}
            FROM (SELECT m.campaign_id AS id, m.contact_id, MIN(m.created) AS sent_at FROM messages m
                  WHERE m.campaign_id IS NOT NULL AND m.kind!='inbound' AND m.status='accepted' {where}
                  GROUP BY m.campaign_id, m.contact_id) r
            JOIN contacts c ON c.id=r.contact_id
            LEFT JOIN prospect_channels pc ON pc.contact_id=c.id
            GROUP BY r.id""",
        args,
    ).fetchall()
    for row in outcomes:
        result.setdefault(row["id"], {}).update(booked=row["booked"], closed=row["closed"])
    return {key: finalize(value) for key, value in result.items()}


def bulk_metrics(db, run_ids=None):
    """Metrics for Campaign Studio / bulk email runs, keyed by run id."""
    where, args = "", ()
    if run_ids is not None:
        ids = [int(x) for x in run_ids]
        if not ids:
            return {}
        where = f"WHERE r.id IN ({','.join('?' * len(ids))})"
        args = tuple(ids)
    runs = db.execute(
        f"""SELECT r.id, r.eligible AS audience, r.created,
                   (SELECT COUNT(DISTINCT a.contact_id) FROM bulk_attempts a
                     WHERE a.run_id=r.id AND a.status='accepted') AS reached,
                   (SELECT COUNT(DISTINCT a.contact_id) FROM bulk_attempts a WHERE a.run_id=r.id
                      AND a.status='accepted' AND a.delivery NOT IN {FAIL_DELIVERY}) AS recipients,
                   (SELECT COUNT(*) FROM bulk_attempts a WHERE a.run_id=r.id AND a.status='accepted'
                      AND a.delivery NOT IN {FAIL_DELIVERY}) AS sent,
                   (SELECT COUNT(*) FROM bulk_attempts a WHERE a.run_id=r.id
                      AND (a.status IN {FAIL_STATUSES} OR a.delivery IN {FAIL_DELIVERY})) AS failed,
                   (SELECT COUNT(*) FROM bulk_attempts a WHERE a.run_id=r.id
                      AND a.delivery IN {BOUNCE_DELIVERY}) AS bounced,
                   (SELECT COUNT(*) FROM bulk_attempts a WHERE a.run_id=r.id AND a.delivery='complained') AS complained,
                   MAX((SELECT COUNT(*) FROM bulk_attempts a WHERE a.run_id=r.id AND a.delivery='delivered'),
                       (SELECT COUNT(*) FROM messages m WHERE m.bulk_run_id=r.id AND m.delivery='delivered')) AS delivered,
                   (SELECT COUNT(*) FROM bulk_members bm WHERE bm.run_id=r.id AND bm.state!='done') AS queued
            FROM bulk_runs r {where}""",
        args,
    ).fetchall()
    result = {row["id"]: dict(row) for row in runs}
    if not result:
        return {}
    in_ids = ",".join(str(int(x)) for x in result)
    _merge_engagement(db, "bulk", list(result), result)
    replies = db.execute(
        f"""SELECT s.run_id AS id, COUNT(DISTINCT m.contact_id) AS replied
            FROM ({bulk_reached_sql(f"IN ({in_ids})")}) s
            JOIN messages m ON m.contact_id=s.contact_id AND m.kind='inbound' AND m.status!='ignored'
                 AND m.unsubscribe=0 AND m.detail NOT IN ('Opted out','Contact opted out') AND m.created>=s.sent_at
            GROUP BY s.run_id""",
    ).fetchall()
    for row in replies:
        result[row["id"]]["replied"] = row["replied"]
    outcomes = db.execute(
        f"""SELECT r.id, {_outcome_sql()}
            FROM (SELECT run_id AS id, contact_id, MIN(tried) AS sent_at FROM bulk_attempts
                  WHERE status='accepted' AND run_id IN ({in_ids}) GROUP BY run_id, contact_id) r
            JOIN contacts c ON c.id=r.contact_id
            LEFT JOIN prospect_channels pc ON pc.contact_id=c.id
            GROUP BY r.id""",
    ).fetchall()
    for row in outcomes:
        result[row["id"]].update(booked=row["booked"], closed=row["closed"])
    return {key: finalize(value) for key, value in result.items()}


def totals(items):
    """Combine several metric dicts into one portfolio-level dict."""
    combined = {key: sum(item.get(key, 0) for item in items) for key in COUNT_KEYS}
    return finalize(combined)


def overview(desk):
    """Every launched campaign (sequence builder + Campaign Studio/bulk) with metrics."""
    import json
    with desk.db() as db:
        desk_stats = desk_metrics(db)
        bulk_stats = bulk_metrics(db)
        bulk_rows = db.execute(
            """SELECT r.id,r.name,r.status,r.eligible,r.starts,r.created,r.from_email,r.sender_domain,r.variant_b,
                      r.audience,r.tracking_json,
                      (SELECT MIN(due) FROM bulk_members bm WHERE bm.run_id=r.id AND bm.state='queued') AS next_send
               FROM bulk_runs r ORDER BY r.id DESC LIMIT 200""",
        ).fetchall()
        campaign_tracking = {str(row["id"]): {kind: desk.tracking.enabled(kind, row["tracking_json"])
                                              for kind in ("opens", "clicks")}
                             for row in db.execute("SELECT id,tracking_json FROM campaigns")}
    bulk = []
    for row in bulk_rows:
        item = dict(row)
        item["ab_enabled"] = bool(json.loads(item.pop("variant_b") or "{}"))
        try:
            audience = json.loads(item.pop("audience") or "{}")
        except ValueError:
            audience = {}
        item["audience_label"] = audience.get("label") or audience.get("name") or ""
        overrides = item.pop("tracking_json")
        item["open_tracking"] = desk.tracking.enabled("opens", overrides)
        item["click_tracking"] = desk.tracking.enabled("clicks", overrides)
        item["metrics"] = bulk_stats.get(row["id"]) or finalize({"audience": row["eligible"]})
        bulk.append(item)
    combined = list(desk_stats.values()) + [item["metrics"] for item in bulk]
    return {"campaigns": {str(key): value for key, value in desk_stats.items()},
            "campaign_tracking": campaign_tracking, "bulk": bulk, "totals": totals(combined)}


# --------------------------------------------------------------------------- indexes
# Covering indexes that keep the engagement report fast on large event logs (200k events: ~330 ms -> ~200 ms).
# They live here (idempotent) so this module is self-contained; move them into schema.sql / Desk.migrate()
# when convenient. ``engagement_for`` creates them on first use.
INDEX_STATEMENTS = tuple(
    f"CREATE INDEX IF NOT EXISTS email_event_{name}_{short} ON email_events({cols}) WHERE {col} IS NOT NULL"
    for col, short in (("campaign_id", "campaign"), ("bulk_run_id", "bulk"))
    for name, cols in (("roll", f"{col}, contact_id, step, variant, kind, agent"),
                       ("time", f"{col}, agent, kind, at")))
_indexed = set()


def ensure_indexes(desk):
    """Create the report indexes once per database (cheap no-op afterwards). Never raises."""
    key = desk.s.db
    if key in _indexed:
        return
    try:
        with desk.db(True) as db:
            for statement in INDEX_STATEMENTS:
                db.execute(statement)
        _indexed.add(key)
    except Exception:       # a busy / read-only database just runs the report on the slower path
        pass


# --------------------------------------------------------------------------- engagement report
def tracking_flags(desk, db, *, campaign_id=None, bulk_run_id=None):
    """``{"opens": bool, "clicks": bool}``: global switches AND this campaign's ``tracking_json`` override."""
    table, row_id = ("campaigns", campaign_id) if campaign_id is not None else ("bulk_runs", bulk_run_id)
    row = db.execute(f"SELECT tracking_json FROM {table} WHERE id=?", (row_id,)).fetchone()
    overrides = row["tracking_json"] if row else "{}"
    return {kind: desk.tracking.enabled(kind, overrides) for kind in ("opens", "clicks")}


def _send_counts(db, kind, scope_id):
    """Raw send counts per ``(step, variant)``."""
    if kind == "campaign":
        rows = db.execute(
            f"""SELECT step, variant,
                       SUM(CASE WHEN status='accepted' AND delivery NOT IN {FAIL_DELIVERY} THEN 1 ELSE 0 END) AS sent,
                       COUNT(DISTINCT CASE WHEN status='accepted' AND delivery NOT IN {FAIL_DELIVERY}
                             THEN contact_id END) AS recipients,
                       SUM(CASE WHEN status IN {FAIL_STATUSES} OR delivery IN {FAIL_DELIVERY} THEN 1 ELSE 0 END) AS failed,
                       SUM(CASE WHEN delivery='delivered' THEN 1 ELSE 0 END) AS delivered,
                       SUM(CASE WHEN delivery IN {BOUNCE_DELIVERY} THEN 1 ELSE 0 END) AS bounced,
                       SUM(CASE WHEN delivery='complained' THEN 1 ELSE 0 END) AS complained
                FROM messages WHERE campaign_id=? AND kind!='inbound' GROUP BY step, variant""", (scope_id,),
        ).fetchall()
    else:
        rows = db.execute(
            f"""SELECT step, variant,
                       SUM(CASE WHEN status='accepted' AND delivery NOT IN {FAIL_DELIVERY} THEN 1 ELSE 0 END) AS sent,
                       COUNT(DISTINCT CASE WHEN status='accepted' AND delivery NOT IN {FAIL_DELIVERY}
                             THEN contact_id END) AS recipients,
                       SUM(CASE WHEN status IN {FAIL_STATUSES} OR delivery IN {FAIL_DELIVERY} THEN 1 ELSE 0 END) AS failed,
                       SUM(CASE WHEN delivery='delivered' THEN 1 ELSE 0 END) AS delivered,
                       SUM(CASE WHEN delivery IN {BOUNCE_DELIVERY} THEN 1 ELSE 0 END) AS bounced,
                       SUM(CASE WHEN delivery='complained' THEN 1 ELSE 0 END) AS complained
                FROM bulk_attempts WHERE run_id=? GROUP BY step, variant""", (scope_id,),
        ).fetchall()
    counts = {(row["step"], row["variant"]): {k: row[k] or 0 for k in
                                               ("sent", "recipients", "failed", "delivered", "bounced", "complained")}
              for row in rows}
    if kind == "bulk":      # same rule as bulk_metrics: delivery may be recorded on the message instead
        for row in db.execute(
                """SELECT step, variant, COUNT(*) AS n FROM messages
                   WHERE bulk_run_id=? AND delivery='delivered' GROUP BY step, variant""", (scope_id,)):
            entry = counts.setdefault((row["step"], row["variant"]),
                                      dict.fromkeys(("sent", "recipients", "failed", "delivered", "bounced", "complained"), 0))
            entry["delivered"] = max(entry["delivered"], row["n"])
    return counts


def _contact_times(db, kind, scope_id, what):
    """``{contact_id: at}`` for repliers (``what='replies'``) or opt-outs (``'unsubscribed'``); ``at`` may be None."""
    if what == "replies":
        if kind == "campaign":
            rows = db.execute(
                f"""SELECT contact_id, MIN(created) AS at FROM messages
                    WHERE campaign_id=? AND kind='inbound' AND status!='ignored' AND unsubscribe=0
                      AND detail NOT IN {OPTOUT_DETAIL} GROUP BY contact_id""", (scope_id,)).fetchall()
        else:
            rows = db.execute(
                f"""SELECT m.contact_id AS contact_id, MIN(m.created) AS at
                    FROM ({bulk_reached_sql("=?")}) s
                    JOIN messages m ON m.contact_id=s.contact_id AND m.kind='inbound' AND m.status!='ignored'
                         AND m.unsubscribe=0 AND m.detail NOT IN {OPTOUT_DETAIL} AND m.created>=s.sent_at
                    GROUP BY m.contact_id""", (scope_id,)).fetchall()
    else:
        return _unsub_times(db, kind, [scope_id]).get(scope_id, {})
    return {row["contact_id"]: row["at"] for row in rows}


def _attribute(db, kind, scope_id, contacts):
    """Credit each contact in ``{contact_id: at}`` to the (step, variant) of the send they answered.

    That is the contact's latest accepted send at or before ``at`` (their latest send when ``at`` is
    None, their first when every send came later). Returns ``Counter[(step, variant)]``.
    """
    credited = Counter()
    ids = list(contacts)
    for start in range(0, len(ids), 500):
        chunk = ids[start:start + 500]
        marks = ",".join("?" * len(chunk))
        if kind == "campaign":
            rows = db.execute(
                f"""SELECT contact_id, step, variant, COALESCE(send_attempted, created) AS t FROM messages
                    WHERE campaign_id=? AND kind!='inbound' AND status='accepted' AND contact_id IN ({marks})
                    ORDER BY contact_id, t, id""", (scope_id, *chunk)).fetchall()
        else:
            rows = db.execute(
                f"""SELECT contact_id, step, variant, tried AS t FROM bulk_attempts
                    WHERE run_id=? AND status='accepted' AND contact_id IN ({marks})
                    ORDER BY contact_id, t, id""", (scope_id, *chunk)).fetchall()
        sends = defaultdict(list)
        for row in rows:
            sends[row["contact_id"]].append(row)
        for contact_id in chunk:
            history = sends.get(contact_id)
            if not history:
                continue
            at, pick = contacts[contact_id], history[0]
            for row in history:
                if at is None or row["t"] <= at:
                    pick = row
            credited[(pick["step"], pick["variant"])] += 1
    return credited


def breakdown(db, kind, scope_id):
    """Finalized metrics for one campaign: ``{"total": m, "steps": {step: m}, "variants": {variant: m}}``.

    The total equals ``desk_metrics`` / ``bulk_metrics`` for the same campaign (minus booked / closed
    outcomes, which the engagement report does not need).
    """
    sends = _send_counts(db, kind, scope_id)
    reply_times = _contact_times(db, kind, scope_id, "replies")
    optout_times = _contact_times(db, kind, scope_id, "unsubscribed")
    replies, optouts = _attribute(db, kind, scope_id, reply_times), _attribute(db, kind, scope_id, optout_times)
    rollup = _engagement_rollup(db, kind, [scope_id]).get(scope_id) or {"total": {}, "steps": {}, "variants": {}}
    out = {}
    for name, position in (("steps", 0), ("variants", 1)):
        raw = defaultdict(lambda: defaultdict(int))
        for pair, counts in sends.items():
            for key, value in counts.items():
                raw[pair[position]][key] += value
        for source, key in ((replies, "replied"), (optouts, "unsubscribed")):
            for pair, count in source.items():
                raw[pair[position]][key] += count
        for value, counts in rollup[name].items():
            raw[value].update(counts)
        if name == "variants":
            for value, people in _distinct_recipients(db, kind, scope_id, by_variant=True).items():
                raw[value]["recipients"] = people
        out[name] = {value: finalize(counts) for value, counts in raw.items()}
    total = defaultdict(int)
    for counts in sends.values():
        for key, value in counts.items():
            total[key] += value
    if kind == "bulk":      # bulk_metrics: delivery may be recorded on the attempt or on the message
        total["delivered"] = _bulk_delivered(db, scope_id)
    total.update(rollup["total"], replied=len(reply_times), unsubscribed=len(optout_times),
                 recipients=_distinct_recipients(db, kind, scope_id))
    out["total"] = finalize(total)
    return out


def _distinct_recipients(db, kind, scope_id, by_variant=False):
    """Unique contacts with at least one successfully sent message (total, or ``{variant: n}``)."""
    table, where = (("messages", "campaign_id=? AND kind!='inbound'") if kind == "campaign"
                    else ("bulk_attempts", "run_id=?"))
    cols, group = ("variant, ", " GROUP BY variant") if by_variant else ("", "")
    rows = db.execute(
        f"""SELECT {cols}COUNT(DISTINCT contact_id) AS n FROM {table}
            WHERE {where} AND status='accepted' AND delivery NOT IN {FAIL_DELIVERY}{group}""", (scope_id,)).fetchall()
    return {row["variant"]: row["n"] for row in rows} if by_variant else rows[0]["n"]


def _bulk_delivered(db, scope_id):
    return db.execute(
        """SELECT MAX((SELECT COUNT(*) FROM bulk_attempts a WHERE a.run_id=?1 AND a.delivery='delivered'),
                      (SELECT COUNT(*) FROM messages m WHERE m.bulk_run_id=?1 AND m.delivery='delivered'))""",
        (scope_id,)).fetchone()[0]


def _first_send(db, kind, scope_id):
    if kind == "campaign":
        first = db.execute(
            """SELECT MIN(send_attempted) FROM messages
               WHERE campaign_id=? AND send_attempted IS NOT NULL AND kind IN ('initial','followup')""",
            (scope_id,)).fetchone()[0]
        if first is None:
            first = db.execute(
                "SELECT MIN(created) FROM messages WHERE campaign_id=? AND kind!='inbound' AND status='accepted'",
                (scope_id,)).fetchone()[0]
        return first
    return db.execute("SELECT MIN(tried) FROM bulk_attempts WHERE run_id=? AND status='accepted'",
                      (scope_id,)).fetchone()[0]


def _timeline(db, kind, scope_id, bucket):
    """Human opens / clicks per bucket, zero-filled from the first to the last active bucket."""
    col, _, _ = _scope(kind, [scope_id])
    width = 3600 if bucket == "hour" else 86400
    points = defaultdict(lambda: [0, 0])
    for row in db.execute(
            f"""SELECT (at/{width})*{width} AS t, SUM(kind='open') AS opens, SUM(kind='click') AS clicks
                FROM email_events WHERE {col}=? AND agent='human' GROUP BY t""", (scope_id,)):
        points[row["t"]] = [row["opens"] or 0, row["clicks"] or 0]
    # pre-tracking history: the cached first-open / first-click of messages that have no events
    for row in db.execute(
            f"""SELECT m.opened AS opened, m.clicked AS clicked FROM messages m
                WHERE m.{col}=? AND m.kind!='inbound' AND (m.opened IS NOT NULL OR m.clicked IS NOT NULL)
                  AND NOT EXISTS (SELECT 1 FROM email_events x WHERE x.ref={_MESSAGE_REF})""", (scope_id,)):
        opened = row["opened"] if row["opened"] is not None else row["clicked"]
        points[(opened // width) * width][0] += 1
        if row["clicked"] is not None:
            points[(row["clicked"] // width) * width][1] += 1
    if not points:
        return []
    first, last = min(points), max(points)
    start = max(first, last - (TIMELINE_MAX_POINTS - 1) * width)
    return [{"t": t, "opens": points[t][0] if t in points else 0, "clicks": points[t][1] if t in points else 0}
            for t in range(start, last + 1, width)]


def _links(db, kind, scope_id):
    """Per-link human clicks, grouped by destination + anchor text; honeypot excluded, Postmark clicks included."""
    col, _, _ = _scope(kind, [scope_id])
    rows = db.execute(
        f"""SELECT l.url AS url, l.label AS label, COUNT(DISTINCT e.contact_id) AS clicked, COUNT(*) AS clicks_total
            FROM email_events e JOIN email_links l ON l.ref=e.ref AND l.idx=e.link_idx
            WHERE e.{col}=? AND e.kind='click' AND e.agent='human' AND e.link_idx!={HONEYPOT_IDX}
            GROUP BY l.url, l.label ORDER BY clicks_total DESC, clicked DESC, l.url, l.label
            LIMIT {LINK_LIMIT}""", (scope_id,)).fetchall()
    total = db.execute(
        f"""SELECT COUNT(*) FROM email_events e JOIN email_links l ON l.ref=e.ref AND l.idx=e.link_idx
            WHERE e.{col}=? AND e.kind='click' AND e.agent='human' AND e.link_idx!={HONEYPOT_IDX}""",
        (scope_id,)).fetchone()[0]
    return [{"url": row["url"], "label": row["label"], "clicked": row["clicked"],
             "clicks_total": row["clicks_total"], "share": _pct(row["clicks_total"], total)} for row in rows]


def _event_rows(db, where, args, limit, agents):
    """The ``limit`` newest events matching ``where``, newest first (per kind + agent, then merged)."""
    found = []
    for event_kind in ("open", "click"):
        for agent in agents:
            found += db.execute(
                f"""SELECT e.id, e.at, e.kind, e.agent, e.contact_id, e.step, e.campaign_id, e.bulk_run_id,
                           COALESCE(c.name,'') AS name, COALESCE(c.address,'') AS email,
                           CASE WHEN e.kind='click' THEN COALESCE(l.url,'') ELSE '' END AS url
                    FROM email_events e LEFT JOIN contacts c ON c.id=e.contact_id
                    LEFT JOIN email_links l ON l.ref=e.ref AND l.idx=e.link_idx
                    WHERE {where} AND e.kind=? AND e.agent=? ORDER BY e.at DESC, e.id DESC LIMIT {int(limit)}""",
                (*args, event_kind, agent)).fetchall()
    found.sort(key=lambda row: (row["at"], row["id"]), reverse=True)
    return found[:limit]


def _recent(db, kind, scope_id, include_bots):
    col, _, _ = _scope(kind, [scope_id])
    agents = ("human", "proxy", "bot") if include_bots else ("human",)
    return [{"at": row["at"], "kind": row["kind"], "contact_id": row["contact_id"], "name": row["name"],
             "email": row["email"], "url": row["url"], "agent": row["agent"]}
            for row in _event_rows(db, f"e.{col}=?", (scope_id,), RECENT_LIMIT, agents)]


def engagement(db, *, campaign_id=None, bulk_run_id=None, bucket=None, include_bots=False, tracking=None, now=None):
    """The campaign engagement report (docs/email-tracking/BUILD_PLAN.md §2.5).

    Exactly one of ``campaign_id`` (sequence builder) / ``bulk_run_id`` (Campaign Studio). ``tracking``
    is the ``{"opens", "clicks"}`` flags (see ``tracking_flags``; both on when omitted). Rates are
    percentages. Raises ``LookupError`` for an unknown campaign and ``ValueError`` for a bad ``bucket``.
    """
    if (campaign_id is None) == (bulk_run_id is None):
        raise ValueError("Pass exactly one of campaign_id or bulk_run_id.")
    if bucket not in (None, "hour", "day"):
        raise ValueError("bucket must be 'hour' or 'day'")
    kind, scope_id = ("campaign", int(campaign_id)) if campaign_id is not None else ("bulk", int(bulk_run_id))
    table = "campaigns" if kind == "campaign" else "bulk_runs"
    if db.execute(f"SELECT 1 FROM {table} WHERE id=?", (scope_id,)).fetchone() is None:
        raise LookupError("Campaign was not found.")
    parts = breakdown(db, kind, scope_id)
    if bucket is None:
        first = _first_send(db, kind, scope_id)
        current = time.time() if now is None else now
        bucket = "hour" if first is None or current - first < HOUR_WINDOW else "day"

    def public(entry):
        return {key: entry[key] for key in PUBLIC_KEYS}

    empty = public(finalize({}))
    variants = {code: public(entry) for code, entry in sorted(parts["variants"].items())}
    variants.setdefault("A", dict(empty))
    return {
        "tracking": dict(tracking) if tracking else {"opens": True, "clicks": True},
        "totals": public(parts["total"]),
        "steps": [{"step": step, **public(entry)} for step, entry in sorted(parts["steps"].items())],
        "variants": dict(sorted(variants.items())),
        "links": _links(db, kind, scope_id),
        "timeline": {"bucket": bucket, "points": _timeline(db, kind, scope_id, bucket)},
        "recent": _recent(db, kind, scope_id, include_bots),
    }


def engagement_for(desk, *, campaign_id=None, bulk_run_id=None, bucket=None, include_bots=False):
    """``engagement`` on a fresh read snapshot, with this campaign's tracking flags (what the API serves)."""
    ensure_indexes(desk)
    with desk.db() as db:
        db.execute("BEGIN")
        flags = tracking_flags(desk, db, campaign_id=campaign_id, bulk_run_id=bulk_run_id)
        return engagement(db, campaign_id=campaign_id, bulk_run_id=bulk_run_id, bucket=bucket,
                          include_bots=include_bots, tracking=flags)


def contact_engagement(db, contact_id, *, include_bots=False):
    """One contact's latest engagement events (``recent``-style rows plus the campaign they belong to)."""
    agents = ("human", "proxy", "bot") if include_bots else ("human",)
    rows = _event_rows(db, "e.contact_id=?", (int(contact_id),), CONTACT_RECENT_LIMIT, agents)
    names = {}
    for table, key in (("campaigns", "campaign_id"), ("bulk_runs", "bulk_run_id")):
        wanted = {row[key] for row in rows if row[key] is not None}
        if wanted:
            marks = ",".join("?" * len(wanted))
            names[key] = {r["id"]: r["name"] for r in db.execute(
                f"SELECT id,name FROM {table} WHERE id IN ({marks})", tuple(wanted))}
    return {"recent": [
        {"at": row["at"], "kind": row["kind"], "contact_id": row["contact_id"], "name": row["name"],
         "email": row["email"], "url": row["url"], "agent": row["agent"], "step": row["step"],
         "campaign_id": row["campaign_id"], "bulk_run_id": row["bulk_run_id"],
         "campaign": (names.get("campaign_id", {}).get(row["campaign_id"])
                      or names.get("bulk_run_id", {}).get(row["bulk_run_id"]) or "")}
        for row in rows]}
