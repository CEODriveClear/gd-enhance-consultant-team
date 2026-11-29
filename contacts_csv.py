"""CSV parsing used by both sample imports and streaming customer uploads."""

import csv
from datetime import datetime, timezone
import time


def contact_rows(stream, field, read_date, address_for, invalid, yes):
    reader = csv.DictReader(stream, strict=True)
    try:
        header = reader.fieldnames or []
    except csv.Error as exc:
        raise invalid("The CSV header could not be read.") from exc
    required = {"first_name", "consent_source", "consent_at"}
    if len(set(header)) != len(header) or not required.issubset(header) or not set(header) & {"phone", "email"}:
        raise invalid("Use the template headers, with phone, email or both.")
    try:
        for index, row in enumerate(reader, 2):
            if None in row or any(value is None for value in row.values()):
                yield [], [f"Record {index}: column count differs from header."]
                continue
            contacts, errors = [], []
            for channel, addr_key, consent_key in (
                ("sms", "phone", "sms_opt_in"), ("email", "email", "email_opt_in"),
            ):
                if not row.get(addr_key, "").strip():
                    continue
                try:
                    marker = row.get(consent_key, "").strip().lower()
                    if marker not in yes | {"", "no", "false", "0"}:
                        raise invalid(f"Use yes or no for {consent_key}.")
                    consent = marker in yes
                    source = field(row, "consent_source", 240) if consent else ""
                    date = ""
                    if consent:
                        stamp = read_date(field(row, "consent_at", 50), past=True)
                        date = datetime.fromtimestamp(stamp, timezone.utc).isoformat()
                    name = field(row, "first_name", 80, False)
                    if "\n" in name or "\r" in name:
                        raise invalid("First name must be on a single line.")
                    contacts.append((channel, address_for(channel, row[addr_key]), name, consent, source, date))
                except invalid as exc:
                    errors.append(f"Record {index}, {channel}: {exc}")
            if not contacts and not errors:
                errors.append(f"Record {index}: no email or phone number.")
            yield contacts, errors
    except csv.Error as exc:
        raise invalid("The CSV could not be read. Check quoting and field lengths.") from exc


def write_contacts(db, list_name, rows):
    db.execute("INSERT OR IGNORE INTO lists(name) VALUES (?)", (list_name,))
    list_id = db.execute("SELECT id FROM lists WHERE name=?", (list_name,)).fetchone()["id"]
    for row in rows:
        contact = db.execute(
            """INSERT INTO contacts(channel,address,name,opted_in,consent_source,consent_at)
               VALUES (?,?,?,?,?,?) ON CONFLICT(channel,address) DO UPDATE SET
               name=CASE WHEN excluded.name!='' THEN excluded.name ELSE contacts.name END,
               opted_in=MAX(contacts.opted_in,excluded.opted_in),
               consent_source=CASE WHEN excluded.consent_at>contacts.consent_at
                              THEN excluded.consent_source ELSE contacts.consent_source END,
               consent_at=MAX(contacts.consent_at,excluded.consent_at)
               RETURNING id""", row,
        ).fetchone()
        db.execute("INSERT OR IGNORE INTO list_members VALUES (?,?)", (list_id, contact["id"]))


def mark_import(db, job_id, status, detail=""):
    db.execute("UPDATE imports SET status=?,detail=?,updated=? WHERE id=?",
               (status, detail, int(time.time()), job_id))
