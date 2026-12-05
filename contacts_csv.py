"""CSV parsing used by both sample imports and streaming customer uploads."""

import csv
from dataclasses import dataclass, field as dataclass_field
from datetime import datetime, timezone
import json
import time

from geography import locate_record
import prospect_scale as scale
from prospects import CSV_PROFILE_FIELDS, PROFILE_FIELDS, known_name
from segments import derived_fields


@dataclass(frozen=True)
class ContactRecord:
    name: str
    company: str
    channels: tuple
    niche: str = ""
    location: str = ""
    city: str = ""
    state: str = ""
    country: str = ""
    profile: dict[str, str] = dataclass_field(default_factory=dict)


COLUMN_ALIASES = {
    "name": "full_name", "contact_name": "full_name", "contact_full_name": "full_name",
    "email_address": "email", "e_mail": "email",
    "phone_number": "phone", "mobile": "phone", "mobile_phone": "phone", "mobile_number": "phone",
    "cell": "phone", "cell_phone": "phone", "cellphone": "phone", "telephone": "phone", "phone_1": "phone",
    "direct_phone": "phone", "work_phone": "phone", "sms": "phone", "text_number": "phone",
    "company_name": "company", "business": "company", "business_name": "company",
    "job_title": "title", "jobtitle": "title", "company_website": "website", "company_url": "website",
    "linked_in": "linkedin", "verification_status": "email_verification",
}

PHONE_SKIP = ("fax", "ext", "extension", "count", "employees", "zip", "postal", "id", "license", "npi")


def pick_phone_column(keys):
    """Use the best phone-like column (e.g. "Phone 1", "Direct Dial", "Company Phone") when none is named phone."""
    def score(key):
        words = [w for w in key.replace("-", "_").split("_") if w]
        if any(w in PHONE_SKIP for w in words) or key in COLUMN_ALIASES.values():
            return 0
        joined = "_".join(words)
        if "mobile" in joined or "cell" in joined:
            return 4
        if "direct" in joined and ("dial" in joined or "phone" in joined or "line" in joined):
            return 3
        if "phone" in joined or "telephone" in joined or words[:1] == ["tel"]:
            return 2 if not any(w in ("company", "office", "main", "hq", "corporate") for w in words) else 1
        return 0
    best = max(range(len(keys)), key=lambda i: score(keys[i]), default=None)
    if best is None or not score(keys[best]):
        return keys
    return [*keys[:best], "phone", *keys[best + 1:]]


PROFILE_UPSERT = f"""
    INSERT INTO prospect_profiles(prospect_id,niche,location,city,region,country,{','.join(PROFILE_FIELDS)})
    VALUES (?,?,?,?,?,?,{','.join('?' for _ in PROFILE_FIELDS)})
    ON CONFLICT(prospect_id) DO UPDATE SET
        niche=COALESCE(NULLIF(excluded.niche,''),prospect_profiles.niche),
        niche_slug=CASE WHEN excluded.niche!='' THEN excluded.niche_slug ELSE prospect_profiles.niche_slug END,
        sub_niche=CASE WHEN excluded.notes!='' THEN excluded.sub_niche ELSE prospect_profiles.sub_niche END,
        headcount=CASE WHEN excluded.notes!='' THEN excluded.headcount ELSE prospect_profiles.headcount END,
        location=COALESCE(NULLIF(prospect_profiles.location,''),excluded.location),
        {','.join(f"{key}=COALESCE(NULLIF(excluded.{key},''),prospect_profiles.{key})"
                   for key in ('city', 'region', 'country', *CSV_PROFILE_FIELDS))}
"""


