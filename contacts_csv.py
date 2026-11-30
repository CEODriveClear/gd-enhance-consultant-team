"""CSV parsing used by both sample imports and streaming customer uploads."""

import csv
from dataclasses import dataclass
from datetime import datetime, timezone
import time



@dataclass(frozen=True)
class ContactRecord:
    name: str
    company: str
    channels: tuple
    niche: str = ""
    location: str = ""


COLUMN_ALIASES = {
    "name": "full_name", "email_address": "email", "e_mail": "email",
    "phone_number": "phone", "mobile": "phone", "mobile_phone": "phone",
    "company_name": "company", "business": "company",
}


def contact_rows(stream, field, read_date, address_for, invalid, yes):
    reader = csv.DictReader(stream, strict=True)
    try:
        header = reader.fieldnames or []
    except csv.Error as exc:
        raise invalid("The CSV header could not be read.") from exc
    keys = [key.strip().lower().replace(" ", "_").replace("-", "_") for key in header]
    keys = [COLUMN_ALIASES.get(key, key) for key in keys]
    if len(set(keys)) != len(keys) or not set(keys) & {"phone", "email"}:
        raise invalid("Include an email or phone column and use a different header for each column.")
    reader.fieldnames = keys
    try:
        for index, row in enumerate(reader, 2):
            if None in row or any(value is None for value in row.values()):
                yield None, [f"Record {index}: column count differs from header."]
                continue
            contacts, errors = [], []
            try:
                name = field(row, "first_name", 80, False)
                last_name = field(row, "last_name", 80, False)
                company = field(row, "company", 160, False)
                full_name = field(row, "full_name", 160, False)
                niche = " ".join((row.get("niche") or row.get("industry") or "").split())[:120]
                location = " ".join(row.get("location", "").split())[:180]
                if any(c in value for c in "\r\n" for value in (name, last_name, company, full_name)):
                    raise invalid("Name and company must be on a single line.")
                first_name = name or (full_name.split()[0] if full_name else "")
            except invalid as exc:
                yield None, [f"Record {index}: {exc}"]
                continue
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
                    contacts.append((channel, address_for(channel, row[addr_key]), first_name, consent, source, date))
                except invalid as exc:
                    errors.append(f"Record {index}, {channel}: {exc}")
            if not contacts and not errors:
                errors.append(f"Record {index}: no email or phone number.")
            person = full_name or " ".join(value for value in (name, last_name) if value)
            yield ContactRecord(person, company, tuple(contacts), niche, location) if contacts else None, errors
    except csv.Error as exc:
        raise invalid("The CSV could not be read. Check quoting and field lengths.") from exc


def write_contacts(db, list_name, rows):
    db.execute("INSERT OR IGNORE INTO lists(name) VALUES (?)", (list_name,))
    list_id = db.execute("SELECT id FROM lists WHERE name=?", (list_name,)).fetchone()["id"]
    stamp = int(time.time())
    for record in rows:
        contact_ids = []
        for row in record.channels:
            contact = db.execute(
                """INSERT INTO contacts(channel,address,name,opted_in,consent_source,consent_at)
                   VALUES (?,?,?,?,?,?) ON CONFLICT(channel,address) DO UPDATE SET
                   name=CASE WHEN excluded.name!='' THEN excluded.name ELSE contacts.name END,
                   opted_in=MAX(contacts.opted_in,excluded.opted_in),
                   consent_source=CASE WHEN excluded.consent_at>contacts.consent_at
                                  THEN excluded.consent_source ELSE contacts.consent_source END,
                   consent_at=MAX(contacts.consent_at,excluded.consent_at)
                   RETURNING id""", row,
            ).fetchone()["id"]
            db.execute("INSERT OR IGNORE INTO list_members VALUES (?,?)", (list_id, contact))
            contact_ids.append(contact)
        attach_prospect(db, record, contact_ids, stamp)


def attach_prospect(db, record, contact_ids, stamp):
    values = ",".join("?" for _ in contact_ids)
    existing = [row[0] for row in db.execute(
        f"SELECT DISTINCT prospect_id FROM prospect_channels WHERE contact_id IN ({values})", contact_ids,
    )]
    if len(existing) > 1:
        # Repeated, shared addresses can belong to separate people. Preserve
        # existing histories instead of joining two independently tracked records.
        return
    if existing:
        prospect = existing[0]
        db.execute(
            """UPDATE prospects SET name=COALESCE(NULLIF(?,''),name),
               company=COALESCE(NULLIF(?,''),company) WHERE id=?""",
            (record.name, record.company, prospect),
        )
    else:
        prospect = db.execute(
            "INSERT INTO prospects(name,company,created) VALUES (?,?,?)",
            (record.name, record.company, stamp),
        ).lastrowid
    db.executemany(
        "INSERT OR IGNORE INTO prospect_channels VALUES (?,?)", [(contact, prospect) for contact in contact_ids],
    )
    if record.niche or record.location:
        db.execute("""
            INSERT INTO prospect_profiles(prospect_id,niche,location) VALUES (?,?,?)
            ON CONFLICT(prospect_id) DO UPDATE SET
                niche=COALESCE(NULLIF(prospect_profiles.niche,''),excluded.niche),
                location=COALESCE(NULLIF(prospect_profiles.location,''),excluded.location)
            """, (prospect, record.niche, record.location),
        )


def mark_import(db, job_id, status, detail=""):
    db.execute("UPDATE imports SET status=?,detail=?,updated=? WHERE id=?",
               (status, detail, int(time.time()), job_id))
