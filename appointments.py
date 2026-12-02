"""Recurring appointment availability rules, batch slot generation, and RFC 5545 .ics invites."""

from datetime import datetime, timedelta, timezone
import json
import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


DEFAULT_RULE = {
    "days": [0, 1, 2, 3, 4],  # Mon-Fri
    "start_hour": 9,
    "end_hour": 17,
    "duration_min": 30,
    "buffer_min": 15,
    "days_ahead": 14,
    "timezone": "America/Chicago",
    "external_url": "",
}


def get_rule(desk):
    row = None
    try:
        with desk.db() as db:
            row = db.execute("SELECT * FROM availability_rules WHERE id=1").fetchone()
    except Exception:
        row = None
    if not row:
        return {**DEFAULT_RULE, "timezone": desk.s.timezone.key}
    try:
        days = json.loads(row["days_json"] or "[0,1,2,3,4]")
    except Exception:
        days = list(DEFAULT_RULE["days"])
    return {
        "days": days,
        "start_hour": int(row["start_hour"]),
        "end_hour": int(row["end_hour"]),
        "duration_min": int(row["duration_min"]),
        "buffer_min": int(row["buffer_min"]),
        "days_ahead": int(row["days_ahead"]),
        "timezone": row["timezone"] or desk.s.timezone.key,
        "external_url": row["external_url"] or "",
        "updated": int(row["updated"] or 0),
    }


def save_rule(desk, data, field_validator, number_validator, invalid_cls):
    days = data.get("days", DEFAULT_RULE["days"])
    if not isinstance(days, list) or not 1 <= len(days) <= 7 or any(type(d) is not int or d not in range(7) for d in days):
        raise invalid_cls("Choose at least one weekday (Mon–Sun).")
    days = sorted(set(days))
    start_hour = number_validator({"start_hour": 9, **data}, "start_hour", 0, 22)
    end_hour = number_validator({"end_hour": 17, **data}, "end_hour", 1, 23)
    if start_hour >= end_hour:
        raise invalid_cls("End hour must be after start hour.")
    duration_min = number_validator({"duration_min": 30, **data}, "duration_min", 15, 120)
    buffer_min = number_validator({"buffer_min": 15, **data}, "buffer_min", 0, 60)
    days_ahead = number_validator({"days_ahead": 14, **data}, "days_ahead", 1, 90)
    tz_name = field_validator({"timezone": desk.s.timezone.key, **data}, "timezone", 64)
    try:
        ZoneInfo(tz_name)
    except (ValueError, ZoneInfoNotFoundError) as exc:
        raise invalid_cls("Choose a valid timezone.") from exc
    external_url = field_validator({"external_url": "", **data}, "external_url", 300, False)
    if external_url and not external_url.startswith(("https://", "http://")):
        raise invalid_cls("External booking link must start with https://.")
    stamp = int(time.time())
    with desk.db(True) as db:
        db.execute(
            """INSERT INTO availability_rules(id, days_json, start_hour, end_hour, duration_min, buffer_min, days_ahead, timezone, external_url, updated)
               VALUES (1,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(id) DO UPDATE SET
                 days_json=excluded.days_json, start_hour=excluded.start_hour, end_hour=excluded.end_hour,
                 duration_min=excluded.duration_min, buffer_min=excluded.buffer_min, days_ahead=excluded.days_ahead,
                 timezone=excluded.timezone, external_url=excluded.external_url, updated=excluded.updated""",
            (json.dumps(days), start_hour, end_hour, duration_min, buffer_min, days_ahead, tz_name, external_url, stamp),
        )
    return get_rule(desk)


def generate_slots(desk, data=None, field_validator=None, number_validator=None, invalid_cls=ValueError):
    if data and field_validator and number_validator:
        rule = save_rule(desk, data, field_validator, number_validator, invalid_cls)
    else:
        rule = get_rule(desk)
    tz = ZoneInfo(rule["timezone"])
    now_ts = int(time.time())
    local_now = datetime.fromtimestamp(now_ts, tz)
    step = timedelta(minutes=rule["duration_min"] + rule["buffer_min"])
    duration = timedelta(minutes=rule["duration_min"])
    candidates = []
    for day_offset in range(rule["days_ahead"] + 1):
        day = (local_now + timedelta(days=day_offset)).date()
        if day.weekday() not in rule["days"]:
            continue
        cursor = datetime(day.year, day.month, day.day, rule["start_hour"], 0, tzinfo=tz)
        end_dt = datetime(day.year, day.month, day.day, rule["end_hour"], 0, tzinfo=tz)
        while cursor + duration <= end_dt:
            ts = int(cursor.timestamp())
            if ts > now_ts + 900:  # At least 15 min from now
                candidates.append(ts)
            cursor += step
            if len(candidates) >= 400:
                break
        if len(candidates) >= 400:
            break
    created = 0
    with desk.db(True) as db:
        for ts in candidates:
            cur = db.execute("INSERT OR IGNORE INTO slots(starts) VALUES (?)", (ts,))
            if cur.rowcount:
                created += 1
    return {"created": created, "rule": rule}


def build_ics(business, starts_ts, duration_min=30, attendee_email="", attendee_name="", location="", uid_suffix="slot"):
    """Generate a valid RFC 5545 .ics calendar invite."""
    start_dt = datetime.fromtimestamp(int(starts_ts), timezone.utc)
    end_dt = start_dt + timedelta(minutes=max(15, int(duration_min or 30)))
    stamp_dt = datetime.now(timezone.utc)

    def fmt(dt):
        return dt.strftime("%Y%m%dT%H%M%SZ")

    def esc(text):
        return (str(text or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n"))

    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//GD Enhance CRM//Appointments//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:REQUEST",
        "BEGIN:VEVENT",
        f"UID:{uid_suffix}-{int(starts_ts)}@gdenhance.local",
        f"DTSTAMP:{fmt(stamp_dt)}",
        f"DTSTART:{fmt(start_dt)}",
        f"DTEND:{fmt(end_dt)}",
        f"SUMMARY:{esc(business)} — Appointment",
        f"DESCRIPTION:{esc('Confirmed appointment with ' + business + (f' for {attendee_name}' if attendee_name else ''))}",
    ]
    if location:
        lines.append(f"LOCATION:{esc(location)}")
    if attendee_email:
        cn = f";CN={esc(attendee_name)}" if attendee_name else ""
        lines.append(f"ATTENDEE{cn}:mailto:{attendee_email}")
    lines.extend([
        "STATUS:CONFIRMED",
        "END:VEVENT",
        "END:VCALENDAR",
        "",
    ])
    return "\r\n".join(lines)
