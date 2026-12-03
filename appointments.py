"""Recurring appointment availability rules, batch slot generation, and RFC 5545 .ics invites."""

from datetime import datetime, timedelta, timezone
import json
import re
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


_WEEKDAYS = {
    "monday": 0, "mon": 0,
    "tuesday": 1, "tue": 1, "tues": 1,
    "wednesday": 2, "wed": 2, "weds": 2,
    "thursday": 3, "thu": 3, "thur": 3, "thurs": 3,
    "friday": 4, "fri": 4,
    "saturday": 5, "sat": 5,
    "sunday": 6, "sun": 6,
}

_MONTHS = {
    "january": 1, "jan": 1,
    "february": 2, "feb": 2,
    "march": 3, "mar": 3,
    "april": 4, "apr": 4,
    "may": 5,
    "june": 6, "jun": 6,
    "july": 7, "jul": 7,
    "august": 8, "aug": 8,
    "september": 9, "sep": 9, "sept": 9,
    "october": 10, "oct": 10,
    "november": 11, "nov": 11,
    "december": 12, "dec": 12,
}

_TZ_ALIASES = {
    "est": "America/New_York", "edt": "America/New_York", "et": "America/New_York", "eastern": "America/New_York",
    "cst": "America/Chicago", "cdt": "America/Chicago", "ct": "America/Chicago", "central": "America/Chicago",
    "mst": "America/Denver", "mdt": "America/Denver", "mt": "America/Denver", "mountain": "America/Denver",
    "pst": "America/Los_Angeles", "pdt": "America/Los_Angeles", "pt": "America/Los_Angeles", "pacific": "America/Los_Angeles",
    "utc": "UTC", "gmt": "UTC",
}

_TIME_PART = r"(?P<hour>\d{1,2})(?::(?P<minute>\d{2}))?\s*(?P<ampm>a\.?m\.?|p\.?m\.?)?(?:\s*(?P<tz>est|edt|et|cst|cdt|ct|mst|mdt|mt|pst|pdt|pt|utc|gmt|eastern|central|mountain|pacific)\b)?"
_WD_PART = r"(?P<wd>monday|mon|tuesday|tues|tue|wednesday|weds|wed|thursday|thurs|thur|thu|friday|fri|saturday|sat|sunday|sun)"
_MON_PART = r"(?P<mon>january|jan|february|feb|march|mar|april|apr|may|june|jun|july|jul|august|aug|september|sept|sep|october|oct|november|nov|december|dec)\.?"


def _strip_quoted_reply(text):
    raw = str(text or "").replace("\r\n", "\n")
    lines = raw.split("\n")
    kept = []
    for i, line in enumerate(lines):
        trimmed = line.strip()
        if i > 0 and (
            re.match(r"^On .+wrote:\s*$", trimmed, re.IGNORECASE)
            or re.match(r"^-{3,}\s*Original Message", trimmed, re.IGNORECASE)
            or re.match(r"^From:\s+", trimmed, re.IGNORECASE)
            or (trimmed.startswith(">") and lines[i - 1].strip() == "")
        ):
            break
        kept.append(line)
    return "\n".join(kept).strip()


def _resolve_tz(tz_token, default_tz):
    if tz_token:
        zone_name = _TZ_ALIASES.get(tz_token.strip().lower())
        if zone_name:
            try:
                return ZoneInfo(zone_name)
            except Exception:
                pass
    return default_tz


def _parse_hour_minute(hour_raw, minute_raw, ampm_raw):
    hour = int(hour_raw)
    minute = int(minute_raw or 0)
    if minute < 0 or minute > 59:
        return None
    ampm = re.sub(r"[^a-z]", "", (ampm_raw or "").lower())
    if ampm == "pm":
        if not 1 <= hour <= 12:
            return None
        if hour != 12:
            hour += 12
    elif ampm == "am":
        if not 1 <= hour <= 12:
            return None
        if hour == 12:
            hour = 0
    else:
        if hour > 23:
            return None
        # Bare business-hour times like "Friday at 4" mean 4:00 PM
        if 1 <= hour <= 7:
            hour += 12
    return hour, minute


def _parse_iso_datetime(text, default_tz):
    s = (text or "").strip()
    if not s:
        return None
    m = re.search(
        r"\b(\d{4}-\d{2}-\d{2})[T\s](\d{2}:\d{2})(?::(\d{2}))?(Z|[+-]\d{2}:?\d{2})?\b",
        s,
    )
    if not m:
        return None
    date_part, hm_part, sec_part, off_part = m.groups()
    iso_str = f"{date_part}T{hm_part}:{sec_part or '00'}"
    if off_part:
        if off_part == "Z":
            iso_str += "+00:00"
        elif ":" not in off_part and len(off_part) == 5:
            iso_str += off_part[:3] + ":" + off_part[3:]
        else:
            iso_str += off_part
    try:
        dt = datetime.fromisoformat(iso_str)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=default_tz)
    return int(dt.timestamp())


