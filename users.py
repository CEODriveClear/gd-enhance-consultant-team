"""Multi-user team accounts, authentication, personal profiles, and sprint leaderboard."""

import json
import re
import time

from security import hash_password, verify_password

ROLES = frozenset({"admin", "rep", "supervisor", "editor"})
STUDIO_ROLES = frozenset({"admin", "supervisor", "editor"})
CRM_ROLES = frozenset({"admin", "rep"})
USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{1,39}$")


def list_users(desk):
    with desk.db() as db:
        rows = db.execute(
            """SELECT id, username, email, name, role, sub_role, whatsapp_phone, avatar_url,
                      weekly_capacity_hours, timezone, ct_agent_id, signature_json, active, created
               FROM users ORDER BY role='admin' DESC, role='supervisor' DESC, name COLLATE NOCASE, username"""
        ).fetchall()
    out = []
    for row in rows:
        item = dict(row)
        item["active"] = bool(item["active"])
        item["weekly_capacity_hours"] = float(item.get("weekly_capacity_hours") or 40.0)
        try:
            item["signature"] = json.loads(item.pop("signature_json") or "{}")
        except Exception:
            item["signature"] = {}
        out.append(item)
    return out


def authenticate_user(desk, username, password):
    uname = (username or "").strip().lower()
    if not uname or not password:
        return None
    with desk.db() as db:
        row = db.execute(
            """SELECT id, username, email, name, role, sub_role, password_hash, ct_agent_id, active
               FROM users WHERE lower(username)=?""",
            (uname,),
        ).fetchone()
    if not row or not row["active"]:
        return None
    if verify_password(password, row["password_hash"]):
        return {
            "id": row["id"],
            "username": row["username"],
            "email": row["email"],
            "name": row["name"] or row["username"],
            "role": row["role"],
            "sub_role": row["sub_role"] or "",
            "ct_agent_id": row["ct_agent_id"] or "",
        }
    return None


def create_user(desk, data, field_validator, address_validator, invalid_cls):
    username = field_validator(data, "username", 40).strip().lower()
    if username == "admin":
        raise invalid_cls("The username 'admin' is reserved for the workspace owner.")
    if not USERNAME_RE.fullmatch(username):
        raise invalid_cls("Username must be 2–40 lowercase letters, numbers, dots, underscores, or hyphens.")
    name = field_validator(data, "name", 100)
    raw_email = field_validator(data, "email", 254, False)
    email = address_validator("email", raw_email) if raw_email else ""
    role = field_validator({"role": "rep", **data}, "role", 20).lower()
    if role not in ROLES:
        raise invalid_cls("Role must be admin, rep, supervisor, or editor.")
    sub_role = field_validator(data, "sub_role", 60, False)
    whatsapp_phone = field_validator(data, "whatsapp_phone", 40, False)
    avatar_url = field_validator(data, "avatar_url", 500, False)
    tz = field_validator({"timezone": "America/Chicago", **data}, "timezone", 64, False) or "America/Chicago"
    try:
        cap_hours = float(data.get("weekly_capacity_hours", 40.0))
        if not 1.0 <= cap_hours <= 168.0:
            cap_hours = 40.0
    except (TypeError, ValueError):
        cap_hours = 40.0
    password = data.get("password")
    if not isinstance(password, str) or len(password) < 8 or len(password) > 200:
        raise invalid_cls("Password must be at least 8 characters long.")
    ct_agent_id = field_validator(data, "ct_agent_id", 40, False)
    sig_raw = data.get("signature") if isinstance(data.get("signature"), dict) else {}
    sig_json = json.dumps({
        "name": str(sig_raw.get("name") or name)[:120],
        "title": str(sig_raw.get("title") or "")[:140],
        "phone": str(sig_raw.get("phone") or "")[:60],
    })
    stamp = int(time.time())
    pw_hash = hash_password(password)
    with desk.db(True) as db:
        existing = db.execute("SELECT 1 FROM users WHERE lower(username)=?", (username,)).fetchone()
        if existing:
            raise invalid_cls(f"Username '{username}' already exists.")
        uid = db.execute(
            """INSERT INTO users(username, email, name, role, sub_role, whatsapp_phone, avatar_url,
                                 weekly_capacity_hours, timezone, password_hash, ct_agent_id, signature_json, active, created)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,1,?)""",
            (username, email, name, role, sub_role, whatsapp_phone, avatar_url,
             cap_hours, tz, pw_hash, ct_agent_id, sig_json, stamp),
        ).lastrowid
    return {"id": uid, "users": list_users(desk)}


