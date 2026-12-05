"""Phone-number directory, bulk SMS consent, and one-to-one texts.

Every phone number imported from a CSV is stored as an ``sms`` contact. This module
lists those numbers for the Prospects "Phone numbers" tab, records documented
permission in bulk, and queues individual texts from the Unibox.
"""

from datetime import datetime, timezone

import prospects
from desk import Invalid, address_for, field, now, number, read_date

PAGE_SIZE = 50
STATUS_SQL = {
    "ready": "c.suppressed=0 AND c.opted_in=1",
    "needs_consent": "c.suppressed=0 AND c.opted_in=0",
    "opted_out": "c.suppressed!=0",
}
SOURCE = """FROM contacts c
    LEFT JOIN prospect_channels pc ON pc.contact_id=c.id
    LEFT JOIN prospects p ON p.id=pc.prospect_id"""


def promote_stored_phones(db):
    """Turn numbers saved on email contacts into textable numbers on the same prospect and lists.

    Numbers typed into a prospect or the Inbox are stored on the email contact's ``phone``
    column; campaigns and the Phone numbers tab read ``sms`` contacts. This links the two.
    """
    valid = "c.phone GLOB '+[1-9]*' AND length(c.phone) BETWEEN 9 AND 16 AND substr(c.phone,2) NOT GLOB '*[^0-9]*'"
    created = db.execute(
        f"""INSERT INTO contacts(channel,address,name,opted_in,consent_source,consent_at)
            SELECT 'sms',c.phone,MIN(c.name),0,'','' FROM contacts c
            WHERE c.channel='email' AND {valid}
              AND NOT EXISTS(SELECT 1 FROM contacts s WHERE s.channel='sms' AND s.address=c.phone)
            GROUP BY c.phone""",
    ).rowcount
    db.execute(
        f"""INSERT OR IGNORE INTO prospect_channels(contact_id,prospect_id)
            SELECT s.id,MIN(pc.prospect_id) FROM contacts c
            JOIN prospect_channels pc ON pc.contact_id=c.id
            JOIN contacts s ON s.channel='sms' AND s.address=c.phone
            WHERE c.channel='email' AND {valid} GROUP BY s.id""",
    )
    db.execute(
        f"""INSERT OR IGNORE INTO list_members(list_id,contact_id)
            SELECT DISTINCT lm.list_id,s.id FROM contacts c
            JOIN list_members lm ON lm.contact_id=c.id
            JOIN contacts s ON s.channel='sms' AND s.address=c.phone
            WHERE c.channel='email' AND {valid}""",
    )
    return created


def _scope(data):
    clauses, params = ["c.channel='sms'"], []
    list_id = number({"list_id": 0, **data}, "list_id", 0)
    if list_id:
        clauses.append("EXISTS(SELECT 1 FROM list_members lm WHERE lm.list_id=? AND lm.contact_id=c.id)")
        params.append(list_id)
    return clauses, params, list_id


def _search(data):
    q = field(data, "q", 120, False).strip()
    if not q:
        return [], []
    digits = "".join(ch for ch in q if ch.isdigit())
    needle = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    terms = ["c.name LIKE ? ESCAPE '\\'", "p.name LIKE ? ESCAPE '\\'", "p.company LIKE ? ESCAPE '\\'"]
    params = [needle, needle, needle]
    if len(digits) >= 3:
        terms.append("c.address LIKE ?")
        params.append("%" + digits + "%")
    return ["(" + " OR ".join(terms) + ")"], params


