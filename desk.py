"""Customer lists, campaign queue, inbox and booking state."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from geography import backfill_places, local_today, mission_window
import html
import io
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import time
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from contacts_csv import contact_rows, mark_import, write_contacts
import prospects
from providers import ProviderError
from offers import OFFER_FIELDS, offer_reply, write_sequence

ROOT = Path(__file__).resolve().parent
YES = {"yes", "true", "1"}
TOKEN_FIELDS = {"first_name", "business", "booking_link", "payment_link"}
STOP_WORDS = {"STOP", "STOPALL", "UNSUBSCRIBE", "CANCEL", "END", "QUIT", "REVOKE", "OPTOUT"}


class Invalid(ValueError):
    pass


def field(data, key, limit, required=True):
    value = data.get(key, "")
    if not isinstance(value, str) or len(value) > limit:
        raise Invalid(f"{key} must be text of at most {limit} characters.")
    value = value.strip()
    if required and not value:
        raise Invalid(f"{key} is required.")
    return value


def number(data, key, low=1, high=2**53 - 1):
    value = data.get(key)
    if type(value) is not int or not low <= value <= high:
        raise Invalid(f"{key} must be a whole number from {low} to {high}.")
    return value


def channel_of(data):
    channel = data.get("channel")
    if channel not in ("sms", "email"):
        raise Invalid("Choose SMS or email.")
    return channel


def address_for(channel, raw):
    address = raw.strip()
    if channel == "email":
        address = address.lower()
        if len(address) <= 254 and re.fullmatch(r"[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)+", address):
            return address
    else:
        address = re.sub(r"[ .()\-]", "", address)
        if re.fullmatch(r"[2-9][0-9]{9}", address):
            address = "+1" + address
        if re.fullmatch(r"1[2-9][0-9]{9}", address):
            address = "+" + address
        if re.fullmatch(r"\+[1-9][0-9]{7,14}", address):
            return address
    raise Invalid(f"Invalid {channel} address.")


def read_date(raw, past=False):
    try:
        value = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if value.utcoffset() is None or (past and value.timestamp() > time.time()):
            raise ValueError
        return int(value.timestamp())
    except (ValueError, OverflowError, OSError) as exc:
        raise Invalid("Use a valid date and time with a timezone offset.") from exc


def now():
    return int(time.time())


def opt_out(channel, body):
    first_line = body.split("\n", 1)[0].strip().strip(".!").upper()
    first_line = re.sub(r"^(PLEASE|KINDLY)\s+", "", first_line)
    if first_line in STOP_WORDS and (first_line != "CANCEL" or channel == "sms"):
        return True
    if channel == "email" and first_line in {"REMOVE", "OPT OUT"}:
        return True
    return bool(re.match(
        r"^(?:(?:please|kindly)\s+)?(?:unsubscribe\b|opt\s*out\b|remove me\b|"
        r"no more (?:messages|texts|emails)\b|(?:don't|do not)\s+(?:contact|text|email|message)\b|"
        r"stop\s+(?:please\b|contacting\b|texting\b|emailing\b|messaging\b|sending\b)|"
        r"wrong number\b|take me off\b|(?:stop|quit)\s+(?:all|the)\s+(?:texts|emails|messages)\b)",
        first_line.lower().replace("’", "'"),
    ))


def placeholders(template):
    names = set(re.findall(r"{([^{}]+)}", template))
    remaining = re.sub(r"{[^{}]+}", "", template)
    if names - TOKEN_FIELDS or "{" in remaining or "}" in remaining:
        raise Invalid("Available variables are {first_name}, {business}, {booking_link} and {payment_link}.")
    return names


class Settings:
    def __init__(self, env):
        get = env.get
        self.live = get("APP_MODE", "demo") == "live"
        self.require_admin = self.live and get("ALLOW_PUBLIC_DASHBOARD", "false").lower() not in YES
        try:
            self.timezone = ZoneInfo(get("CAMPAIGN_TIMEZONE", "America/Chicago"))
        except ZoneInfoNotFoundError as exc:
            raise Invalid("Install tzdata or choose a valid CAMPAIGN_TIMEZONE.") from exc
        self.host = get("APP_HOST", "127.0.0.1")
        self.port = int(get("APP_PORT", "8765"))
        self.db = Path(get("APP_DB", str(ROOT / ("live.sqlite3" if self.live else "demo.sqlite3"))))
        self.base_url = get("PUBLIC_URL", f"http://127.0.0.1:{self.port}").rstrip("/")
        self.stripe_link_id = get("STRIPE_PAYMENT_LINK_ID", "")
        self.business = get("BUSINESS_NAME", "GD Enhance Consultant Team").strip()
        self.address = get("BUSINESS_MAILING_ADDRESS", "" if self.live else "123 Demo Avenue, Tulsa, OK 74103")
        self.location = get("BUSINESS_VISIT_ADDRESS", "" if self.live else "123 Demo Avenue, Tulsa, OK")
        self.hours = get("BUSINESS_HOURS", "" if self.live else "Monday through Friday, 9 a.m. to 5 p.m. Central")
        self.admin_password = get("ADMIN_PASSWORD", "")
        self.admin_configured = len(self.admin_password) >= 24
        self.lead_places_file = get("LEAD_PLACES_FILE", "").strip()
        self.hunter_key = get("HUNTER_API_KEY", "").strip()
        self.twilio_sid = get("TWILIO_ACCOUNT_SID", "")
        self.twilio_token = get("TWILIO_AUTH_TOKEN", "")
        self.twilio_service = get("TWILIO_MESSAGING_SERVICE_SID", "")
        self.postmark_token = get("POSTMARK_SERVER_TOKEN", "")
        self.postmark_secret = get("POSTMARK_WEBHOOK_PASSWORD", "")
        self.email_from = get("EMAIL_FROM", "")
        self.email_reply_to = get("EMAIL_REPLY_TO", "")
        self.email_stream = get("EMAIL_BROADCAST_STREAM", "")
        self.track_opens = get("TRACK_EMAIL_OPENS", "false").lower() in YES
        self.openai_key = get("OPENAI_API_KEY", "")
        self.openai_model = get("OPENAI_MODEL", "gpt-4.1-mini")
        self.stripe_link = get("STRIPE_PAYMENT_LINK", "")
        self.stripe_secret = get("STRIPE_WEBHOOK_SECRET", "")
        self.sms_ready = bool(re.fullmatch(r"AC[0-9a-fA-F]{32}", self.twilio_sid)
                              and self.twilio_token and re.fullmatch(r"MG[0-9a-fA-F]{32}", self.twilio_service))
        self.email_ready = bool(self.postmark_token and len(self.postmark_secret) >= 24
                                and self.email_from and self.email_reply_to and self.email_stream and self.address)
        self.payments_ready = not self.live or bool(self.stripe_secret and self.stripe_link and self.stripe_link_id.startswith("plink_"))
        if get("APP_MODE", "demo") not in {"demo", "live"}:
            raise Invalid("APP_MODE must be demo or live.")
        if not self.business or any(c in self.business for c in "\r\n") or len(self.business) > 100:
            raise Invalid("BUSINESS_NAME must contain 1–100 characters on a single line.")
        if self.live:
            url = urlsplit(self.base_url)
            if (url.scheme != "https" or not url.hostname or url.path or url.username
                    or url.query or url.fragment):
                raise Invalid("Live mode requires an HTTPS PUBLIC_URL.")
            if self.require_admin and not self.admin_configured:
                raise Invalid("Admin sign-in requires an ADMIN_PASSWORD at least 24 characters long.")
            if self.stripe_link:
                url = urlsplit(self.stripe_link)
                if (url.scheme != "https" or url.netloc != "buy.stripe.com"
                        or not re.fullmatch(r"/[A-Za-z0-9_]+", url.path) or url.query or url.fragment):
                    raise Invalid("Use an unmodified https://buy.stripe.com/… payment link.")
        elif self.host not in ("127.0.0.1", "localhost"):
            raise Invalid("Demo mode must bind to localhost.")


def load_settings():
    env = {}
    dotenv = ROOT / ".env"
    if dotenv.exists():
        for line in dotenv.read_text(encoding="utf-8-sig").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                key, val = line.split("=", 1)
                val = val.strip()
                if len(val) > 1 and val[0] == val[-1] and val[0] in "\"'":
                    val = val[1:-1]
                env[key.strip()] = val
    return Settings({**env, **os.environ})


class Desk:
    def __init__(self, settings, providers):
        self.s = settings
        self.providers = providers
        settings.db.parent.mkdir(parents=True, exist_ok=True)
        with self.db() as db:
            db.executescript((ROOT / "schema.sql").read_text())
        self.migrate()

    def migrate(self):
        with self.db(True) as db:
            for table, columns in {
                "campaigns": {"offer_json": "TEXT NOT NULL DEFAULT '{}'",
                              "sequence_json": "TEXT NOT NULL DEFAULT '[]'",
                              "starts": "INTEGER NOT NULL DEFAULT 0", "next_batch": "INTEGER"},
                "messages": {"step": "INTEGER NOT NULL DEFAULT 0"},
            }.items():
                existing = {row["name"] for row in db.execute(f"PRAGMA table_info({table})")}
                for column, definition in columns.items():
                    if column not in existing:
                        db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
            db.execute("DROP INDEX IF EXISTS one_followup")
            db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS one_followup_per_step
                          ON messages(replied_to,step) WHERE kind='followup'""")
            profiles = {row["name"] for row in db.execute("PRAGMA table_info(prospect_profiles)")}
            for column, definition in {
                "city": "TEXT NOT NULL DEFAULT ''",
                "region": "TEXT NOT NULL DEFAULT ''",
                "country": "TEXT NOT NULL DEFAULT ''",
            }.items():
                if column not in profiles:
                    db.execute(f"ALTER TABLE prospect_profiles ADD COLUMN {column} {definition}")
            db.execute("CREATE INDEX IF NOT EXISTS prospect_profiles_region ON prospect_profiles(region, prospect_id)")
            db.execute("""CREATE TABLE IF NOT EXISTS mission_goal (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                target_cents INTEGER NOT NULL,
                start_date TEXT NOT NULL,
                day_count INTEGER NOT NULL,
                revenue_mode TEXT NOT NULL CHECK (revenue_mode IN ('auto','manual')),
                manual_cents INTEGER
            )""")
            if db.execute("SELECT 1 FROM mission_goal WHERE id=1").fetchone() is None:
                db.execute(
                    "INSERT INTO mission_goal(id,target_cents,start_date,day_count,revenue_mode,manual_cents) VALUES (1,10000000,?,45,'auto',NULL)",
                    (local_today(self.s.timezone).isoformat(),),
                )
            backfill_places(db)
            prospects.backfill(db, now())

    def outreach_time(self, stamp):
        if not self.s.live:
            return stamp
        local = datetime.fromtimestamp(stamp, self.s.timezone)
        if local.weekday() < 5 and 9 <= local.hour < 17:
            return stamp
        if local.hour >= 17:
            local += timedelta(days=1)
        while local.weekday() >= 5:
            local += timedelta(days=1)
        return int(local.replace(hour=9, minute=0, second=0, microsecond=0).timestamp())

    def offer_data(self, data):
        offer = data.get("offer")
        if not isinstance(offer, dict):
            raise Invalid("Enter the customer outcome, first step and useful tip.")
        clean = {key: field(offer, key, limit, required)
                 for key, (limit, required) in OFFER_FIELDS.items()}
        for value in clean.values():
            if any(c in value for c in "{}\r\n"):
                raise Invalid("Keep offer details on a single line without template variables.")
        if clean["proof"] and data.get("confirm_proof") is not True:
            raise Invalid("Confirm that your proof is verified and approved to share.")
        return clean

    def draft(self, data):
        channel = channel_of(data)
        return write_sequence(self.offer_data(data), channel)


    @contextmanager
    def db(self, write=False):
        db = sqlite3.connect(self.s.db, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        try:
            if write:
                db.execute("BEGIN IMMEDIATE")
            with db:
                yield db
        finally:
            db.close()

    @property
    def uploads(self):
        return self.s.db.with_name(self.s.db.name + "-uploads")

    def csv_entries(self, stream):
        return contact_rows(stream, field, read_date, address_for, Invalid, YES)

    def import_csv(self, data):
        name = field(data, "list_name", 80)
        csv_text = field(data, "csv", 2_000_000).lstrip("\ufeff")
        if data.get("confirm_consent") is not True:
            raise Invalid("Confirm that opted-in rows have documented consent.")
        rows, errors = [], []
        for record, problems in self.csv_entries(io.StringIO(csv_text, newline="")):
            if record:
                rows.append(record)
            errors.extend(problems)
        if not rows:
            raise Invalid("No valid contact addresses were found. " + " ".join(errors[:4]))
        with self.db(True) as db:
            write_contacts(db, name, rows)
        return {"valid": len({item[:2] for record in rows for item in record.channels}), "errors": errors[:25], "error_count": len(errors)}

    def register_upload(self, job_id, list_name, size):
        with self.db(True) as db:
            db.execute(
                """INSERT INTO imports(id,list_name,status,size_bytes,created,updated)
                   VALUES (?,?,'queued',?,?,?)""", (job_id, list_name, size, now(), now()),
            )

    def import_jobs(self):
        with self.db() as db:
            return [dict(row, errors=json.loads(row["errors"])) for row in db.execute(
                """SELECT * FROM imports ORDER BY CASE WHEN status IN ('queued','processing') THEN 0 ELSE 1 END,
                   created DESC LIMIT 30""",
            )]

    def commit_import_batch(self, job, processed, contacts, error_count, sample):
        with self.db(True) as db:
            if contacts:
                write_contacts(db, job["list_name"], contacts)
            db.execute(
                """UPDATE imports SET records=?, contact_channels=contact_channels+?,
                   error_count=error_count+?,errors=?,updated=? WHERE id=?""",
                (processed, sum(len(record.channels) for record in contacts), error_count, json.dumps(sample), now(), job["id"]),
            )

    def process_import(self, stop):
        with self.db(True) as db:
            job = db.execute(
                """SELECT * FROM imports WHERE status IN ('queued','processing')
                   ORDER BY CASE WHEN status='processing' THEN 0 ELSE 1 END,created LIMIT 1"""
            ).fetchone()
            if not job:
                return False
            mark_import(db, job["id"], "processing")
        path = self.uploads / (job["id"] + ".csv")
        batch, sample, error_count = [], json.loads(job["errors"]), 0
        completed, count = job["records"], 0
        try:
            with path.open(encoding="utf-8-sig", newline="") as stream:
                for count, (record, issues) in enumerate(self.csv_entries(stream), 1):
                    if stop.is_set():
                        return True
                    if count <= completed:
                        continue
                    if record:
                        batch.append(record)
                    error_count += len(issues)
                    sample.extend(issues[:max(0, 25 - len(sample))])
                    if count % 1000 == 0:
                        self.commit_import_batch(job, count, batch, error_count, sample)
                        completed, batch, error_count = count, [], 0
                if count > completed:
                    self.commit_import_batch(job, count, batch, error_count, sample)
        except (Invalid, OSError, UnicodeError) as exc:
            detail = str(exc) if isinstance(exc, Invalid) else "The upload could not be read as UTF-8 CSV."
            with self.db(True) as db:
                mark_import(db, job["id"], "failed", detail)
        else:
            with self.db(True) as db:
                total = db.execute("SELECT contact_channels FROM imports WHERE id=?", (job["id"],)).fetchone()[0]
                if total:
                    mark_import(db, job["id"], "done")
                else:
                    mark_import(db, job["id"], "failed", "No valid contact addresses were found.")
        path.unlink(missing_ok=True)
        return True

    def make_message(self, db, contact, campaign, kind, body, subject="", due=None, reply=None, step=0):
        stamp = now()
        return db.execute(
            """INSERT INTO messages(contact_id,campaign_id,kind,body,subject,status,due,created,updated,replied_to,step)
               VALUES (?,?,?,?,?,'queued',?,?,?,?,?)""",
            (contact, campaign, kind, body, subject, due or stamp, stamp, stamp, reply, step),
        ).lastrowid

    def sequence_data(self, data, channel):
        limit = 1000 if channel == "sms" else 12000
        steps = data.get("steps", [])
        if not isinstance(steps, list) or len(steps) > (1 if channel == "sms" else 2):
            raise Invalid("Use up to two email follow-ups or one text follow-up.")
        sequence, previous = [], 0
        for step in steps:
            if not isinstance(step, dict):
                raise Invalid("Each follow-up needs a delay and message.")
            hours = number(step, "hours", 1, 720)
            if hours <= previous:
                raise Invalid("Follow-up delays must increase.")
            text = field(step, "body", limit)
            sequence.append({"hours": hours, "body": text})
            previous = hours
        return sequence

    def first_send(self, data):
        starts = field(data, "starts", 40, False)
        starts = self.outreach_time(max(now(), read_date(starts) if starts else now()))
        if starts > now() + 90 * 86400:
            raise Invalid("Schedule the initial message within 90 days.")
        return starts

    def followup_times(self, first, sequence):
        last_hours, due = 0, first
        for step in sequence:
            due = self.outreach_time(due + (step["hours"] - last_hours) * 3600)
            last_hours = step["hours"]
            yield due, step

    def plan(self, data):
        channel = channel_of(data)
        first = self.first_send(data)
        sequence = self.sequence_data(data, channel)
        return {"times": [first, *(due for due, _ in self.followup_times(first, sequence))]}

    def launch(self, data):
        channel = channel_of(data)
        if self.s.live and not (self.s.sms_ready if channel == "sms" else self.s.email_ready):
            raise Invalid(f"Connect a live {channel} sender before launching.")
        if data.get("confirm_send") is not True:
            raise Invalid("Confirm the campaign send.")
        if data.get("auto_reply") is True and self.s.live and not self.s.openai_key:
            raise Invalid("Set OPENAI_API_KEY or turn off automatic replies.")
        request_id = field(data, "request_id", 80)
        name = field(data, "name", 100)
        subject = field(data, "subject", 130, channel == "email") if channel == "email" else ""
        if "\n" in subject or "\r" in subject:
            raise Invalid("Subject must be a single line.")
        limit = 1000 if channel == "sms" else 12000
        body = field(data, "body", limit)
        offer = self.offer_data(data) if data.get("offer") is not None else {}
        sequence = self.sequence_data(data, channel)
        tokens = placeholders(body)
        for step in sequence:
            tokens |= placeholders(step["body"])
        starts = self.first_send(data)
        if set(placeholders(subject)) - {"first_name", "business"}:
            raise Invalid("Only {first_name} and {business} are available in the subject.")
        if ("payment_link" in tokens or data.get("auto_payment") is True) and not self.s.payments_ready:
            raise Invalid("Configure a Stripe payment link and webhook to include a payment link.")
        list_id = number(data, "list_id")
        with self.db(True) as db:
            existing = db.execute("SELECT id,next_batch FROM campaigns WHERE request_id=?", (request_id,)).fetchone()
            if existing:
                return {"campaign_id": existing["id"], "duplicate": True, "next_batch": existing["next_batch"]}
            fetching = db.execute(
                """SELECT 1 FROM imports i JOIN lists l ON l.name=i.list_name
                   WHERE l.id=? AND i.status IN ('queued','processing') LIMIT 1""", (list_id,),
            ).fetchone()
            if fetching:
                raise Invalid("Wait for this list’s import to finish before queuing a campaign.")
            after = data.get("after_contact_id", 0)
            if type(after) is not int or not 0 <= after < 2**53:
                raise Invalid("Enter a valid contact batch cursor.")
            limit = data.get("recipient_limit", 1000)
            if type(limit) is not int or not 1 <= limit <= 1000:
                raise Invalid("Use a recipient batch from 1 to 1,000 contacts.")
            contacts = db.execute(
                """SELECT c.id FROM contacts c JOIN list_members l ON l.contact_id=c.id
                   WHERE l.list_id=? AND c.channel=? AND c.opted_in=1 AND c.suppressed=0 AND c.id>?
                   ORDER BY c.id LIMIT ?""", (list_id, channel, after, limit + 1),
            ).fetchall()
            has_more = len(contacts) > limit
            contacts = contacts[:limit]
            if len(contacts) != number(data, "expected_recipients", 0, 1000):
                raise Invalid("Eligible recipient count changed. Preview this batch and review the list.")
            if not contacts:
                raise Invalid("There are no eligible recipients in this batch.")
            campaign = db.execute(
                """INSERT INTO campaigns(request_id,name,channel,subject,body,followup,delay_hours,auto_reply,auto_payment,created,offer_json,sequence_json,starts)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (request_id, name, channel, subject, body, "", 0, data.get("auto_reply") is True,
                 data.get("auto_payment") is True, now(), json.dumps(offer), json.dumps(sequence), starts),
            ).lastrowid
            next_batch = contacts[-1]["id"] if has_more else None
            db.execute("UPDATE campaigns SET next_batch=? WHERE id=?", (next_batch, campaign))
            for c in contacts:
                self.make_message(db, c["id"], campaign, "initial", body, subject, starts)
        return {"campaign_id": campaign, "queued": len(contacts), "starts": starts, "next_batch": next_batch}

    def recipient_batch(self, data):
        list_id = number(data, "list_id")
        channel = channel_of(data)
        limit = number(data, "recipient_limit", 1, 1000)
        after = number(data, "after_contact_id", 0)
        with self.db() as db:
            rows = db.execute(
                """SELECT c.id FROM list_members l JOIN contacts c ON c.id=l.contact_id
                   WHERE l.list_id=? AND c.channel=? AND c.opted_in=1 AND c.suppressed=0 AND c.id>?
                   ORDER BY c.id LIMIT ?""", (list_id, channel, after, limit + 1),
            ).fetchall()
        return {"count": min(limit, len(rows)), "has_more": len(rows) > limit}

    def suppress(self, db, channel, address):
        db.execute(
            """INSERT INTO contacts(channel,address,name,opted_in,consent_source,consent_at,suppressed)
               VALUES (?,?,'',0,'','',1)
               ON CONFLICT(channel,address) DO UPDATE SET suppressed=1""", (channel, address),
        )
        db.execute(
            """UPDATE messages SET status='skipped', detail='Contact opted out', updated=?
               WHERE contact_id=(SELECT id FROM contacts WHERE channel=? AND address=?)
               AND status IN ('queued','pending_ai','classifying')""", (now(), channel, address),
        )

    def receive(self, channel, address, body, source, provider_flag="", automated=False):
        stamp = now()
        with self.db(True) as db:
            if db.execute("SELECT id FROM messages WHERE source_id=?", (source,)).fetchone():
                return
            stop = provider_flag == "STOP" or (not automated and opt_out(channel, body))
            if stop:
                self.suppress(db, channel, address)
            contact = db.execute("SELECT * FROM contacts WHERE channel=? AND address=?", (channel, address)).fetchone()
            if not contact:
                db.execute("INSERT INTO contacts(channel,address,name,opted_in,consent_source,consent_at) VALUES (?,?,'',0,'','')",
                           (channel, address))
                contact = db.execute("SELECT * FROM contacts WHERE channel=? AND address=?", (channel, address)).fetchone()
            last = db.execute(
                """SELECT m.*,c.auto_reply,c.paused FROM messages m JOIN campaigns c ON c.id=m.campaign_id
                   WHERE m.contact_id=? AND m.kind IN ('initial','followup','auto_reply','manual')
                   AND m.status IN ('accepted','sending') ORDER BY m.id DESC LIMIT 1""",
                (contact["id"],),
            ).fetchone()
            campaign = last["campaign_id"] if last else None
            status, detail = "review", "Human reply needed"
            if stop:
                status, detail = "handled", "Opted out"
            elif automated or provider_flag:
                status, detail = "ignored", "Automated or provider keyword"
            elif contact["suppressed"]:
                status, detail = "handled", "Contact opted out"
            elif last and last["auto_reply"] and not last["paused"] and contact["opted_in"] and body:
                status, detail = "pending_ai", ""
            if not automated and not provider_flag and not stop:
                db.execute(
                    """UPDATE messages SET status='skipped', detail='Customer already replied', updated=?
                       WHERE contact_id=? AND status='queued' AND kind='followup'""", (stamp, contact["id"]),
                )
                db.execute(
                    """UPDATE messages SET status='handled', detail='Newer reply received', updated=?
                       WHERE contact_id=? AND status IN ('pending_ai','classifying')""", (stamp, contact["id"]),
                )
            db.execute(
                """INSERT INTO messages(contact_id,campaign_id,kind,body,status,due,created,updated,source_id,detail)
                   VALUES (?,?,'inbound',?,?,?,?,?,?,?)""",
                (contact["id"], campaign, body, status, stamp, stamp, stamp, source, detail),
            )

    def claim(self, queued, working):
        stamp = now()
        with self.db(True) as db:
            row = db.execute(
                """SELECT m.*,ct.address,ct.name,ct.channel,ct.opted_in,ct.suppressed,
                          cp.paused,cp.auto_reply,cp.followup,cp.delay_hours,cp.sequence_json
                   FROM messages m JOIN contacts ct ON ct.id=m.contact_id
                   LEFT JOIN campaigns cp ON cp.id=m.campaign_id
                   WHERE m.status=? AND m.due<=? AND (COALESCE(cp.paused,0)=0 OR m.kind='manual')
                   ORDER BY m.due,m.id LIMIT 1""", (queued, stamp),
            ).fetchone()
            if row:
                db.execute("UPDATE messages SET status=?,updated=? WHERE id=?", (working, stamp, row["id"]))
            return row

    def set_status(self, db, message_id, expected, status, detail="", provider_id=None):
        db.execute(
            """UPDATE messages SET status=?,detail=?,provider_id=COALESCE(?,provider_id),updated=?
               WHERE id=? AND status=?""", (status, detail, provider_id, now(), message_id, expected),
        )

    def reply_intent(self, row):
        with self.db() as db:
            previous = db.execute(
                """SELECT body FROM messages WHERE contact_id=? AND kind IN ('initial','followup','manual')
                   AND id<? ORDER BY id DESC LIMIT 1""", (row["contact_id"], row["id"]),
            ).fetchone()
        return self.providers.classify(row["body"], previous["body"] if previous else "")

    def process_inbound(self):
        row = self.claim("pending_ai", "classifying")
        if row is None:
            return False
        try:
            intent = self.reply_intent(row)
        except (ProviderError, ValueError, TypeError, KeyError, AttributeError):
            intent = "human"
        with self.db(True) as db:
            current = db.execute(
                """SELECT m.status,ct.opted_in,ct.suppressed,cp.paused,cp.subject,cp.auto_payment,cp.offer_json FROM messages m
                   JOIN contacts ct ON ct.id=m.contact_id JOIN campaigns cp ON cp.id=m.campaign_id
                   WHERE m.id=?""", (row["id"],),
            ).fetchone()
            if intent == "opt_out":
                self.suppress(db, row["channel"], row["address"])
                db.execute("UPDATE messages SET status='handled',detail='Opted out',updated=? WHERE id=?",
                           (now(), row["id"]))
                return True
            if current is None or current["status"] != "classifying":
                return True
            if current["suppressed"] or not current["opted_in"] or current["paused"]:
                self.set_status(db, row["id"], "classifying", "review", "Auto reply was paused or consent changed")
                return True
            reply = offer_reply(json.loads(current["offer_json"]), intent, row["channel"])
            if intent == "booking":
                open_slot = db.execute("SELECT 1 FROM slots WHERE starts>? AND contact_id IS NULL LIMIT 1", (now(),)).fetchone()
                if open_slot:
                    reply = "You can pick an available time here: {booking_link}"
            elif intent == "payment" and current["auto_payment"] and self.s.payments_ready:
                reply = "Here is our secure payment link for the agreed service: {payment_link}"
            elif intent == "hours" and self.s.hours:
                reply = "Our hours are " + self.s.hours + "."
            elif intent == "location" and self.s.location:
                reply = "You can find us at " + self.s.location + "."
            if reply:
                subject = "Re: " + current["subject"] if row["channel"] == "email" else ""
                self.make_message(db, row["contact_id"], row["campaign_id"], "auto_reply", reply, subject, reply=row["id"])
                status, detail = "handled", f"Automatic {intent} reply queued"
            elif intent in ("no_reply", "declined"):
                status, detail = "handled", "Customer declined" if intent == "declined" else "No reply needed"
            else:
                status, detail = "review", "Human reply needed"
            self.set_status(db, row["id"], "classifying", status, detail)
        return True

    def link(self, db, row, kind):
        contact, campaign = row["contact_id"], row["campaign_id"]
        if campaign is None:
            raise Invalid("Template links require a campaign.")
        db.execute("INSERT OR IGNORE INTO links VALUES (?,?,?,?)",
                   (secrets.token_urlsafe(24), contact, campaign, kind))
        token = db.execute("SELECT token FROM links WHERE contact_id=? AND campaign_id=? AND kind=?",
                           (contact, campaign, kind)).fetchone()["token"]
        return self.s.base_url + ("/book/" if kind == "booking" else "/pay/") + token

    def render(self, db, row):
        def replace(match):
            name = match[1]
            if name == "first_name":
                return row["name"] or "there"
            if name == "business":
                return self.s.business
            return self.link(db, row, "booking" if name == "booking_link" else "payment")

        if row["kind"] == "manual":
            message, subject = row["body"], row["subject"]
        else:
            pattern = r"{(first_name|business|booking_link|payment_link)}"
            message = re.sub(pattern, replace, row["body"])
            subject = re.sub(pattern, replace, row["subject"])
        if row["channel"] == "sms":
            message = f"{self.s.business}: {message}\nReply STOP to unsubscribe."
            if len(message.encode("utf-16-le")) // 2 > 1500:
                raise Invalid("Rendered SMS is too long. Shorten the template.")
            return dict(row, body=message, subject="", html_body="")
        disclosure = "Promotional message · " if row["kind"] in ("initial", "followup") else ""
        plain = f"{message}\n\n{disclosure}{self.s.business}\n{self.s.address}\nTo unsubscribe, reply UNSUBSCRIBE."
        # Escaping content before linking keeps contact and operator text inert.
        paragraphs = html.escape(message).replace("\n", "<br>")
        paragraphs = re.sub(r"https://[^\s<]+|http://127\.0\.0\.1:\d+/[^\s<]+",
                            lambda m: '<a href="' + m[0] + '">' + m[0] + "</a>", paragraphs)
        markup = (
            f"<p>{paragraphs}</p><p>{html.escape(disclosure + self.s.business)}<br>{html.escape(self.s.address)}<br>"
            '<a href="{{{ pm:unsubscribe }}}">Unsubscribe</a></p>'
        )
        return dict(row, body=plain, subject=subject or "Your message", html_body=markup)

    def dispatch(self):
        row = self.claim("queued", "sending")
        if row is None:
            return False
        try:
            with self.db(True) as db:
                current = db.execute(
                    """SELECT c.opted_in,c.suppressed,p.paused FROM contacts c
                       LEFT JOIN campaigns p ON p.id=? WHERE c.id=?""",
                    (row["campaign_id"], row["contact_id"]),
                ).fetchone()
                if current["paused"] and row["kind"] != "manual":
                    self.set_status(db, row["id"], "sending", "queued")
                    return True
                if not current["opted_in"] or current["suppressed"]:
                    self.set_status(db, row["id"], "sending", "skipped", "Consent is unavailable")
                    return True
                if row["kind"] in ("initial", "followup"):
                    next_send = self.outreach_time(now())
                    if next_send > now():
                        db.execute("UPDATE messages SET status='queued',due=?,updated=? WHERE id=?",
                                   (next_send, now(), row["id"]))
                        return True
                if row["kind"] in ("followup", "auto_reply"):
                    anchor = db.execute("SELECT id FROM messages WHERE id=?", (row["replied_to"],)).fetchone()
                    answered = db.execute(
                        """SELECT 1 FROM messages WHERE contact_id=? AND id>? AND kind='inbound'
                           AND status!='ignored' LIMIT 1""", (row["contact_id"], anchor["id"]),
                    ).fetchone()
                    if answered:
                        self.set_status(db, row["id"], "sending", "skipped", "Newer customer reply")
                        return True
                outgoing = self.render(db, row)
                db.execute("UPDATE messages SET rendered=? WHERE id=?", (outgoing["body"], row["id"]))
            provider_id = self.providers.send(outgoing)
        except (ProviderError, Invalid) as exc:
            status = "unknown" if isinstance(exc, ProviderError) and exc.uncertain else "failed"
            with self.db(True) as db:
                self.set_status(db, row["id"], "sending", status, str(exc))
            return True
        with self.db(True) as db:
            self.set_status(db, row["id"], "sending", "accepted", provider_id=provider_id)
            db.execute("UPDATE messages SET opened=(SELECT opened FROM open_events WHERE provider_id=?) WHERE id=?",
                       (provider_id, row["id"]))
            if row["kind"] == "initial":
                sequence = json.loads(row["sequence_json"])
                if not sequence and row["followup"]:
                    sequence = [{"body": row["followup"], "hours": row["delay_hours"]}]
                replied = db.execute(
                    """SELECT 1 FROM messages WHERE contact_id=? AND id>? AND kind='inbound'
                       AND status!='ignored' LIMIT 1""", (row["contact_id"], row["id"]),
                ).fetchone()
                if not replied:
                    for index, (due, step) in enumerate(self.followup_times(now(), sequence), 1):
                        self.make_message(db, row["contact_id"], row["campaign_id"], "followup",
                                          step["body"], row["subject"], due, row["id"], index)
        return True

    def recover_stale(self):
        with self.db(True) as db:
            db.execute("""UPDATE messages SET status='unknown',detail='Interrupted send. Check provider before resending.'
                          WHERE status='sending' AND updated<?""", (now() - 120,))
            db.execute("""UPDATE messages SET status='review',detail='Interrupted AI classification'
                          WHERE status='classifying' AND updated<?""", (now() - 120,))

    def prospect_map(self, data):
        search = field(data, "q", 120, False)
        requested = field(data, "stage", 20, False)
        call_filter = field(data, "called", 10, False)
        if requested and requested not in prospects.STAGES:
            raise Invalid("Choose a valid prospect stage.")
        if call_filter not in ("", "called", "uncalled"):
            raise Invalid("Choose a valid call filter.")
        list_id = number(data, "list_id", 0)
        after = number(data, "after", 0)
        with self.db() as db:
            db.execute("BEGIN")
            return prospects.snapshot(db, list_id, search, call_filter, requested, after)

    def prospect(self, prospect_id):
        with self.db() as db:
            db.execute("BEGIN")
            detail = prospects.detail(db, prospect_id)
        if detail is None:
            raise Invalid("This prospect was not found.")
        return detail

    def prospect_graph(self, data):
        search = field(data, "q", 120, False)
        with self.db() as db:
            db.execute("BEGIN")
            if search:
                return prospects.graph_matches(db, search)
            return prospects.graph_page(db, number(data, "after", 0), number(data, "through", 0))

    def prospect_stage(self, data):
        prospect_id = number(data, "prospect_id")
        stage = field(data, "stage", 20, False)
        if stage and stage not in prospects.STAGES:
            raise Invalid("Choose a valid prospect stage.")
        with self.db(True) as db:
            previous = db.execute("SELECT stage FROM prospects WHERE id=?", (prospect_id,)).fetchone()
            if previous is None:
                raise Invalid("This prospect was not found.")
            if previous["stage"] != (stage or None):
                db.execute("UPDATE prospects SET stage=? WHERE id=?", (stage or None, prospect_id))
                db.execute(
                    "INSERT INTO prospect_events(prospect_id,kind,value,created) VALUES (?,'stage',?,?)",
                    (prospect_id, stage or "auto", now()),
                )
        return self.prospect(prospect_id)

    def prospect_call(self, data):
        prospect_id = number(data, "prospect_id")
        outcome = field(data, "outcome", 24)
        note = field(data, "note", 1000, False)
        request_id = field(data, "request_id", 50)
        if outcome not in prospects.CALL_OUTCOMES or not re.fullmatch(r"[A-Za-z0-9-]{16,50}", request_id):
            raise Invalid("Choose a valid call outcome.")
        with self.db(True) as db:
            if db.execute("SELECT 1 FROM prospects WHERE id=?", (prospect_id,)).fetchone() is None:
                raise Invalid("This prospect was not found.")
            db.execute(
                """INSERT INTO prospect_events(prospect_id,kind,value,note,created,request_id)
                   VALUES (?,'call',?,?,?,?) ON CONFLICT(request_id) DO NOTHING""",
                (prospect_id, outcome, note, now(), request_id),
            )
        return self.prospect(prospect_id)

    def _mission_payload(self, db):
        goal = db.execute("SELECT * FROM mission_goal WHERE id=1").fetchone()
        payments = db.execute(
            "SELECT lower(currency) AS currency, COALESCE(SUM(amount),0) AS cents, COUNT(*) AS total FROM payments GROUP BY lower(currency)"
        ).fetchall()
        usd = next((row for row in payments if row["currency"] in {"usd", ""}), None)
        other = sum(row["total"] for row in payments if row["currency"] not in {"usd", ""})
        won = db.execute("SELECT COUNT(*) AS total FROM prospects WHERE stage='won'").fetchone()["total"]
        today = local_today(self.s.timezone)
        window = mission_window(goal["start_date"], goal["day_count"], today)
        if goal["revenue_mode"] == "manual":
            revenue = goal["manual_cents"] or 0
            source = "manual"
        elif usd and usd["total"]:
            revenue = usd["cents"]
            source = "payments"
        else:
            revenue = 0
            source = "none"
        target = goal["target_cents"]
        gap = target - revenue
        if revenue >= target:
            pace_needed = 0
        elif window["remaining_days"]:
            pace_needed = (gap + window["remaining_days"] - 1) // window["remaining_days"]
        else:
            pace_needed = max(gap, 0)
        return {
            "target_cents": target,
            "start_date": goal["start_date"],
            "day_count": goal["day_count"],
            "revenue_mode": goal["revenue_mode"],
            "manual_cents": goal["manual_cents"],
            "revenue_cents": revenue,
            "revenue_source": source,
            "payment_count": usd["total"] if usd else 0,
            "other_payment_count": other,
            "won": won,
            "timezone": self.s.timezone.key,
            "today": today.isoformat(),
            "pace_needed_cents": pace_needed,
            "pace_actual_cents": None if window["elapsed_days"] == 0 else revenue // window["elapsed_days"],
            **window,
        }

    def mission(self):
        with self.db() as db:
            return self._mission_payload(db)

    def update_mission(self, data):
        target = number(data, "target_cents", 100, 10_000_000_000)
        days = number(data, "day_count", 1, 3650)
        mode = field(data, "revenue_mode", 10)
        if mode not in {"auto", "manual"}:
            raise Invalid("Choose recorded payments or a manual revenue figure.")
        start = field(data, "start_date", 10)
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", start):
            raise Invalid("Use a start date in YYYY-MM-DD format.")
        try:
            parsed = datetime.fromisoformat(start).date()
        except ValueError as exc:
            raise Invalid("Use a real start date.") from exc
        today = local_today(self.s.timezone)
        if not today - timedelta(days=3650) <= parsed <= today + timedelta(days=365 * 5):
            raise Invalid("Choose a start date within ten years of today.")
        manual = number(data, "manual_cents", 0, 10_000_000_000) if mode == "manual" else None
        with self.db(True) as db:
            db.execute(
                """UPDATE mission_goal
                   SET target_cents=?, start_date=?, day_count=?, revenue_mode=?, manual_cents=?
                   WHERE id=1""",
                (target, start, days, mode, manual),
            )
            return self._mission_payload(db)

    def _territory_args(self, data):
        search = field(data, "q", 120, False)
        niche = field(data, "niche", 120, False)
        requested = field(data, "stage", 20, False)
        call_filter = field(data, "called", 10, False)
        region = field(data, "region", 8, False)
        if requested and requested not in prospects.STAGES:
            raise Invalid("Choose a valid prospect stage.")
        if call_filter not in ("", "called", "uncalled"):
            raise Invalid("Choose a valid call filter.")
        if region and not re.fullmatch(r"(US|CA)-[A-Z]{2}", region):
            raise Invalid("Choose a state or province.")
        return region, number(data, "list_id", 0), search, niche, call_filter, requested

    def territory(self, data):
        _, list_id, search, niche, call_filter, requested = self._territory_args(data)
        with self.db() as db:
            return prospects.territory(db, list_id, search, niche, call_filter, requested)

    def territory_prospects(self, data):
        region, list_id, search, niche, call_filter, requested = self._territory_args(data)
        if not region:
            raise Invalid("Choose a state or province.")
        after = number(data, "after", 0)
        with self.db() as db:
            return prospects.territory_prospects(db, region, list_id, search, niche, call_filter, requested, after)

    def dashboard(self):
        with self.db() as db:
            lists = db.execute(
                """SELECT l.id,l.name, COUNT(lm.contact_id) AS total,
                          SUM(CASE WHEN c.channel='sms' AND c.opted_in=1 AND c.suppressed=0 THEN 1 ELSE 0 END) AS sms,
                          SUM(CASE WHEN c.channel='email' AND c.opted_in=1 AND c.suppressed=0 THEN 1 ELSE 0 END) AS email
                   FROM lists l LEFT JOIN list_members lm ON lm.list_id=l.id
                   LEFT JOIN contacts c ON c.id=lm.contact_id GROUP BY l.id ORDER BY l.name""",
            ).fetchall()
            campaigns = db.execute(
                """SELECT p.id,p.name,p.channel,p.paused,p.created,p.starts,p.next_batch,
                          MIN(CASE WHEN m.status='queued' THEN m.due END) AS next_send,
                          SUM(CASE WHEN m.status='accepted' THEN 1 ELSE 0 END) AS sent,
                          SUM(CASE WHEN m.opened IS NOT NULL THEN 1 ELSE 0 END) AS opened,
                          SUM(CASE WHEN m.kind='inbound' AND m.status!='ignored' THEN 1 ELSE 0 END) AS replies,
                          SUM(CASE WHEN m.status IN ('queued','sending') THEN 1 ELSE 0 END) AS queued,
                          SUM(CASE WHEN m.status IN ('failed','unknown') THEN 1 ELSE 0 END) AS issues,
                          (SELECT COUNT(*) FROM slots WHERE campaign_id=p.id) AS booked,
                          (SELECT COUNT(*) FROM payments a JOIN links b ON b.token=a.token WHERE b.campaign_id=p.id) AS paid
                   FROM campaigns p LEFT JOIN messages m ON m.campaign_id=p.id
                   GROUP BY p.id ORDER BY p.id DESC LIMIT 100""",
            ).fetchall()
            totals = dict(db.execute(
                """SELECT COALESCE(SUM(status='accepted'),0) AS sent,
                          COUNT(opened) AS opened,
                          COALESCE(SUM(kind='inbound' AND status!='ignored'),0) AS replies,
                          COALESCE(SUM(status='review'),0) AS review,
                          (SELECT COUNT(*) FROM slots WHERE booked IS NOT NULL) AS booked,
                          (SELECT COUNT(*) FROM payments) AS paid
                   FROM messages""",
            ).fetchone())
            inbox = db.execute(
                """SELECT c.id,c.name,c.address,c.channel,c.opted_in,c.suppressed,m.body,m.updated,m.status,m.detail,m.kind
                   FROM contacts c JOIN messages m ON m.id=(SELECT id FROM messages WHERE contact_id=c.id
                       AND (kind='inbound' OR status IN ('accepted','failed','unknown')) ORDER BY id DESC LIMIT 1)
                   ORDER BY EXISTS(SELECT 1 FROM messages WHERE contact_id=c.id AND status='review') DESC,
                            m.id DESC LIMIT 100""",
            ).fetchall()
            slots = db.execute(
                """SELECT s.id,s.starts,s.booked,c.name,c.channel,c.id AS contact_id FROM slots s
                   LEFT JOIN contacts c ON c.id=s.contact_id WHERE s.starts>? OR s.booked IS NOT NULL
                   ORDER BY s.starts DESC LIMIT 100""", (now(),),
            ).fetchall()
            mission = self._mission_payload(db)
        return {
            "mode": "live" if self.s.live else "demo", "business": self.s.business,
            "channels": {"sms": not self.s.live or self.s.sms_ready, "email": not self.s.live or self.s.email_ready},
            "open_tracking": not self.s.live or self.s.track_opens,
            "timezone": self.s.timezone.key, "ai_ready": not self.s.live or bool(self.s.openai_key), "payments_ready": self.s.payments_ready,
            "totals": totals, "lists": [dict(x) for x in lists], "campaigns": [dict(x) for x in campaigns],
            "inbox": [dict(x) for x in inbox], "slots": [dict(x) for x in slots],
            "mission": mission,
        }

    def thread(self, contact_id):
        with self.db() as db:
            c = db.execute("SELECT * FROM contacts WHERE id=?", (contact_id,)).fetchone()
            if c is None:
                raise Invalid("Contact was not found.")
            values = db.execute(
                """SELECT id,kind,COALESCE(rendered,body) AS body,subject,status,detail,created,opened
                   FROM messages WHERE contact_id=? ORDER BY id DESC LIMIT 100""", (contact_id,),
            ).fetchall()
        return {"contact": dict(c), "messages": [dict(row) for row in reversed(values)]}

    def manual(self, data):
        contact_id = number(data, "contact_id")
        request_id = "manual:" + field(data, "request_id", 80)
        with self.db(True) as db:
            if db.execute("SELECT 1 FROM messages WHERE source_id=?", (request_id,)).fetchone():
                return
            contact = db.execute("SELECT * FROM contacts WHERE id=?", (contact_id,)).fetchone()
            if not contact or not contact["opted_in"] or contact["suppressed"]:
                raise Invalid("This contact is unavailable or hasn’t opted in.")
            channel = contact["channel"]
            body = field(data, "body", 1000 if channel == "sms" else 12000)
            subject = field(data, "subject", 130, False) if channel == "email" else ""
            if "\r" in subject or "\n" in subject:
                raise Invalid("Subject must be a single line.")
            if self.s.live and not (self.s.sms_ready if channel == "sms" else self.s.email_ready):
                raise Invalid("This channel is not configured.")
            last = db.execute(
                "SELECT campaign_id FROM messages WHERE contact_id=? AND campaign_id IS NOT NULL ORDER BY id DESC LIMIT 1",
                (contact_id,),
            ).fetchone()
            queued = self.make_message(db, contact_id, last["campaign_id"] if last else None, "manual", body, subject)
            db.execute("UPDATE messages SET source_id=? WHERE id=?", (request_id, queued))
            db.execute(
                """UPDATE messages SET status='handled', detail='Team reply queued', updated=?
                   WHERE contact_id=? AND status IN ('review','pending_ai','classifying')""", (now(), contact_id),
            )
            db.execute(
                """UPDATE messages SET status='skipped', detail='Team replied', updated=?
                   WHERE contact_id=? AND kind IN ('auto_reply','followup') AND status='queued'""", (now(), contact_id),
            )

    def suppress_contact(self, contact_id):
        with self.db(True) as db:
            c = db.execute("SELECT channel,address FROM contacts WHERE id=?", (contact_id,)).fetchone()
            if c:
                self.suppress(db, c["channel"], c["address"])

    def pause_campaign(self, data):
        cid = number(data, "campaign_id")
        paused = data.get("paused")
        if type(paused) is not bool:
            raise Invalid("Choose whether the campaign should pause.")
        with self.db(True) as db:
            if not db.execute("UPDATE campaigns SET paused=? WHERE id=?", (paused, cid)).rowcount:
                raise Invalid("Campaign was not found.")
            if paused:
                db.execute(
                    """UPDATE messages SET status='review', detail='Campaign paused', updated=?
                       WHERE campaign_id=? AND status IN ('pending_ai','classifying')""", (now(), cid),
                )

    def add_slot(self, starts):
        if starts <= now() or starts > now() + 366 * 86400:
            raise Invalid("Choose an appointment time within the next year.")
        with self.db(True) as db:
            if not db.execute("INSERT OR IGNORE INTO slots(starts) VALUES (?)", (starts,)).rowcount:
                raise Invalid("This appointment time already exists.")

    def remove_slot(self, slot_id):
        with self.db(True) as db:
            if not db.execute("DELETE FROM slots WHERE id=? AND contact_id IS NULL", (slot_id,)).rowcount:
                raise Invalid("Only an unbooked slot can be removed.")

    def booking_view(self, token, slot_id=None):
        with self.db(slot_id is not None) as db:
            link = db.execute("SELECT * FROM links WHERE token=? AND kind='booking'", (token,)).fetchone()
            if link is None:
                raise Invalid("This booking link is unavailable.")
            existing = db.execute(
                "SELECT starts FROM slots WHERE contact_id=? AND campaign_id=? ORDER BY starts DESC LIMIT 1",
                (link["contact_id"], link["campaign_id"]),
            ).fetchone()
            if existing:
                return existing["starts"], []
            if slot_id is not None:
                slot = db.execute(
                    """UPDATE slots SET contact_id=?,campaign_id=?,booked=?
                       WHERE id=? AND starts>? AND contact_id IS NULL RETURNING starts""",
                    (link["contact_id"], link["campaign_id"], now(), slot_id, now()),
                ).fetchone()
                if slot is None:
                    raise Invalid("That time is no longer available. Choose another time.")
                return slot["starts"], []
            slots = db.execute(
                "SELECT id,starts FROM slots WHERE starts>? AND contact_id IS NULL ORDER BY starts LIMIT 100", (now(),),
            ).fetchall()
            return None, slots

    def payment_link(self, token):
        with self.db() as db:
            return db.execute("SELECT 1 FROM links WHERE token=? AND kind='payment'", (token,)).fetchone() is not None

    def record_payment(self, token, session, amount, currency):
        with self.db(True) as db:
            db.execute(
                """INSERT OR IGNORE INTO payments(session_id,token,amount,currency,created)
                   SELECT ?,token,?,?,? FROM links WHERE token=? AND kind='payment'""",
                (session, amount, currency, now(), token),
            )

    def record_open(self, provider_id):
        with self.db(True) as db:
            stamp = now()
            db.execute("INSERT OR IGNORE INTO open_events VALUES (?,?)", (provider_id, stamp))
            db.execute("UPDATE messages SET opened=COALESCE(opened,?) WHERE provider_id=?",
                       (stamp, provider_id))

    def demo_open(self, message_id):
        with self.db() as db:
            row = db.execute(
                """SELECT m.provider_id FROM messages m JOIN contacts c ON c.id=m.contact_id
                   WHERE m.id=? AND m.status='accepted' AND c.channel='email'""", (message_id,),
            ).fetchone()
        if not row:
            raise Invalid("Select an email accepted by the demo sender.")
        self.record_open(row["provider_id"])


    def known_emails(self, addresses):
        if not addresses:
            return {}
        with self.db() as db:
            values = ",".join("?" for _ in addresses)
            rows = db.execute(f"SELECT address,opted_in,suppressed FROM contacts WHERE channel='email' AND address IN ({values})",
                              addresses)
            return {row["address"]: ("Opted out" if row["suppressed"] else
                                    "Existing · opted in" if row["opted_in"] else "Existing · no consent")
                    for row in rows}