def _build_date_ts(year, month, day, hour, minute, tz_obj):
    try:
        dt = datetime(year, month, day, hour, minute, tzinfo=tz_obj)
    except ValueError:
        return None
    return int(dt.timestamp())


def _extract_from_single_text(text, ref_dt, default_tz):
    if not text:
        return None

    iso_ts = _parse_iso_datetime(text, default_tz)
    if iso_ts is not None:
        return iso_ts

    # 1. Explicit Month + Day + Time (either "Dec 4 at 4pm" or "4pm on Dec 4")
    pat_mon_time = re.compile(
        rf"\b{_MON_PART}\s+(?P<day>\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s*(?P<year>20\d{{2}}))?"
        rf"(?:\s*(?:at|@|,|-|–)\s*|\s+){_TIME_PART}",
        re.IGNORECASE,
    )
    pat_time_mon = re.compile(
        rf"\b{_TIME_PART}\s+(?:on\s+)?(?:{_WD_PART},?\s+)?{_MON_PART}\s+(?P<day>\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s*(?P<year>20\d{{2}}))?\b",
        re.IGNORECASE,
    )
    for pat in (pat_mon_time, pat_time_mon):
        for m in pat.finditer(text):
            if not m.group("ampm") and not m.group("minute") and pat is pat_time_mon:
                continue
            hm = _parse_hour_minute(m.group("hour"), m.group("minute"), m.group("ampm"))
            if not hm:
                continue
            month = _MONTHS[m.group("mon").lower()]
            day = int(m.group("day"))
            year = int(m.group("year")) if m.group("year") else ref_dt.year
            tz_obj = _resolve_tz(m.group("tz"), default_tz)
            ts = _build_date_ts(year, month, day, hm[0], hm[1], tz_obj)
            if ts is not None:
                if not m.group("year") and ts < int(ref_dt.timestamp()) - 7 * 86400:
                    ts = _build_date_ts(year + 1, month, day, hm[0], hm[1], tz_obj)
                if ts is not None:
                    return ts

    # 2. Numeric MM/DD(/YYYY) + Time (e.g. "12/5 at 4pm" or "4pm on 12/5")
    pat_num_time = re.compile(
        rf"\b(?P<mon>\d{{1,2}})/(?P<day>\d{{1,2}})(?:/(?P<year>(?:20)?\d{{2}}))?"
        rf"(?:\s*(?:at|@|,|-|–)\s*|\s+){_TIME_PART}",
        re.IGNORECASE,
    )
    pat_time_num = re.compile(
        rf"\b{_TIME_PART}\s+(?:on\s+)?(?P<mon>\d{{1,2}})/(?P<day>\d{{1,2}})(?:/(?P<year>(?:20)?\d{{2}}))?\b",
        re.IGNORECASE,
    )
    for pat in (pat_num_time, pat_time_num):
        for m in pat.finditer(text):
            if not m.group("ampm") and not m.group("minute") and pat is pat_time_num:
                continue
            hm = _parse_hour_minute(m.group("hour"), m.group("minute"), m.group("ampm"))
            if not hm:
                continue
            month, day = int(m.group("mon")), int(m.group("day"))
            if not (1 <= month <= 12 and 1 <= day <= 31):
                continue
            yr_raw = m.group("year")
            year = (2000 + int(yr_raw) if len(yr_raw) == 2 else int(yr_raw)) if yr_raw else ref_dt.year
            tz_obj = _resolve_tz(m.group("tz"), default_tz)
            ts = _build_date_ts(year, month, day, hm[0], hm[1], tz_obj)
            if ts is not None:
                if not yr_raw and ts < int(ref_dt.timestamp()) - 7 * 86400:
                    ts = _build_date_ts(year + 1, month, day, hm[0], hm[1], tz_obj)
                if ts is not None:
                    return ts

    # 3. Relative day ("today" / "tomorrow") + Time
    pat_rel_time = re.compile(
        rf"\b(?P<rel>today|tomorrow)\b(?:\s*(?:at|@|,|-|–)\s*|\s+){_TIME_PART}",
        re.IGNORECASE,
    )
    pat_time_rel = re.compile(
        rf"\b{_TIME_PART}\s+(?P<rel>today|tomorrow)\b",
        re.IGNORECASE,
    )
    for pat in (pat_rel_time, pat_time_rel):
        for m in pat.finditer(text):
            if not m.group("ampm") and not m.group("minute"):
                continue
            hm = _parse_hour_minute(m.group("hour"), m.group("minute"), m.group("ampm"))
            if not hm:
                continue
            offset = 0 if m.group("rel").lower() == "today" else 1
            tz_obj = _resolve_tz(m.group("tz"), default_tz)
            local_ref = ref_dt.astimezone(tz_obj)
            target_day = (local_ref + timedelta(days=offset)).date()
            ts = _build_date_ts(target_day.year, target_day.month, target_day.day, hm[0], hm[1], tz_obj)
            if ts is not None:
                return ts

    # 4. Weekday + Time ("Friday at 4pm", "next Tuesday at 10:30am", "4pm on Friday")
    pat_wd_time = re.compile(
        rf"\b(?:(?P<qual>this|next)\s+)?{_WD_PART}\b(?:\s*(?:at|@|,|-|–)\s*|\s+){_TIME_PART}",
        re.IGNORECASE,
    )
    pat_time_wd = re.compile(
        rf"\b{_TIME_PART}\s+(?:on\s+)?(?:(?P<qual>this|next)\s+)?{_WD_PART}\b",
        re.IGNORECASE,
    )
    for pat in (pat_wd_time, pat_time_wd):
        for m in pat.finditer(text):
            # Require either am/pm, minutes, or explicit connector "at/@" so bare numbers like "Friday 3 videos" don't match
            matched_slice = m.group(0)
            if not m.group("ampm") and not m.group("minute") and not re.search(r"\b(?:at|@)\b", matched_slice, re.IGNORECASE):
                continue
            hm = _parse_hour_minute(m.group("hour"), m.group("minute"), m.group("ampm"))
            if not hm:
                continue
            target_wd = _WEEKDAYS[m.group("wd").lower()]
            tz_obj = _resolve_tz(m.group("tz"), default_tz)
            local_ref = ref_dt.astimezone(tz_obj)
            days_ahead = (target_wd - local_ref.weekday()) % 7
            qual = (m.group("qual") or "").lower()
            if days_ahead == 0:
                candidate = _build_date_ts(local_ref.year, local_ref.month, local_ref.day, hm[0], hm[1], tz_obj)
                if qual == "next" or (candidate is not None and candidate < int(ref_dt.timestamp()) - 900):
                    days_ahead = 7
            target_day = (local_ref + timedelta(days=days_ahead)).date()
            ts = _build_date_ts(target_day.year, target_day.month, target_day.day, hm[0], hm[1], tz_obj)
            if ts is not None:
                return ts

    # 5. Soft time-of-day fallback ("Friday morning" / "tomorrow afternoon")
    pat_soft = re.compile(
        rf"\b(?:(?P<qual>this|next)\s+)?(?P<daytok>today|tomorrow|monday|mon|tuesday|tues|tue|wednesday|weds|wed|thursday|thurs|thur|thu|friday|fri|saturday|sat|sunday|sun)\s+(?P<part>morning|afternoon|evening|noon)\b",
        re.IGNORECASE,
    )
    soft_hours = {"morning": 10, "noon": 12, "afternoon": 14, "evening": 17}
    m = pat_soft.search(text)
    if m:
        daytok = m.group("daytok").lower()
        hour = soft_hours[m.group("part").lower()]
        if daytok == "today":
            days_ahead = 0
        elif daytok == "tomorrow":
            days_ahead = 1
        else:
            target_wd = _WEEKDAYS[daytok]
            days_ahead = (target_wd - ref_dt.weekday()) % 7
            if days_ahead == 0 and (m.group("qual") or "").lower() == "next":
                days_ahead = 7
        target_day = (ref_dt + timedelta(days=days_ahead)).date()
        return _build_date_ts(target_day.year, target_day.month, target_day.day, hour, 0, default_tz)

    return None