def summary(desk, data=None):
    data = data or {}
    clauses, params, _ = _scope(data)
    where = " WHERE " + " AND ".join(clauses)
    with desk.db() as db:
        row = db.execute(
            f"""SELECT COUNT(*) AS total,
                       COUNT(*) FILTER (WHERE {STATUS_SQL['ready']}) AS ready,
                       COUNT(*) FILTER (WHERE {STATUS_SQL['needs_consent']}) AS needs_consent,
                       COUNT(*) FILTER (WHERE {STATUS_SQL['opted_out']}) AS opted_out,
                       COUNT(DISTINCT pc.prospect_id) AS prospects
                FROM contacts c LEFT JOIN prospect_channels pc ON pc.contact_id=c.id{where}""", params,
        ).fetchone()
        activity = db.execute(
            f"""SELECT COUNT(DISTINCT m.contact_id) FILTER (WHERE m.kind!='inbound' AND m.status='accepted') AS texted,
                       COUNT(DISTINCT m.contact_id) FILTER (WHERE m.kind='inbound') AS replied
                FROM messages m JOIN contacts c ON c.id=m.contact_id{where}""", params,
        ).fetchone()
        lists = db.execute(
            """SELECT l.id,l.name,
                      (SELECT COUNT(*) FROM list_members lm JOIN contacts c ON c.id=lm.contact_id
                       WHERE lm.list_id=l.id AND c.channel='sms') AS phones,
                      (SELECT COUNT(*) FROM list_members lm JOIN contacts c ON c.id=lm.contact_id
                       WHERE lm.list_id=l.id AND c.channel='sms' AND c.opted_in=1 AND c.suppressed=0) AS ready
               FROM lists l ORDER BY l.name COLLATE NOCASE""",
        ).fetchall()
    s = desk.s
    return {
        **dict(row), **dict(activity),
        "lists": [dict(item) for item in lists],
        "sms_ready": not s.live or s.sms_ready,
        "demo": not s.live,
        "business": s.business,
    }


def directory(desk, data):
    clauses, params, _ = _scope(data)
    extra, extra_params = _search(data)
    clauses += extra
    params += extra_params
    status = field(data, "status", 20, False)
    if status:
        if status not in STATUS_SQL:
            raise Invalid("Choose a valid texting status.")
        clauses.append(STATUS_SQL[status])
    offset = number({"offset": 0, **data}, "offset", 0, 10_000_000)
    where = " WHERE " + " AND ".join(clauses)
    with desk.db() as db:
        total = db.execute(f"SELECT COUNT(*) {SOURCE}{where}", params).fetchone()[0]
        rows = db.execute(
            f"""SELECT c.id,c.address,c.name,c.opted_in,c.suppressed,c.consent_source,c.consent_at,
                       p.id AS prospect_id,COALESCE(p.name,'') AS prospect_name,COALESCE(p.company,'') AS company,
                       (SELECT GROUP_CONCAT(l.name,', ') FROM list_members lm JOIN lists l ON l.id=lm.list_id
                        WHERE lm.contact_id=c.id) AS lists,
                       (SELECT MAX(m.created) FROM messages m WHERE m.contact_id=c.id AND m.kind!='inbound') AS last_sent,
                       (SELECT MAX(m.created) FROM messages m WHERE m.contact_id=c.id AND m.kind='inbound') AS last_reply
                {SOURCE}{where}
                ORDER BY COALESCE(NULLIF(p.name,''),NULLIF(c.name,''),p.company,c.address) COLLATE NOCASE,c.id
                LIMIT ? OFFSET ?""", (*params, PAGE_SIZE, offset),
        ).fetchall()
    records = []
    for row in rows:
        name = prospects.known_name(row["prospect_name"]) or prospects.known_name(row["name"])
        records.append({
            "id": row["id"], "phone": row["address"], "name": name,
            "company": prospects.known_name(row["company"]), "prospect_id": row["prospect_id"],
            "status": "opted_out" if row["suppressed"] else "ready" if row["opted_in"] else "needs_consent",
            "consent_source": row["consent_source"], "consent_at": row["consent_at"],
            "lists": row["lists"] or "", "last_sent": row["last_sent"], "last_reply": row["last_reply"],
        })
    return {"phones": records, "total": total, "offset": offset, "page_size": PAGE_SIZE,
            "next": offset + PAGE_SIZE if offset + PAGE_SIZE < total else None}


def _consent_stamp(data):
    raw = field(data, "consent_at", 50, False)
    stamp = read_date(raw, past=True) if raw else now()
    return datetime.fromtimestamp(stamp, timezone.utc).isoformat()


