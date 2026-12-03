"""Shared campaign performance metrics.

Every campaign, whether built in the sequence builder (``campaigns`` table) or
launched from Campaign Studio / Bulk email (``bulk_runs`` table), reports the
same funnel so the Campaigns page can compare them side by side:

audience -> reached (sent) -> delivered -> opened -> replied -> booked -> closed

Rates use unique recipients where that is what people mean by the rate:

- send rate:  recipients reached / audience
- fail rate:  failed sends / send attempts (sent + failed)
- delivery rate: delivered messages / sent messages
- open rate:  recipients who opened / recipients reached
- reply rate: recipients who replied / recipients reached
- close rate: recipients closed (won or paid) / recipients reached
"""

FAIL_STATUSES = ("failed", "unknown")
FAIL_DELIVERY = ("failed", "bounced", "complained", "rejected")
BOOKED_STATUSES = ("meeting_booked", "meeting_completed")
BOOKED_STAGES = ("booked", "qualified")


def _pct(part, whole):
    return round(100.0 * part / whole, 1) if whole else 0.0


def finalize(row):
    """Add rate fields to a dict of raw counts."""
    m = {key: int(row.get(key) or 0) for key in (
        "audience", "reached", "sent", "failed", "delivered", "opened", "replied", "booked", "closed", "queued")}
    m["audience"] = max(m["audience"], m["reached"])
    m["delivered"] = min(m["delivered"], m["sent"])
    attempts = m["sent"] + m["failed"]
    m["attempts"] = attempts
    m["send_rate"] = _pct(m["reached"], m["audience"])
    m["fail_rate"] = _pct(m["failed"], attempts)
    m["delivery_rate"] = _pct(m["delivered"], m["sent"])
    m["open_rate"] = _pct(m["opened"], m["reached"])
    m["reply_rate"] = _pct(m["replied"], m["reached"])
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
                   SUM(CASE WHEN m.kind!='inbound' AND m.status='accepted'
                            AND m.delivery NOT IN {FAIL_DELIVERY} THEN 1 ELSE 0 END) AS sent,
                   SUM(CASE WHEN m.kind!='inbound' AND (m.status IN {FAIL_STATUSES}
                            OR m.delivery IN {FAIL_DELIVERY}) THEN 1 ELSE 0 END) AS failed,
                   SUM(CASE WHEN m.kind!='inbound' AND m.delivery='delivered' THEN 1 ELSE 0 END) AS delivered,
                   COUNT(DISTINCT CASE WHEN m.kind!='inbound' AND m.opened IS NOT NULL THEN m.contact_id END) AS opened,
                   COUNT(DISTINCT CASE WHEN m.kind='inbound' AND m.status!='ignored' AND m.unsubscribe=0
                         AND m.detail NOT IN ('Opted out','Contact opted out') THEN m.contact_id END) AS replied,
                   SUM(CASE WHEN m.status IN ('queued','sending') THEN 1 ELSE 0 END) AS queued
            FROM messages m WHERE m.campaign_id IS NOT NULL {where} GROUP BY m.campaign_id""",
        args,
    ).fetchall()
    result = {row["id"]: dict(row) for row in sends}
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
                   (SELECT COUNT(*) FROM bulk_attempts a WHERE a.run_id=r.id AND a.status='accepted'
                      AND a.delivery NOT IN {FAIL_DELIVERY}) AS sent,
                   (SELECT COUNT(*) FROM bulk_attempts a WHERE a.run_id=r.id
                      AND (a.status IN {FAIL_STATUSES} OR a.delivery IN {FAIL_DELIVERY})) AS failed,
                   MAX((SELECT COUNT(*) FROM bulk_attempts a WHERE a.run_id=r.id AND a.delivery='delivered'),
                       (SELECT COUNT(*) FROM messages m WHERE m.bulk_run_id=r.id AND m.delivery='delivered')) AS delivered,
                   (SELECT COUNT(DISTINCT m.contact_id) FROM messages m
                     WHERE m.bulk_run_id=r.id AND m.opened IS NOT NULL) AS opened,
                   (SELECT COUNT(*) FROM bulk_members bm WHERE bm.run_id=r.id AND bm.state!='done') AS queued
            FROM bulk_runs r {where}""",
        args,
    ).fetchall()
    result = {row["id"]: dict(row) for row in runs}
    if not result:
        return {}
    in_ids = ",".join(str(int(x)) for x in result)
    replies = db.execute(
        f"""SELECT bm.run_id AS id, COUNT(DISTINCT m.contact_id) AS replied
            FROM bulk_members bm JOIN bulk_runs r ON r.id=bm.run_id
            JOIN messages m ON m.contact_id=bm.contact_id AND m.kind='inbound' AND m.status!='ignored'
                 AND m.unsubscribe=0 AND m.detail NOT IN ('Opted out','Contact opted out') AND m.created>=r.created
            WHERE bm.run_id IN ({in_ids}) GROUP BY bm.run_id""",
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
    keys = ("audience", "reached", "sent", "failed", "delivered", "opened", "replied", "booked", "closed", "queued")
    combined = {key: sum(item.get(key, 0) for item in items) for key in keys}
    return finalize(combined)


def overview(desk):
    """Every launched campaign (sequence builder + Campaign Studio/bulk) with metrics."""
    import json
    with desk.db() as db:
        desk_stats = desk_metrics(db)
        bulk_stats = bulk_metrics(db)
        bulk_rows = db.execute(
            """SELECT r.id,r.name,r.status,r.eligible,r.starts,r.created,r.from_email,r.sender_domain,r.variant_b,
                      r.audience,
                      (SELECT MIN(due) FROM bulk_members bm WHERE bm.run_id=r.id AND bm.state='queued') AS next_send
               FROM bulk_runs r ORDER BY r.id DESC LIMIT 200""",
        ).fetchall()
    bulk = []
    for row in bulk_rows:
        item = dict(row)
        item["ab_enabled"] = bool(json.loads(item.pop("variant_b") or "{}"))
        try:
            audience = json.loads(item.pop("audience") or "{}")
        except ValueError:
            audience = {}
        item["audience_label"] = audience.get("label") or audience.get("name") or ""
        item["metrics"] = bulk_stats.get(row["id"]) or finalize({"audience": row["eligible"]})
        bulk.append(item)
    combined = list(desk_stats.values()) + [item["metrics"] for item in bulk]
    return {"campaigns": {str(key): value for key, value in desk_stats.items()},
            "bulk": bulk, "totals": totals(combined)}