def update_user(desk, data, field_validator, number_validator, address_validator, invalid_cls):
    uid = number_validator(data, "id")
    with desk.db(True) as db:
        row = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        if not row:
            raise invalid_cls("Team member not found.")
        name = field_validator({"name": row["name"], **data}, "name", 100)
        raw_email = field_validator({"email": row["email"], **data}, "email", 254, False)
        email = address_validator("email", raw_email) if raw_email else ""
        role = field_validator({"role": row["role"], **data}, "role", 20).lower()
        if role not in ROLES:
            raise invalid_cls("Role must be admin, rep, supervisor, or editor.")
        sub_role = field_validator({"sub_role": row["sub_role"], **data}, "sub_role", 60, False)
        whatsapp_phone = field_validator({"whatsapp_phone": row["whatsapp_phone"], **data}, "whatsapp_phone", 40, False)
        avatar_url = field_validator({"avatar_url": row["avatar_url"], **data}, "avatar_url", 500, False)
        tz = field_validator({"timezone": row["timezone"] or "America/Chicago", **data}, "timezone", 64, False) or "America/Chicago"
        try:
            cap_hours = float(data.get("weekly_capacity_hours", row["weekly_capacity_hours"] or 40.0))
            if not 1.0 <= cap_hours <= 168.0:
                cap_hours = float(row["weekly_capacity_hours"] or 40.0)
        except (TypeError, ValueError):
            cap_hours = float(row["weekly_capacity_hours"] or 40.0)
        ct_agent_id = field_validator({"ct_agent_id": row["ct_agent_id"], **data}, "ct_agent_id", 40, False)
        active = 1 if data.get("active", bool(row["active"])) else 0
        pw_hash = row["password_hash"]
        new_pw = data.get("password")
        if isinstance(new_pw, str) and new_pw:
            if len(new_pw) < 8 or len(new_pw) > 200:
                raise invalid_cls("New password must be at least 8 characters long.")
            pw_hash = hash_password(new_pw)
        db.execute(
            """UPDATE users
               SET name=?, email=?, role=?, sub_role=?, whatsapp_phone=?, avatar_url=?,
                   weekly_capacity_hours=?, timezone=?, password_hash=?, ct_agent_id=?, active=?
               WHERE id=?""",
            (name, email, role, sub_role, whatsapp_phone, avatar_url,
             cap_hours, tz, pw_hash, ct_agent_id, active, uid),
        )
        if not active:
            db.execute("DELETE FROM sessions WHERE user_id=?", (uid,))
    return {"id": uid, "users": list_users(desk)}


def delete_user(desk, data, number_validator, invalid_cls):
    uid = number_validator(data, "id")
    with desk.db(True) as db:
        if not db.execute("DELETE FROM users WHERE id=?", (uid,)).rowcount:
            raise invalid_cls("Team member not found.")
        db.execute("DELETE FROM sessions WHERE user_id=?", (uid,))
    return {"ok": True, "users": list_users(desk)}