def extract_meeting_timestamp(texts, ref_ts=None, tz=None):
    """Extract an epoch timestamp for a confirmed meeting from ordered candidate texts."""
    default_tz = tz or ZoneInfo(DEFAULT_RULE["timezone"])
    anchor_ts = int(ref_ts or time.time())
    ref_dt = datetime.fromtimestamp(anchor_ts, default_tz)
    min_ts = anchor_ts - 7 * 86400
    max_ts = anchor_ts + 366 * 86400
    for candidate in texts:
        if not candidate:
            continue
        ts = _extract_from_single_text(str(candidate), ref_dt, default_tz)
        if ts is not None and min_ts <= ts <= max_ts:
            return ts
    return None


def book_contact_meeting(db, contact_id, starts_ts, *, campaign_id=None, booked_at=None):
    """Idempotently book a slot in `slots` for `contact_id` at `starts_ts`."""
    starts_ts = int(starts_ts)
    stamp = int(booked_at or time.time())
    existing = db.execute(
        """SELECT id, starts FROM slots
           WHERE contact_id=? AND booked IS NOT NULL AND ABS(starts - ?) <= 900
           LIMIT 1""",
        (contact_id, starts_ts),
    ).fetchone()
    if existing:
        return {"slot_id": existing["id"], "starts": existing["starts"], "created": False}

    open_match = db.execute(
        "SELECT id, starts FROM slots WHERE starts=? AND contact_id IS NULL",
        (starts_ts,),
    ).fetchone()
    if open_match:
        db.execute(
            "UPDATE slots SET contact_id=?, campaign_id=COALESCE(campaign_id, ?), booked=? WHERE id=?",
            (contact_id, campaign_id, stamp, open_match["id"]),
        )
        slot_id, slot_ts = open_match["id"], open_match["starts"]
    else:
        slot_ts = starts_ts
        for _ in range(30):
            if not db.execute("SELECT 1 FROM slots WHERE starts=?", (slot_ts,)).fetchone():
                break
            slot_ts += 60
        cur = db.execute(
            "INSERT OR IGNORE INTO slots(starts, contact_id, campaign_id, booked) VALUES (?, ?, ?, ?)",
            (slot_ts, contact_id, campaign_id, stamp),
        )
        if not cur.rowcount:
            row = db.execute("SELECT id, starts FROM slots WHERE starts=?", (slot_ts,)).fetchone()
            return {"slot_id": row["id"] if row else None, "starts": slot_ts, "created": False}
        slot_id = cur.lastrowid

    db.execute(
        """UPDATE prospects SET stage='booked'
           WHERE id IN (SELECT prospect_id FROM prospect_channels WHERE contact_id=?)
             AND (stage IS NULL OR stage IN ('new','attempted','engaged','qualified'))""",
        (contact_id,),
    )
    return {"slot_id": slot_id, "starts": slot_ts, "created": True}