def contact_rows(stream, field, read_date, address_for, invalid, yes, *, consent_confirmed):
    reader = csv.DictReader(stream, strict=True)
    try:
        header = reader.fieldnames or []
    except csv.Error as exc:
        raise invalid("The CSV header could not be read.") from exc
    keys = [key.strip().lower().replace("/", " ").replace("-", " ").replace(" ", "_") for key in header]
    keys = [COLUMN_ALIASES.get(key, key) for key in keys]
    if "phone" not in keys:
        keys = pick_phone_column(keys)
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
                niche = next((value for key in ("niche", "industry", "category")
                              if (value := " ".join(row.get(key, "").split()))), "")[:120]
                city = " ".join((row.get("city") or row.get("town") or "").split())[:80]
                state = " ".join((row.get("state") or row.get("province") or row.get("state_province") or "").split())[:80]
                country = " ".join((row.get("country") or "").split())[:60]
                location = " ".join((row.get("location") or "").split())[:180]
                if not location:
                    location = ", ".join(part for part in (city, state, country) if part)[:180]
                if any(c in value for c in "\r\n" for value in (name, last_name, company, full_name)):
                    raise invalid("Name and company must be on a single line.")
                name, last_name, company, full_name = map(known_name, (name, last_name, company, full_name))
                person = full_name or " ".join(value for value in (name, last_name) if value)
                if person and person.casefold() == company.casefold():
                    person = ""
                    name = ""
                    full_name = ""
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
                    marker = row.get(consent_key, "").strip().lower() if consent_confirmed else ""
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
            profile_only = not contacts and not errors and person and company and niche
            if not contacts and not errors and not profile_only:
                errors.append(f"Record {index}: no email or phone number.")
            profile = {key: row.get(key, "").strip() for key in CSV_PROFILE_FIELDS}
            record = ContactRecord(person, company, tuple(contacts), niche, location, city, state, country, profile)
            yield record if contacts or profile_only else None, errors
    except csv.Error as exc:
        raise invalid("The CSV could not be read. Check quoting and field lengths.") from exc


def write_contacts(db, list_name, rows):
    db.execute("INSERT OR IGNORE INTO lists(name) VALUES (?)", (list_name,))
    list_id = db.execute("SELECT id FROM lists WHERE name=?", (list_name,)).fetchone()["id"]
    stamp = int(time.time())
    if write_new_email_batch(db, list_id, rows, stamp):
        return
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
        prospect = attach_prospect(db, record, contact_ids, stamp)
        if prospect and not contact_ids:
            db.execute("INSERT OR IGNORE INTO prospect_lists VALUES (?,?)", (prospect, list_id))