def leaderboard(db):
    """Compute rep performance leaderboard fast via prospect_scale read models + partial deal index."""
    import prospect_scale as scale

    deals_by_rep = {}
    for drow in db.execute(
        """SELECT COALESCE(NULLIF(TRIM(pp.owner),''), 'Unassigned') AS rep,
                  COALESCE(SUM(CASE WHEN p.stage='won' THEN p.deal_value_cents ELSE 0 END), 0) AS won_cents,
                  COALESCE(SUM(CASE WHEN COALESCE(p.stage,'') NOT IN ('won','lost') THEN p.deal_value_cents ELSE 0 END), 0) AS pipeline_cents
           FROM prospects p
           LEFT JOIN prospect_profiles pp ON pp.prospect_id=p.id
           WHERE p.deal_value_cents > 0
           GROUP BY lower(COALESCE(NULLIF(TRIM(pp.owner),''), 'Unassigned'))"""
    ).fetchall():
        deals_by_rep[drow["rep"].lower()] = (int(drow["won_cents"] or 0), int(drow["pipeline_cents"] or 0))

    if scale.ready(db):
        def _load_scale_rows():
            return [
                dict(r)
                for r in db.execute(
                    """SELECT COALESCE(NULLIF(TRIM(d.owner),''), 'Unassigned') AS rep,
                              SUM(t.total) AS prospects,
                              SUM(CASE WHEN t.called=1 THEN t.total ELSE 0 END) AS calls,
                              SUM(CASE WHEN t.stage='booked' THEN t.total ELSE 0 END) AS booked,
                              SUM(CASE WHEN t.stage='won' THEN t.total ELSE 0 END) AS won
                       FROM scale_totals t
                       JOIN scale_dimensions d ON d.id=t.dimension
                       WHERE t.list_id=0
                       GROUP BY lower(COALESCE(NULLIF(TRIM(d.owner),''), 'Unassigned'))
                       ORDER BY won DESC, booked DESC, calls DESC, prospects DESC
                       LIMIT 12"""
                ).fetchall()
            ]
        rows = scale.cached(db, "leaderboard_scale", (), _load_scale_rows)
        out = []
        for r in rows:
            if r["rep"] == "Unassigned" and len(rows) > 1:
                continue
            won_c, pipe_c = deals_by_rep.get(r["rep"].lower(), (0, 0))
            out.append({
                "rep": r["rep"],
                "prospects": int(r["prospects"] or 0),
                "calls": int(r["calls"] or 0),
                "booked": int(r["booked"] or 0),
                "won": int(r["won"] or 0),
                "won_cents": won_c,
                "pipeline_cents": pipe_c,
            })
        out.sort(key=lambda x: (x["won_cents"], x["booked"], x["calls"], x["prospects"]), reverse=True)
        return out

    rows = db.execute(
        """SELECT COALESCE(NULLIF(TRIM(pp.owner),''), 'Unassigned') AS rep,
                  COUNT(*) AS prospects,
                  SUM(CASE WHEN EXISTS(SELECT 1 FROM prospect_events e WHERE e.prospect_id=p.id AND e.kind='call')
                           THEN 1 ELSE 0 END) AS calls,
                  SUM(CASE WHEN COALESCE(p.stage,'')='booked'
                             OR EXISTS(SELECT 1 FROM prospect_channels pc JOIN slots s ON s.contact_id=pc.contact_id
                                       WHERE pc.prospect_id=p.id AND s.booked IS NOT NULL)
                           THEN 1 ELSE 0 END) AS booked,
                  SUM(CASE WHEN p.stage='won' THEN 1 ELSE 0 END) AS won
           FROM prospects p
           LEFT JOIN prospect_profiles pp ON pp.prospect_id=p.id
           GROUP BY lower(COALESCE(NULLIF(TRIM(pp.owner),''), 'Unassigned'))
           ORDER BY booked DESC, calls DESC, prospects DESC
           LIMIT 12"""
    ).fetchall()
    out = []
    for r in rows:
        if r["rep"] == "Unassigned" and len(rows) > 1:
            continue
        won_c, pipe_c = deals_by_rep.get(r["rep"].lower(), (0, 0))
        out.append({**dict(r), "won_cents": won_c, "pipeline_cents": pipe_c})
    out.sort(key=lambda x: (x["won_cents"], x["booked"], x["calls"], x["prospects"]), reverse=True)
    return out