def sync_contact_meeting_slot(desk, contact_id, *, reason="", meeting_iso=""):
    """Parse meeting time from a contact's reply/reason/context and book it into `slots`."""
    with desk.db() as db:
        contact = db.execute(
            "SELECT id, lead_status_reason FROM contacts WHERE id=?",
            (contact_id,),
        ).fetchone()
        if not contact:
            return None
        inbound = db.execute(
            """SELECT id, campaign_id, subject, body, created
               FROM messages WHERE contact_id=? AND kind='inbound'
               ORDER BY id DESC LIMIT 1""",
            (contact_id,),
        ).fetchone()
        prev = None
        if inbound:
            prev = db.execute(
                """SELECT subject, COALESCE(rendered, body) AS body
                   FROM messages WHERE contact_id=? AND id<?
                   ORDER BY id DESC LIMIT 1""",
                (contact_id, inbound["id"]),
            ).fetchone()
    ref_ts = int(inbound["created"]) if inbound and inbound["created"] else int(time.time())
    inbound_body = (inbound["body"] or "") if inbound else ""
    inbound_top = _strip_quoted_reply(inbound_body)
    inbound_subject = (inbound["subject"] or "") if inbound else ""
    prev_body = _strip_quoted_reply(prev["body"] or "") if prev else ""
    stored_reason = (contact["lead_status_reason"] or "") if contact else ""

    starts_ts = extract_meeting_timestamp(
        [meeting_iso, inbound_top, reason, stored_reason, inbound_subject, prev_body, inbound_body],
        ref_ts=ref_ts,
        tz=desk.s.timezone,
    )
    if starts_ts is None:
        return None
    campaign_id = inbound["campaign_id"] if inbound else None
    with desk.db(True) as db:
        result = book_contact_meeting(db, contact_id, starts_ts, campaign_id=campaign_id)
    if result and result.get("created") and hasattr(desk, "bump_event"):
        desk.bump_event("appointment_booked")
    return result


def backfill_booked_meetings(desk):
    """Transfer any existing `meeting_booked` inbox replies into `slots` if missing."""
    try:
        with desk.db() as db:
            rows = db.execute(
                """SELECT c.id, c.lead_status_reason FROM contacts c
                   WHERE c.lead_status='meeting_booked'
                     AND NOT EXISTS (
                         SELECT 1 FROM slots s WHERE s.contact_id=c.id AND s.booked IS NOT NULL
                     )
                   LIMIT 200"""
            ).fetchall()
    except Exception:
        return 0
    booked = 0
    for row in rows:
        try:
            res = sync_contact_meeting_slot(desk, row["id"], reason=row["lead_status_reason"] or "")
            if res and res.get("created"):
                booked += 1
        except Exception:
            pass
    return booked