def write_new_email_batch(db, list_id, rows, stamp):
    """Set-based insertion for new company inboxes. Reimports use the upserts."""
    if len(rows) < 32 or not scale.ready(db) or any(
        record.name or len(record.channels) != 1 or
        record.channels[0][0] != "email" or record.channels[0][2] or record.channels[0][3]
        for record in rows
    ):
        return False
    addresses = [record.channels[0][1] for record in rows]
    if len(set(addresses)) != len(addresses):
        return False
    profile_fields = ", ".join(PROFILE_FIELDS)
    columns = ("prospect_id", "contact_id", "company", "address", "niche", "location", "city", "region",
               "country", *PROFILE_FIELDS)
    db.execute("CREATE TEMP TABLE IF NOT EXISTS csv_batch(prospect_id INTEGER PRIMARY KEY,contact_id INTEGER," +
               ",".join(f"{column} TEXT" for column in columns[2:]) + ")")
    first_prospect = db.execute("SELECT COALESCE(MAX(id),0) FROM prospects").fetchone()[0]
    first_contact = db.execute("SELECT COALESCE(MAX(id),0) FROM contacts").fetchone()[0]
    if max(first_prospect, first_contact) + len(rows) >= 2**63:
        return False
    places, attributes = {}, {}
    staged = []
    for i, record in enumerate(rows, 1):
        location = (record.city, record.state, record.country, record.location)
        if location not in places:
            places[location] = locate_record(*location)
        place = places[location]
        key = (record.niche, record.profile.get("notes", ""))
        if key not in attributes:
            attributes[key] = derived_fields(*key)
        profile = record.profile | attributes[key]
        staged.append((first_prospect + i, first_contact + i, record.company, record.channels[0][1],
                       record.niche, record.location, place["city"], place["region"], place["country"],
                       *(profile.get(key, "") for key in PROFILE_FIELDS)))
    db.execute("DELETE FROM csv_batch")
    db.executemany("INSERT INTO csv_batch VALUES (" + ",".join("?" for _ in columns) + ")", staged)
    if db.execute("""SELECT 1 FROM csv_batch b CROSS JOIN contacts c
                      ON c.channel='email' AND c.address=b.address LIMIT 1""").fetchone():
        return False
    # The same transaction publishes the new read-model rows in bulk.
    db.execute("UPDATE scale_checkpoint SET bulk=1")
    db.execute("INSERT INTO prospects(id,name,company,created) SELECT prospect_id,'',company,? FROM csv_batch", (stamp,))
    db.execute("""INSERT INTO contacts(id,channel,address,name,opted_in,consent_source,consent_at)
                  SELECT contact_id,'email',address,'',0,'','' FROM csv_batch""")
    db.execute("INSERT INTO prospect_channels(contact_id,prospect_id) SELECT contact_id,prospect_id FROM csv_batch")
    db.execute("INSERT INTO list_members(list_id,contact_id) SELECT ?,contact_id FROM csv_batch", (list_id,))
    fields = ("niche", "location", "city", "region", *PROFILE_FIELDS)
    profile_present = " OR ".join(f"{key}!=''" for key in fields)
    db.execute(f"""INSERT INTO prospect_profiles(prospect_id,niche,location,city,region,country,{profile_fields})
                   SELECT prospect_id,niche,location,city,region,country,{profile_fields}
                   FROM csv_batch WHERE {profile_present}""")
    scale.append_csv_batch(db, list_id)
    db.execute("UPDATE scale_checkpoint SET bulk=0")
    return True


def attach_prospect(db, record, contact_ids, stamp):
    values = ",".join("?" for _ in contact_ids)
    existing = [row[0] for row in db.execute(
        f"SELECT DISTINCT prospect_id FROM prospect_channels WHERE contact_id IN ({values})", contact_ids,
    )] if contact_ids else []
    if len(existing) > 1:
        # Repeated, shared addresses can belong to separate people. Preserve
        # existing histories instead of joining two independently tracked records.
        return
    key = ""
    if record.name and record.company and not existing:
        identity = [record.name, record.company, record.city, record.state, record.country]
        key = "csv-profile:" + json.dumps([value.casefold() for value in identity], ensure_ascii=False)
        prior = db.execute("SELECT prospect_id FROM prospect_business_keys WHERE identity=?", (key,)).fetchone()
        if prior:
            existing.append(prior["prospect_id"])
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
    if key and not contact_ids:
        db.execute("INSERT OR IGNORE INTO prospect_business_keys VALUES (?,?)", (key, prospect))
    db.executemany(
        "INSERT OR IGNORE INTO prospect_channels VALUES (?,?)", [(contact, prospect) for contact in contact_ids],
    )
    place = locate_record(record.city, record.state, record.country, record.location)
    if existing and not record.state:
        prior = db.execute("SELECT region,country FROM prospect_profiles WHERE prospect_id=? AND region!=''", (prospect,)).fetchone()
        if prior:
            place["region"] = prior["region"]
            place["country"] = prior["country"] or prior["region"].split("-", 1)[0]
    data = {**record.profile, **derived_fields(record.niche, record.profile.get("notes", ""))}
    profile = tuple(data.get(key, "") for key in PROFILE_FIELDS)
    if record.niche or record.location or place["city"] or place["region"] or any(profile):
        db.execute(PROFILE_UPSERT, (prospect, record.niche, record.location, place["city"], place["region"],
                                    place["country"], *profile))
    return prospect


def mark_import(db, job_id, status, detail=""):
    db.execute("UPDATE imports SET status=?,detail=?,updated=? WHERE id=?",
               (status, detail, int(time.time()), job_id))