def record_consent(desk, data):
    """Mark many numbers as opted in, with the documented source the team attests to."""
    if data.get("confirm_consent") is not True:
        raise Invalid("Confirm that these people gave you permission to text them.")
    source = field(data, "source", 240)
    date = _consent_stamp(data)
    clauses, params = ["c.channel='sms'", "c.suppressed=0", "c.opted_in=0"], []
    ids = data.get("ids")
    if ids is not None:
        if not isinstance(ids, list) or not ids or len(ids) > 10000 or any(type(x) is not int or x < 1 for x in ids):
            raise Invalid("Choose the phone numbers to update.")
        clauses.append(f"c.id IN ({','.join('?' for _ in ids)})")
        params += ids
    elif data.get("all") is True:
        scope, scope_params, _ = _scope(data)
        clauses += scope[1:]
        params += scope_params
    else:
        raise Invalid("Choose the phone numbers to update.")
    with desk.db(True) as db:
        updated = db.execute(
            f"""UPDATE contacts SET opted_in=1,consent_source=?,consent_at=?
                WHERE id IN (SELECT c.id FROM contacts c WHERE {' AND '.join(clauses)})""",
            (source, date, *params),
        ).rowcount
    desk.bump_event("contacts")
    return {"updated": updated}


def lookup(desk, data):
    raw = field(data, "phone", 40, False)
    try:
        phone = address_for("sms", raw)
    except Invalid:
        return {"valid": False, "found": False}
    with desk.db() as db:
        row = db.execute(
            f"""SELECT c.id,c.name,c.opted_in,c.suppressed,COALESCE(p.name,'') AS prospect_name,
                       COALESCE(p.company,'') AS company {SOURCE} WHERE c.channel='sms' AND c.address=?""", (phone,),
        ).fetchone()
    if not row:
        return {"valid": True, "found": False, "phone": phone}
    return {"valid": True, "found": True, "phone": phone, "contact_id": row["id"],
            "name": prospects.known_name(row["prospect_name"]) or prospects.known_name(row["name"]),
            "company": prospects.known_name(row["company"]),
            "status": "opted_out" if row["suppressed"] else "ready" if row["opted_in"] else "needs_consent"}


def compose(desk, data):
    """Queue an individual text to any number, creating the contact when needed."""
    phone = address_for("sms", field(data, "to", 40))
    name = field(data, "name", 120, False)
    body = field(data, "body", 1000)
    request_id = "compose-sms:" + field(data, "request_id", 80)
    s = desk.s
    if s.live and not s.sms_ready:
        raise Invalid("Connect Twilio texting first (Campaigns → Sender setup).")
    with desk.db(True) as db:
        existing = db.execute("SELECT contact_id FROM messages WHERE source_id=?", (request_id,)).fetchone()
        if existing:
            return {"contact_id": existing["contact_id"], "queued": True}
        contact = db.execute("SELECT * FROM contacts WHERE channel='sms' AND address=?", (phone,)).fetchone()
        if contact and contact["suppressed"]:
            raise Invalid("This number replied STOP and can't be texted.")
        if not (contact and contact["opted_in"]):
            if data.get("confirm_consent") is not True:
                raise Invalid("This number hasn't opted in yet. Confirm you have permission to text them.")
            source = field({"source": "Permission confirmed in Unibox", **data}, "source", 240)
            date = datetime.now(timezone.utc).isoformat()
            if contact:
                db.execute("UPDATE contacts SET opted_in=1,consent_source=?,consent_at=? WHERE id=?",
                           (source, date, contact["id"]))
            else:
                db.execute(
                    """INSERT INTO contacts(channel,address,name,opted_in,consent_source,consent_at)
                       VALUES ('sms',?,?,1,?,?)""", (phone, name, source, date),
                )
            contact = db.execute("SELECT * FROM contacts WHERE channel='sms' AND address=?", (phone,)).fetchone()
        contact_id = contact["id"]
        if name and not (contact["name"] or "").strip():
            db.execute("UPDATE contacts SET name=? WHERE id=?", (name, contact_id))
        queued = desk.make_message(db, contact_id, None, "manual", body)
        db.execute("UPDATE messages SET source_id=? WHERE id=?", (request_id, queued))
    desk.bump_event("inbox")
    return {"contact_id": contact_id, "queued": True}
