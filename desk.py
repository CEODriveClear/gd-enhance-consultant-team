"""Customer lists, campaign queue, inbox and booking state."""
from contextlib import contextmanager
import bounces
import csv
from datetime import datetime, timedelta, timezone

from geography import backfill_places, local_today, mission_window, region_name
import hashlib
import html
import io
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from contacts_csv import contact_rows, mark_import, write_contacts
import prospects
import prospect_scale
import segments
from providers import ProviderError
from offers import OFFER_FIELDS, offer_reply, write_sequence

ROOT = Path(__file__).resolve().parent
YES = {"yes", "true", "1"}
SUBJECT_TOKENS = {
    "first_name", "full_name", "company", "business",
    "title", "city", "state", "location",
    "niche", "sub_niche", "website", "headcount", "owner",
}
TOKEN_FIELDS = SUBJECT_TOKENS | {"booking_link", "payment_link"}
STEP_LIMIT = {"email": 5, "sms": 3}
IMPORT_BATCH_ROWS = 4000
AUDIENCE_CONTACTS = """FROM contacts c LEFT JOIN prospect_channels pc ON pc.contact_id=c.id
    LEFT JOIN prospects p ON p.id=pc.prospect_id LEFT JOIN prospect_profiles pp ON pp.prospect_id=p.id"""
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
    raw_groups = re.findall(r"{([^{}]+)}", template)
    names = set()
    for group in raw_groups:
        if "|" in group:
            options = [part.strip() for part in group.split("|")]
            if len(options) < 2 or not any(options):
                raise Invalid("Spintax groups must have at least two options like {Hi|Hey|Hello}.")
        else:
            names.add(group)
    remaining = re.sub(r"{[^{}]+}", "", template)
    if names - TOKEN_FIELDS or "{" in remaining or "}" in remaining:
        raise Invalid("Use {first_name}, {company}, {business}, {booking_link}, or {payment_link} (or spintax like {Hi|Hey}).")
    return names


ROLE_EMAIL_LOCAL_PARTS = {
    "info", "sales", "support", "admin", "contact", "hello", "hi", "hey", "team", "office",
    "billing", "help", "marketing", "press", "media", "hr", "jobs", "careers", "noreply",
    "no-reply", "service", "services", "inquiries", "inquiry", "frontdesk", "reception",
    "general", "accounts", "mail", "email", "webmaster", "postmaster", "ops", "legal",
    "privacy", "booking", "bookings", "appointments", "schedule", "orders", "dispatch",
}

PERSONAL_MERGE_ALIASES = {
    "first_name": "first_name", "firstname": "first_name", "first name": "first_name",
    "fname": "first_name", "name": "first_name", "contact_name": "first_name",
    "contact name": "first_name", "lead_name": "first_name", "lead name": "first_name",
    "prospect_name": "first_name", "prospect name": "first_name", "recipient": "first_name",
    "recipient_name": "first_name", "recipient name": "first_name",
    "full_name": "full_name", "fullname": "full_name", "full name": "full_name",
    "company": "company", "company_name": "company", "company name": "company",
    "business_name": "company", "business name": "company", "practice": "company",
    "practice_name": "company", "practice name": "company", "firm": "company",
    "firm_name": "company", "firm name": "company", "law_firm": "company", "law firm": "company",
    "clinic": "company", "clinic_name": "company", "clinic name": "company",
    "office": "company", "office_name": "company", "office name": "company",
    "dental_office": "company", "dental office": "company", "dental_practice": "company", "dental practice": "company",
    "medspa": "company", "med_spa": "company", "med spa": "company", "studio": "company", "agency": "company",
    "organization": "company", "org": "company",
    "city": "city", "state": "state", "region": "state", "location": "location",
    "city_state": "location", "city, state": "location",
    "niche": "niche", "industry": "niche", "specialty": "niche", "vertical": "niche",
    "sub_niche": "sub_niche", "subniche": "sub_niche", "sub niche": "sub_niche",
    "sub-niche": "sub_niche", "sub_industry": "sub_niche", "sub industry": "sub_niche",
    "title": "title", "job_title": "title", "job title": "title", "role": "title",
    "website": "website", "url": "website", "domain": "website",
    "headcount": "headcount", "team_size": "headcount", "team size": "headcount",
    "business": "business", "sender": "business", "sender_name": "business", "sender name": "business",
    "owner": "owner", "account_owner": "owner", "account owner": "owner",
}


def infer_first_name_from_email(address):
    addr = (address or "").strip().lower()
    if "@" not in addr:
        return ""
    local = addr.split("@", 1)[0].split("+", 1)[0]
    if not local or local in ROLE_EMAIL_LOCAL_PARTS:
        return ""
    if re.search(r"[._-]", local):
        first = re.split(r"[._-]+", local)[0]
        if 2 <= len(first) <= 20 and first.isalpha() and first not in ROLE_EMAIL_LOCAL_PARTS:
            return first.capitalize()
    return ""


def normalize_inline_merge_tags(text):
    """Normalize [First Name], {{company}}, <First Name>, and {First Name} into canonical {tokens}."""
    if not text:
        return ""

    def _map(match):
        raw = match.group(1)
        key = re.sub(r"\s+", " ", raw.strip().lower())
        if "|" in key:
            return match.group(0)
        mapped = PERSONAL_MERGE_ALIASES.get(key) or PERSONAL_MERGE_ALIASES.get(key.replace("-", "_").replace(" ", "_"))
        if mapped:
            return "{" + mapped + "}"
        return match.group(0)

    out = re.sub(r"\{\{\s*([^{}\n]{1,48})\s*\}\}", _map, text)
    out = re.sub(r"\[\s*([^\[\]\n]{2,40})\s*\]", _map, out)
    out = re.sub(r"<\s*([A-Za-z][A-Za-z0-9 _-]{1,36})\s*>", _map, out)
    out = re.sub(r"\{\s*([A-Za-z][A-Za-z0-9 _-]{1,36})\s*\}", _map, out)
    return out


def resolve_spintax(text, seed_key=""):
    """Deterministically resolve {option1|option2|...} spintax per recipient without touching merge tokens."""
    if not text or "|" not in text:
        return text
    index = [0]

    def pick(match):
        group = match.group(1)
        if "|" not in group:
            return match.group(0)
        options = [part.strip() for part in group.split("|") if part.strip()]
        if not options:
            return ""
        idx = index[0]
        index[0] += 1
        digest = hashlib.sha256(f"{seed_key}:{idx}:{group}".encode("utf-8")).digest()
        choice = int.from_bytes(digest[:4], "big") % len(options)
        return options[choice]

    return re.sub(r"{([^{}]+)}", pick, text)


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
        self.crm_encryption_key = get("CRM_ENCRYPTION_KEY", "").strip()
        self.default_sender_name = get("DEFAULT_SENDER_NAME", "Mark Saffa").strip()
        self.default_sender_title = get("DEFAULT_SENDER_TITLE", "Co-Founder, GD Enhance").strip()
        self.default_sender_phone = get("DEFAULT_SENDER_PHONE", "918.779.8971").strip()
        self.lead_places_file = get("LEAD_PLACES_FILE", "").strip()
        self.hunter_key = get("HUNTER_API_KEY", "").strip()
        self.leadfinder_provider = get("LEADFINDER_PROVIDER", "mock").strip().lower()
        self.instantly_key = get("INSTANTLY_API_KEY", "").strip()
        self.google_places_key = get("GOOGLE_PLACES_API_KEY", "").strip()
        default_media = self.db.parent / ("studio_media_live" if self.live else "studio_media_demo")
        self.studio_media_dir = Path(get("STUDIO_MEDIA_DIR", str(default_media)))
        self.studio_s3_bucket = get("STUDIO_S3_BUCKET", "").strip()
        self.studio_s3_endpoint = get("STUDIO_S3_ENDPOINT", "").strip()
        self.studio_s3_region = get("STUDIO_S3_REGION", "auto").strip()
        self.studio_s3_access_key = get("STUDIO_S3_ACCESS_KEY", "").strip()
        self.studio_s3_secret_key = get("STUDIO_S3_SECRET_KEY", "").strip()
        try:
            self.studio_storage_quota_gb = max(1, int(get("STUDIO_STORAGE_QUOTA_GB", "500") or "500"))
        except ValueError:
            self.studio_storage_quota_gb = 500
        self.twilio_sid = get("TWILIO_ACCOUNT_SID", "")
        self.twilio_token = get("TWILIO_AUTH_TOKEN", "")
        self.twilio_service = get("TWILIO_MESSAGING_SERVICE_SID", "")
        self.twilio_voice_number = get("TWILIO_VOICE_NUMBER", "").strip()
        self.agent_phone = get("AGENT_PHONE", "").strip()
        self.postmark_token = get("POSTMARK_SERVER_TOKEN", "")
        self.postmark_secret = get("POSTMARK_WEBHOOK_PASSWORD", "")
        self.smtp_user = get("SMTP_USER", "").strip().lower()
        self.smtp_password = get("SMTP_PASSWORD", "")
        self.smtp_host = get("SMTP_HOST", "mail.privateemail.com" if self.smtp_user else "").strip()
        self.smtp_port = int(get("SMTP_PORT", "465") or "465")
        self.smtp_from_name = get("SMTP_FROM_NAME", self.business).strip()
        self.smtp_daily_cap = max(1, int(get("SMTP_DAILY_CAP", "100") or "100"))
        self.imap_host = get("IMAP_HOST", self.smtp_host).strip()
        self.imap_port = int(get("IMAP_PORT", "993") or "993")
        self.imap_user = get("IMAP_USER", self.smtp_user).strip().lower()
        self.imap_password = get("IMAP_PASSWORD", self.smtp_password)
        self.imap_sync_interval = max(10, int(get("IMAP_SYNC_INTERVAL", "30") or "30"))
        self.email_from = get("EMAIL_FROM", self.smtp_user)
        self.email_reply_to = get("EMAIL_REPLY_TO", self.smtp_user)
        self.email_stream = get("EMAIL_BROADCAST_STREAM", "")
        # Self-hosted engagement tracking (tracking.py) is on for every send path unless switched off.
        # TRACK_BULK_OPENS is the legacy name for the open switch and is only read when
        # TRACK_EMAIL_OPENS is unset.
        self.track_bulk_opens = get("TRACK_BULK_OPENS", "true").lower() in YES
        self.track_opens = get("TRACK_EMAIL_OPENS", "true" if self.track_bulk_opens else "false").lower() in YES
        self.track_clicks = get("TRACK_EMAIL_CLICKS", "true").lower() in YES
        self.tracking_base_url = (get("TRACKING_BASE_URL", "").strip() or self.base_url).rstrip("/")
        self.track_personal_emails = get("TRACK_PERSONAL_EMAILS", "false").lower() in YES
        try:
            self.tracking_retention_days = max(1, int(get("TRACKING_RETENTION_DAYS", "395") or "395"))
        except ValueError:
            self.tracking_retention_days = 395
        self.openai_key = get("OPENAI_API_KEY", "")
        self.openai_model = get("OPENAI_MODEL", "gpt-4.1-mini")
        self.anthropic_key = get("ANTHROPIC_API_KEY", "").strip()
        self.anthropic_model = get("ANTHROPIC_MODEL", "claude-haiku-4-5").strip()
        self.ses_region = get("AWS_REGION", get("AWS_DEFAULT_REGION", "")).strip()
        self.ses_from = get("SES_FROM_EMAIL", "").strip()
        self.ses_reply_to = get("SES_REPLY_TO", "").strip()
        self.ses_domain = get("SES_DOMAIN", "").strip().lower()
        self.ses_config_set = get("SES_CONFIGURATION_SET", "").strip()
        self.ses_event_queue = get("SES_EVENT_QUEUE_URL", "").strip()
        self.ses_topic = get("SES_EVENT_TOPIC_ARN", "").strip()
        try:
            self.ses_daily_cap = int(get("SES_DAILY_CAP", "100"))
            self.ses_max_rate = int(get("SES_MAX_PER_SECOND", "1"))
        except ValueError as exc:
            raise Invalid("SES daily and per-second caps must be positive whole numbers.") from exc
        if self.ses_daily_cap < 1 or self.ses_max_rate < 1:
            raise Invalid("SES daily and per-second caps must be positive whole numbers.")
        for address in (self.ses_from, self.ses_reply_to):
            if address:
                address_for("email", address)
        if self.ses_event_queue:
            from ses_bulk import valid_feedback_queue
            if not valid_feedback_queue(self.ses_event_queue):
                raise Invalid("SES_EVENT_QUEUE_URL must be an Amazon SQS standard queue URL.")
        self.stripe_link = get("STRIPE_PAYMENT_LINK", "")
        self.stripe_secret = get("STRIPE_WEBHOOK_SECRET", "")
        self.sms_ready = bool(re.fullmatch(r"AC[0-9a-fA-F]{32}", self.twilio_sid)
                              and self.twilio_token and re.fullmatch(r"MG[0-9a-fA-F]{32}", self.twilio_service))
        self.smtp_ready = bool(self.smtp_host and self.smtp_user and self.smtp_password)
        self.imap_ready = bool(self.imap_host and self.imap_user and self.imap_password)
        self.postmark_ready = bool(self.postmark_token and len(self.postmark_secret) >= 24
                                   and self.email_from and self.email_reply_to and self.email_stream and self.address)
        self.email_ready = self.smtp_ready or self.postmark_ready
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

    @property
    def secret_key(self):
        return self.crm_encryption_key or self.admin_password or f"gd-local:{self.db}"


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
        self.scale_installed = False
        self.providers = providers
        self._event_lock = threading.Lock()
        self._event_rev = 1
        self._event_last = "init"
        settings.db.parent.mkdir(parents=True, exist_ok=True)
        with self.db() as db:
            db.executescript((ROOT / "schema.sql").read_text())
        self.migrate()
        with self.db() as db:
            prospect_scale.install(db)
        self.scale_installed = True
        from mailbox import MailboxManager
        from unibox import VoiceManager
        self.mailbox = MailboxManager(self)
        self.voice = VoiceManager(self)
        from tracking import Tracker
        self.tracking = Tracker(self)
        import tracking_settings
        tracking_settings.apply(self)  # DB-saved tracking settings override the environment defaults
        if hasattr(self.providers, "attach_mailbox"):
            self.providers.attach_mailbox(self.mailbox)

    def tracking_nightly(self):
        """Nightly upkeep hook: purge old email events and refresh hot-lead status."""
        import tracking_settings
        return tracking_settings.nightly(self)

    def bump_event(self, kind="update"):
        with self._event_lock:
            self._event_rev += 1
            self._event_last = kind
            return self._event_rev

    def pulse(self, db=None):
        with self._event_lock:
            rev = self._event_rev
            last_event = self._event_last
        stamp = now()

        def _query(conn):
            unread_replies = conn.execute(
                """SELECT COUNT(DISTINCT contact_id) FROM messages
                   WHERE kind='inbound' AND status IN ('review','pending_ai','classifying')"""
            ).fetchone()[0]
            # Explicit lead_status!='lead' allows SQLite to use partial covering index contacts_lead_status.
            interested_count = conn.execute(
                "SELECT COUNT(*) FROM contacts WHERE lead_status!='lead' AND suppressed=0 AND lead_status='interested'"
            ).fetchone()[0]
            due_tasks = conn.execute(
                "SELECT COUNT(*) FROM tasks WHERE completed_at IS NULL AND due_at<=?",
                (stamp + 86400,),
            ).fetchone()[0]
            overdue_tasks = conn.execute(
                "SELECT COUNT(*) FROM tasks WHERE completed_at IS NULL AND due_at<?",
                (stamp,),
            ).fetchone()[0]
            return unread_replies, interested_count, due_tasks, overdue_tasks

        if db is not None:
            unread_replies, interested_count, due_tasks, overdue_tasks = _query(db)
        else:
            with self.db() as conn:
                unread_replies, interested_count, due_tasks, overdue_tasks = _query(conn)
        return {
            "rev": rev,
            "last_event": last_event,
            "unread_replies": unread_replies,
            "interested_count": interested_count,
            "due_tasks": due_tasks,
            "overdue_tasks": overdue_tasks,
            "ts": stamp,
        }

    def email_is_ready(self):
        return bool(self.s.postmark_ready or self.s.smtp_ready or self.mailbox.ready)

    def unsubscribe_url(self, contact_id, db=None):
        if not contact_id:
            return ""
        import hmac as _hmac
        if db is not None:
            db.execute("INSERT OR IGNORE INTO bulk_state(id,unsubscribe_key) VALUES (1,?)", (secrets.token_hex(32),))
            key_hex = db.execute("SELECT unsubscribe_key FROM bulk_state WHERE id=1").fetchone()[0]
        else:
            with self.db(True) as conn:
                conn.execute("INSERT OR IGNORE INTO bulk_state(id,unsubscribe_key) VALUES (1,?)", (secrets.token_hex(32),))
                key_hex = conn.execute("SELECT unsubscribe_key FROM bulk_state WHERE id=1").fetchone()[0]
        sig = _hmac.digest(bytes.fromhex(key_hex), f"unsubscribe:{int(contact_id)}".encode(), "sha256").hex()
        return f"{self.s.base_url}/unsubscribe/{int(contact_id)}-{sig}"

    def migrate(self):
        with self.db(True) as db:
            for table, columns in {
                "contacts": {"lead_status": "TEXT NOT NULL DEFAULT 'lead'",
                             "lead_status_source": "TEXT NOT NULL DEFAULT ''",
                             "lead_status_reason": "TEXT NOT NULL DEFAULT ''",
                             "phone": "TEXT NOT NULL DEFAULT ''",
                             "bad_email": "INTEGER NOT NULL DEFAULT 0",
                             "bad_email_reason": "TEXT NOT NULL DEFAULT ''"},
                "campaigns": {"offer_json": "TEXT NOT NULL DEFAULT '{}'",
                              "sequence_json": "TEXT NOT NULL DEFAULT '[]'",
                              "starts": "INTEGER NOT NULL DEFAULT 0", "next_batch": "INTEGER",
                              "window_json": "TEXT NOT NULL DEFAULT '{}'",
                              "audience_json": "TEXT NOT NULL DEFAULT '{}'",
                              "variant_b_json": "TEXT NOT NULL DEFAULT '{}'",
                              "cancelled": "INTEGER NOT NULL DEFAULT 0",
                              "tracking_json": "TEXT NOT NULL DEFAULT '{}'"},
                "messages": {"step": "INTEGER NOT NULL DEFAULT 0", "variant": "TEXT NOT NULL DEFAULT 'A'",
                             "delivery": "TEXT NOT NULL DEFAULT ''", "delivery_detail": "TEXT NOT NULL DEFAULT ''",
                             "send_attempted": "INTEGER", "clicked": "INTEGER",
                             "unsubscribe": "INTEGER NOT NULL DEFAULT 0", "niche_slug": "TEXT NOT NULL DEFAULT ''",
                             "email_message_id": "TEXT NOT NULL DEFAULT ''",
                             "body_html": "TEXT NOT NULL DEFAULT ''",
                             "bulk_run_id": "INTEGER",
                             "track_ref": "TEXT NOT NULL DEFAULT ''"},
                "prospects": {"deal_value_cents": "INTEGER NOT NULL DEFAULT 0",
                              "deal_probability": "INTEGER NOT NULL DEFAULT 0",
                              "expected_close": "TEXT NOT NULL DEFAULT ''"},
                "bulk_runs": {"variant_b": "TEXT NOT NULL DEFAULT '{}'",
                              "sender_domain": "TEXT NOT NULL DEFAULT ''",
                              "from_email": "TEXT NOT NULL DEFAULT ''",
                              "from_name": "TEXT NOT NULL DEFAULT ''",
                              "reply_to": "TEXT NOT NULL DEFAULT ''",
                              "window_json": "TEXT NOT NULL DEFAULT '{}'",
                              "tracking_json": "TEXT NOT NULL DEFAULT '{}'"},
                "bulk_members": {"variant": "TEXT NOT NULL DEFAULT 'A'"},
                "bulk_attempts": {"variant": "TEXT NOT NULL DEFAULT 'A'"},
                "imports": {"consent_confirmed": "INTEGER NOT NULL DEFAULT 1"},
                "voice_config": {"provider": "TEXT NOT NULL DEFAULT 'cloudtalk'",
                                 "ct_key_id": "TEXT NOT NULL DEFAULT ''",
                                 "ct_key_secret": "TEXT NOT NULL DEFAULT ''",
                                 "ct_agent_id": "TEXT NOT NULL DEFAULT ''",
                                 "ct_agent_name": "TEXT NOT NULL DEFAULT ''"},
                "users": {"sub_role": "TEXT NOT NULL DEFAULT ''",
                          "whatsapp_phone": "TEXT NOT NULL DEFAULT ''",
                          "avatar_url": "TEXT NOT NULL DEFAULT ''",
                          "weekly_capacity_hours": "REAL NOT NULL DEFAULT 40.0",
                          "timezone": "TEXT NOT NULL DEFAULT 'America/Chicago'"},
            }.items():
                existing = {row["name"] for row in db.execute(f"PRAGMA table_info({table})")}
                for column, definition in columns.items():
                    if column not in existing:
                        db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
            # Upgrade legacy users table CHECK constraint if it predates supervisor/editor roles.
            user_ddl = db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='users'").fetchone()
            if user_ddl and user_ddl["sql"] and "'editor'" not in user_ddl["sql"]:
                db.execute("""CREATE TABLE users_new (
                    id INTEGER PRIMARY KEY,
                    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
                    email TEXT NOT NULL DEFAULT '',
                    name TEXT NOT NULL DEFAULT '',
                    role TEXT NOT NULL DEFAULT 'rep' CHECK (role IN ('admin','rep','supervisor','editor')),
                    sub_role TEXT NOT NULL DEFAULT '',
                    whatsapp_phone TEXT NOT NULL DEFAULT '',
                    avatar_url TEXT NOT NULL DEFAULT '',
                    weekly_capacity_hours REAL NOT NULL DEFAULT 40.0,
                    timezone TEXT NOT NULL DEFAULT 'America/Chicago',
                    password_hash TEXT NOT NULL,
                    ct_agent_id TEXT NOT NULL DEFAULT '',
                    signature_json TEXT NOT NULL DEFAULT '{}',
                    active INTEGER NOT NULL DEFAULT 1,
                    created INTEGER NOT NULL
                )""")
                db.execute("""INSERT INTO users_new(
                        id, username, email, name, role, sub_role, whatsapp_phone, avatar_url,
                        weekly_capacity_hours, timezone, password_hash, ct_agent_id, signature_json, active, created
                    )
                    SELECT id, username, email, name, role, sub_role, whatsapp_phone, avatar_url,
                           weekly_capacity_hours, timezone, password_hash, ct_agent_id, signature_json, active, created
                    FROM users""")
                db.execute("DROP TABLE users")
                db.execute("ALTER TABLE users_new RENAME TO users")
            db.execute("DROP INDEX IF EXISTS one_followup")
            db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS one_followup_per_step
                          ON messages(replied_to,step) WHERE kind='followup'""")
            db.execute("""CREATE INDEX IF NOT EXISTS message_campaign_attempts ON messages(campaign_id,send_attempted)
                          WHERE send_attempted IS NOT NULL AND kind IN ('initial','followup')""")
            profiles = {row["name"] for row in db.execute("PRAGMA table_info(prospect_profiles)")}
            for column in ("city", "region", "country", *prospects.PROFILE_FIELDS):
                if column not in profiles:
                    db.execute(f"ALTER TABLE prospect_profiles ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
            db.execute("""CREATE INDEX IF NOT EXISTS leadfinder_linkedin ON prospect_profiles(
                           lower(rtrim(replace(replace(replace(linkedin,'https://',''),'http://',''),'www.',''),'/'))
                       ) WHERE linkedin != ''""")
            db.execute("CREATE INDEX IF NOT EXISTS prospect_profiles_region ON prospect_profiles(region, prospect_id)")
            db.execute("CREATE INDEX IF NOT EXISTS prospect_profiles_niche_region ON prospect_profiles(niche_slug,region,prospect_id)")
            for column in ("country", "sub_niche", "headcount", "owner", "outreach_status", "email_verification"):
                db.execute(f"CREATE INDEX IF NOT EXISTS prospect_profiles_{column} ON prospect_profiles({column},prospect_id)")
            db.execute("CREATE INDEX IF NOT EXISTS message_review_contact ON messages(contact_id) WHERE status='review'")
            db.execute("CREATE INDEX IF NOT EXISTS message_bulk_run ON messages(bulk_run_id, contact_id, id)")
            db.execute("CREATE INDEX IF NOT EXISTS message_track_ref ON messages(track_ref) WHERE track_ref != ''")
            db.execute("CREATE INDEX IF NOT EXISTS prospects_deals ON prospects(stage, deal_value_cents, deal_probability) WHERE deal_value_cents > 0")
            db.execute("CREATE INDEX IF NOT EXISTS contacts_bad_email ON contacts(id) WHERE bad_email = 1")
            db.execute("CREATE INDEX IF NOT EXISTS bulk_attempts_contact ON bulk_attempts(contact_id)")
            db.execute("CREATE INDEX IF NOT EXISTS contacts_lead_status ON contacts(lead_status) WHERE lead_status != 'lead' AND suppressed = 0")
            db.execute("CREATE INDEX IF NOT EXISTS messages_inbound_kind ON messages(kind, status, contact_id, id) WHERE kind = 'inbound'")
            if set(segments.DERIVED_FIELDS) - profiles:
                segments.backfill(db, True)
            # Auto-migrate legacy single mailbox_config row into multi-inbox mailboxes table if empty.
            if db.execute("SELECT COUNT(*) FROM mailboxes").fetchone()[0] == 0:
                legacy = db.execute("SELECT * FROM mailbox_config WHERE id=1").fetchone()
                if legacy and legacy["email"] and legacy["password"] and legacy["enabled"]:
                    db.execute(
                        """INSERT OR IGNORE INTO mailboxes(
                               email, from_name, smtp_host, smtp_port, imap_host, imap_port,
                               username, password, daily_cap, enabled, is_primary, updated
                           ) VALUES (?,?,?,?,?,?,?,?,?,1,1,?)""",
                        (legacy["email"], legacy["from_name"], legacy["smtp_host"], legacy["smtp_port"],
                         legacy["imap_host"], legacy["imap_port"], legacy["username"] or legacy["email"],
                         legacy["password"], legacy["daily_cap"] or 100, legacy["updated"] or now()),
                    )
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
            if {"city", "region", "country"} - profiles:
                backfill_places(db)
        import appointments
        appointments.backfill_booked_meetings(self)

    def campaign_window(self, data):
        window = data.get("window")
        if window is None:
            return {"days": [0, 1, 2, 3, 4], "start": 9, "end": 17,
                    "timezone": self.s.timezone.key, "daily_limit": 0}
        if not isinstance(window, dict):
            raise Invalid("Enter a send window.")
        start, end = number(window, "start", 0, 23), number(window, "end", 1, 24)
        if start >= end:
            raise Invalid("End the send window after it starts.")
        days = window.get("days")
        if not isinstance(days, list) or not 1 <= len(days) <= 7 or any(type(d) is not int or d not in range(7) for d in days):
            raise Invalid("Choose at least one sending day.")
        zone = field(window, "timezone", 64)
        try:
            ZoneInfo(zone)
        except (ValueError, ZoneInfoNotFoundError) as exc:
            raise Invalid("Choose a valid sending timezone.") from exc
        return {"start": start, "end": end, "days": sorted(set(days)), "timezone": zone,
                "daily_limit": number(window, "daily_limit", 0, 10000)}

    def outreach_time(self, stamp, window=None):
        if not self.s.live:
            return stamp
        window = window or self.campaign_window({})
        local = datetime.fromtimestamp(stamp, ZoneInfo(window["timezone"]))
        if local.weekday() in window["days"] and window["start"] <= local.hour < window["end"]:
            return stamp
        if local.hour >= window["end"]:
            local += timedelta(days=1)
        while local.weekday() not in window["days"]:
            local += timedelta(days=1)
        return int(local.replace(hour=window["start"], minute=0, second=0, microsecond=0).timestamp())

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
        db = sqlite3.connect(self.s.db, timeout=15)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA busy_timeout=15000")
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("PRAGMA synchronous=NORMAL")
        db.execute("PRAGMA cache_size=-16384")
        db.execute("PRAGMA mmap_size=268435456")
        if write:
            db.execute("PRAGMA temp_store=MEMORY")
        try:
            with self.write_transaction(db) if write else db:
                yield db
        finally:
            db.close()

    @contextmanager
    def write_transaction(self, db):
        db.execute("BEGIN IMMEDIATE")
        with db:
            yield
            if self.scale_installed:
                prospect_scale.flush(db)

    @contextmanager
    def bulk_writer(self):
        with self.db() as db:
            db.execute("PRAGMA temp_store=MEMORY")
            db.execute("PRAGMA cache_size=-32768")
            db.execute("PRAGMA wal_autocheckpoint=4096")
            yield db

    @property
    def uploads(self):
        return self.s.db.with_name(self.s.db.name + "-uploads")

    def csv_entries(self, stream, *, consent_confirmed):
        return contact_rows(stream, field, read_date, address_for, Invalid, YES, consent_confirmed=consent_confirmed)

    def import_csv(self, data):
        name = field(data, "list_name", 80)
        csv_text = field(data, "csv", 2_000_000).lstrip("\ufeff")
        consent_confirmed = data.get("confirm_consent") is True
        rows, errors = [], []
        for record, problems in self.csv_entries(io.StringIO(csv_text, newline=""), consent_confirmed=consent_confirmed):
            if record:
                rows.append(record)
            errors.extend(problems)
        if not rows:
            raise Invalid("No valid prospect records were found. " + " ".join(errors[:4]))
        with self.db(True) as db:
            write_contacts(db, name, rows)
        return {"valid": len({item[:2] for record in rows for item in record.channels}), "errors": errors[:25], "error_count": len(errors)}

    def register_upload(self, job_id, list_name, size, *, consent_confirmed=False):
        with self.db(True) as db:
            db.execute(
                """INSERT INTO imports(id,list_name,status,size_bytes,created,updated,consent_confirmed)
                   VALUES (?,?,'queued',?,?,?,?)""", (job_id, list_name, size, now(), now(), consent_confirmed),
            )

    def import_jobs(self):
        with self.db() as db:
            return [dict(row, errors=json.loads(row["errors"])) for row in db.execute(
                """SELECT * FROM imports ORDER BY CASE WHEN status IN ('queued','processing') THEN 0 ELSE 1 END,
                   created DESC LIMIT 30""",
            )]

    def commit_import_batch(self, job, processed, contacts, error_count, sample, *, db):
        with self.write_transaction(db):
            if contacts:
                write_contacts(db, job["list_name"], contacts)
            db.execute(
                """UPDATE imports SET records=?, contact_channels=contact_channels+?,
                   error_count=error_count+?,errors=?,updated=? WHERE id=?""",
                (processed, sum(len(record.channels) for record in contacts), error_count, json.dumps(sample), now(), job["id"]),
            )

    def process_import(self, stop):
        with self.db() as db:
            if not db.execute("SELECT 1 FROM imports WHERE status IN ('queued','processing') LIMIT 1").fetchone():
                return False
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
            with self.bulk_writer() as writer, path.open(encoding="utf-8-sig", newline="") as stream:
                entries = self.csv_entries(stream, consent_confirmed=bool(job["consent_confirmed"]))
                for count, (record, issues) in enumerate(entries, 1):
                    if stop.is_set():
                        return True
                    if count <= completed:
                        continue
                    if record:
                        batch.append(record)
                    error_count += len(issues)
                    sample.extend(issues[:max(0, 25 - len(sample))])
                    if count % IMPORT_BATCH_ROWS == 0:
                        self.commit_import_batch(job, count, batch, error_count, sample, db=writer)
                        completed, batch, error_count = count, [], 0
                if count > completed:
                    self.commit_import_batch(job, count, batch, error_count, sample, db=writer)
        except (Invalid, OSError, UnicodeError) as exc:
            detail = str(exc) if isinstance(exc, Invalid) else "The upload could not be read as UTF-8 CSV."
            with self.db(True) as db:
                mark_import(db, job["id"], "failed", detail)
        else:
            with self.db(True) as db:
                result = db.execute("SELECT contact_channels,records,error_count FROM imports WHERE id=?", (job["id"],)).fetchone()
                if result["contact_channels"] or result["records"] > result["error_count"]:
                    mark_import(db, job["id"], "done")
                else:
                    mark_import(db, job["id"], "failed", "No valid prospect records were found.")
        path.unlink(missing_ok=True)
        if count >= 50_000:
            with self.db() as db:
                db.execute("PRAGMA analysis_limit=1000")
                db.execute("PRAGMA optimize=0x10002")
        return True

    def make_message(self, db, contact, campaign, kind, body, subject="", due=None, reply=None, step=0, variant="A", niche_slug=""):
        stamp = now()
        return db.execute(
            """INSERT INTO messages(contact_id,campaign_id,kind,body,subject,status,due,created,updated,replied_to,step,variant,niche_slug)
               VALUES (?,?,?,?,?,'queued',?,?,?,?,?,?,?)""",
            (contact, campaign, kind, body, subject, due or stamp, stamp, stamp, reply, step, variant, niche_slug),
        ).lastrowid

    def subject(self, data, required=False):
        subject = normalize_inline_merge_tags(field(data, "subject", 130, required))
        if "\n" in subject or "\r" in subject:
            raise Invalid("The email subject must be a single line.")
        if placeholders(subject) - SUBJECT_TOKENS:
            raise Invalid("Subjects support {first_name}, {company}, and {business}.")
        return subject

    def sequence_data(self, data, channel):
        limit = 1000 if channel == "sms" else 12000
        steps = data.get("steps", [])
        if not isinstance(steps, list) or len(steps) > STEP_LIMIT[channel]:
            raise Invalid(f"Use up to {STEP_LIMIT[channel]} follow-ups on this channel.")
        sequence, previous = [], 0
        for step in steps:
            if not isinstance(step, dict):
                raise Invalid("Each follow-up needs a delay and message.")
            hours = number(step, "hours", 1, 1440)
            if hours <= previous:
                raise Invalid("Follow-up delays must increase.")
            text = normalize_inline_merge_tags(field(step, "body", limit))
            item = {"hours": hours, "body": text}
            if channel == "email" and (subject := self.subject(step)):
                item["subject"] = subject
            sequence.append(item)
            previous = hours
        return sequence

    def first_send(self, data, window=None):
        starts = field(data, "starts", 40, False)
        stamp = now()
        starts = self.outreach_time(max(stamp, read_date(starts) if starts else stamp), window)
        if starts > now() + 90 * 86400:
            raise Invalid("Schedule the initial message within 90 days.")
        return starts

    def followup_times(self, first, sequence, window=None):
        last_hours, due = 0, first
        for step in sequence:
            due = self.outreach_time(due + (step["hours"] - last_hours) * 3600, window)
            last_hours = step["hours"]
            yield due, step

    def plan(self, data):
        channel = channel_of(data)
        window = self.campaign_window(data)
        first = self.first_send(data, window)
        sequence = self.sequence_data(data, channel)
        return {"times": [first, *(due for due, _ in self.followup_times(first, sequence, window))]}

    def campaign_content(self, data):
        channel = channel_of(data)
        subject = self.subject(data, required=True) if channel == "email" else ""
        limit = 1000 if channel == "sms" else 12000
        body = normalize_inline_merge_tags(field(data, "body", limit))
        sequence = self.sequence_data(data, channel)
        tokens = placeholders(body)
        for step in sequence:
            tokens |= placeholders(step["body"])
        variant = data.get("variant_b")
        if variant is not None and not isinstance(variant, dict):
            raise Invalid("Enter a message for variant B.")
        if variant is not None:
            variant = {"body": normalize_inline_merge_tags(field(variant, "body", limit, channel == "sms")) or body,
                       "subject": (self.subject(variant) or subject) if channel == "email" else ""}
            tokens |= placeholders(variant["body"])
            if variant == {"body": body, "subject": subject}:
                raise Invalid("Change the subject or message for variant B.")
        if ("payment_link" in tokens or data.get("auto_payment") is True) and not self.s.payments_ready:
            raise Invalid("Configure a Stripe payment link and webhook to include a payment link.")
        return subject, body, sequence, variant

    def niche_sequences(self, data, *, draft=False):
        overrides = data.get("niche_sequences", {})
        if not isinstance(overrides, dict) or len(overrides) > 50:
            raise Invalid("Use up to 50 niche-specific sequences.")
        if overrides and channel_of(data) != "email":
            raise Invalid("Niche-specific sequences are available for email.")
        result = {}
        for slug, copy in overrides.items():
            if not isinstance(slug, str) or len(slug) > 160 or slug != segments.niche_slug(slug) or not isinstance(copy, dict):
                raise Invalid("Choose valid niche-specific copy.")
            title = self.subject(copy)
            body = field(copy, "body", 12000, False)
            if not title and not body and "steps" not in copy:
                continue
            item = {"subject": title, "body": body}
            if "steps" in copy:
                item["steps"] = self.sequence_data(copy, "email")
            if not draft:
                prepared = {**data, **item, "subject": title or data.get("subject", ""),
                            "body": body or data.get("body", ""), "variant_b": None}
                title, body, sequence, _ = self.campaign_content(prepared)
                item = {"subject": title, "body": body, "steps": sequence}
            result[slug] = item
        return result

    def launch(self, data):
        with self.db(True) as db:
            return self.queue_campaign(db, data)

    @staticmethod
    def tracking_choice(data):
        """Per-campaign ``{"opens": bool, "clicks": bool}`` override saved atomically with the campaign."""
        tracking = data.get("tracking") if isinstance(data.get("tracking"), dict) else {}
        return {key: tracking[key] for key in ("opens", "clicks") if isinstance(tracking.get(key), bool)}

    def queue_campaign(self, db, data):
        if data.get("confirm_send") is not True:
            raise Invalid("Confirm the campaign send.")
        request_id = field(data, "request_id", 80)
        existing = db.execute("SELECT id,next_batch FROM campaigns WHERE request_id=?", (request_id,)).fetchone()
        if existing:
            return {"campaign_id": existing["id"], "duplicate": True, "next_batch": existing["next_batch"]}
        channel = channel_of(data)
        self.require_sender(channel)
        if data.get("auto_reply") is True and self.s.live and not (self.s.openai_key or self.s.anthropic_key):
            raise Invalid("Connect Claude or OpenAI, or turn off automatic replies.")
        name = field(data, "name", 100)
        subject, body, sequence, variant = self.campaign_content(data)
        overrides = self.niche_sequences(data)
        offer = self.offer_data(data) if data.get("offer") is not None else {}
        window = self.campaign_window(data)
        starts = self.first_send(data, window)
        audience, contacts, has_more, fingerprint = self.audience(db, data)
        if len(contacts) != number(data, "expected_recipients", 0, 1000) or (
            ("criteria" in audience or "audience_key" in data) and data.get("audience_key") != fingerprint
        ):
            raise Invalid("The audience changed. Review the recipient batch again.")
        if not contacts:
            raise Invalid("There are no eligible recipients in this batch.")
        default_contacts = [contact for contact in contacts if contact["niche_slug"] not in overrides]
        if variant and len(default_contacts) < 2:
            raise Invalid("An A/B test needs at least two eligible recipients using the main sequence.")
        next_batch = contacts[-1]["id"] if has_more else None
        campaign = db.execute(
            """INSERT INTO campaigns(request_id,name,channel,subject,body,followup,delay_hours,auto_reply,auto_payment,
                      created,offer_json,sequence_json,starts,next_batch,window_json,audience_json,variant_b_json,
                      tracking_json)
               VALUES (?,?,?,?,?,'',0,?,?,?,?,?,?,?,?,?,?,?)""",
            (request_id, name, channel, subject, body, data.get("auto_reply") is True,
             data.get("auto_payment") is True, now(), json.dumps(offer), json.dumps(sequence), starts,
             next_batch, json.dumps(window), json.dumps(audience), json.dumps(variant or {}),
             json.dumps(self.tracking_choice(data))),
        ).lastrowid
        db.executemany("INSERT INTO campaign_niche_sequences VALUES (?,?,?,?,?)", (
            (campaign, slug, copy["subject"], copy["body"], json.dumps(copy["steps"])) for slug, copy in overrides.items()
        ))
        variant_b_ids = set()
        if variant:
            shuffled = sorted(default_contacts, key=lambda c: hashlib.sha256(f"{request_id}:{c['id']}".encode()).digest())
            variant_b_ids = {c["id"] for c in shuffled[(len(shuffled) + 1) // 2:]}
        for contact in contacts:
            slug = contact["niche_slug"]
            copy = overrides.get(slug)
            version = "N" if copy else "B" if contact["id"] in variant_b_ids else "A"
            content = copy or (variant if version == "B" else {"body": body, "subject": subject})
            self.make_message(db, contact["id"], campaign, "initial", content["body"], content["subject"], starts,
                              variant=version, niche_slug=slug)
        return {"campaign_id": campaign, "queued": len(contacts), "starts": starts, "next_batch": next_batch}

    def require_sender(self, channel):
        if self.s.live and not (self.s.sms_ready if channel == "sms" else self.email_is_ready()):
            raise Invalid(f"Connect a live {channel} sender first.")

    def audience_source(self, db, data, *, for_send=False, allow_unfiltered=False):
        channel = channel_of(data)
        segment_id = number({"segment_id": 0, **data}, "segment_id", 0)
        stage = field(data, "stage", 20, False)
        if stage and stage not in prospects.STAGES:
            raise Invalid("Choose a valid pipeline stage.")
        scope = {"stage": stage}
        clauses, params = ["c.channel=?"], [channel]
        if segment_id or data.get("criteria") is not None or "filters" in data:
            saved = self.segment_record(db, segment_id) if segment_id else None
            criteria = saved["criteria"] if saved else self.prospect_criteria(data.get("criteria", data))
            if not allow_unfiltered:
                segments.require_segment(criteria["filters"], Invalid)
            scope.update(segment_id=segment_id, segment_name=saved["name"] if saved else "", criteria=criteria)
            list_id = criteria["list_id"]
            selected, values = prospects.criteria_scope(criteria, indexed=prospect_scale.indexed_search(db))
            facets, facet_values = segments.predicates(criteria["filters"])
            clauses += ["p.id IS NOT NULL", *selected, *facets]
            params += values + facet_values
            if criteria.get("engagement"):
                engaged, engaged_values = segments.engagement_predicate(criteria["engagement"])
                clauses.append(engaged)
                params += engaged_values
            if stage and stage != criteria["stage"]:
                clauses.append(f"{prospects.STAGE_SQL}=?")
                params.append(stage)
        else:
            list_id = number({"list_id": 0, **data}, "list_id", 0)
            if not list_id:
                raise Invalid("Choose a segment or customer list.")
            if stage and for_send:
                clauses.append(f"{prospects.STAGE_SQL}=?")
                params.append(stage)
        if list_id:
            customer_list = db.execute("SELECT name FROM lists WHERE id=?", (list_id,)).fetchone()
            if customer_list is None:
                raise Invalid("Choose a customer list.")
            list_name = customer_list["name"]
            if for_send and db.execute("SELECT 1 FROM imports WHERE list_name=? AND status IN ('queued','processing') LIMIT 1",
                                       (list_name,)).fetchone():
                raise Invalid("Wait for this list’s import to finish.")
            clauses.append("EXISTS(SELECT 1 FROM list_members lm WHERE lm.list_id=? AND lm.contact_id=c.id)")
            params.append(list_id)
            if "criteria" not in scope:
                scope.update(list_id=list_id, list_name=list_name)
        return scope, clauses, params

    def audience(self, db, data):
        limit = number({"recipient_limit": 1000, **data}, "recipient_limit", 1, 1000)
        after = number({"after_contact_id": 0, **data}, "after_contact_id", 0)
        channel = channel_of(data)
        scope, clauses, params = self.audience_source(db, data, for_send=True)
        clauses.append("c.suppressed=0")
        source = AUDIENCE_CONTACTS
        order = "c.id"
        if channel == "sms":
            clauses.append("c.opted_in=1")
            if prospect_scale.ready(db):
                source = source.replace("FROM contacts c", "FROM scale_eligible qe CROSS JOIN contacts c ON c.id=qe.id")
                clauses.append("qe.channel=?")
                params.append(channel)
                order = "qe.id"
        elif list_id := (scope.get("criteria") or scope)["list_id"]:
            source = source.replace("FROM contacts c", "FROM list_members picked CROSS JOIN contacts c ON c.id=picked.contact_id")
            clauses.append("picked.list_id=?")
            params.append(list_id)
            order = "picked.contact_id"
        clauses.append(f"{order}>?")
        params.append(after)
        rows = db.execute(
            f"""SELECT c.id,c.name,c.address,p.name AS prospect_name,p.company,COALESCE(pp.niche_slug,'') AS niche_slug
                {source}{segments.where(clauses)} ORDER BY {order} LIMIT ?""",
            (*params, limit + 1),
        ).fetchall()
        scope.update(recipient_limit=limit, after_contact_id=after)
        batch = rows[:limit]
        members = [(row["id"], row["niche_slug"]) for row in batch]
        ids = json.dumps([scope, channel, members], separators=(",", ":"))
        return scope, batch, len(rows) > limit, hashlib.sha256(ids.encode()).hexdigest()

    def recipient_batch(self, data):
        with self.db() as db:
            _, rows, more, fingerprint = self.audience(db, data)
        return {"count": len(rows), "has_more": more, "audience_key": fingerprint}

    def suppress(self, db, channel, address, detail="Contact opted out"):
        db.execute(
            """INSERT INTO contacts(channel,address,name,opted_in,consent_source,consent_at,suppressed)
               VALUES (?,?,'',0,'','',1)
               ON CONFLICT(channel,address) DO UPDATE SET suppressed=1""", (channel, address),
        )
        db.execute(
            """UPDATE messages SET status='skipped', detail=?, updated=?
               WHERE contact_id=(SELECT id FROM contacts WHERE channel=? AND address=?)
               AND status IN ('queued','pending_ai','classifying')""", (detail, now(), channel, address),
        )

    def mark_bad_email(self, db, address, reason="Email bounced", *, contact_id=0):
        """Flag an email address that hard-bounced or was refused so its prospect moves to the Bad email tab.

        Only addresses the CRM actually emailed are flagged; a bounce report that quotes some other address
        changes nothing. Returns the number of contacts flagged."""
        reason = (reason or "Email bounced")[:140]
        if contact_id:
            target, params = "id=?", (int(contact_id),)
        else:
            try:
                address = address_for("email", address)
            except Invalid:
                return 0
            target, params = "address=?", (address,)
        rows = db.execute(
            f"""SELECT id,address FROM contacts c WHERE channel='email' AND {target} AND bad_email=0
                 AND (EXISTS(SELECT 1 FROM messages m WHERE m.contact_id=c.id AND m.kind!='inbound')
                      OR EXISTS(SELECT 1 FROM bulk_attempts a WHERE a.contact_id=c.id))""", params,
        ).fetchall()
        for row in rows:
            db.execute("UPDATE contacts SET bad_email=1, bad_email_reason=? WHERE id=?", (reason, row["id"]))
            # Stop any further sends to an address that cannot receive mail.
            self.suppress(db, "email", row["address"], "Email bounced")
            try:
                db.execute("""INSERT INTO scale_dirty(prospect_id)
                              SELECT COALESCE((SELECT prospect_id FROM prospect_channels WHERE contact_id=?), -?) WHERE 1
                              ON CONFLICT(prospect_id) DO NOTHING""", (row["id"], row["id"]))
            except sqlite3.OperationalError:
                pass
        if rows:
            self.bump_event("stage")
        return len(rows)

    def receive(self, channel, address, body, source, provider_flag="", automated=False,
                subject="", sender_name="", received_at=None, message_id_header="", body_html=""):
        stamp = int(received_at) if received_at else now()
        clean_subject = re.sub(r"[\r\n]+", " ", str(subject or "")).strip()[:180]
        clean_name = re.sub(r"[\r\n]+", " ", str(sender_name or "")).strip()[:120]
        clean_msg_id = re.sub(r"[\r\n]+", " ", str(message_id_header or "")).strip()[:180]
        clean_html = str(body_html or "")[:1_500_000]
        with self.db(True) as db:
            if db.execute("SELECT id FROM messages WHERE source_id=?", (source,)).fetchone():
                return False
            stop = provider_flag == "STOP" or (not automated and opt_out(channel, body))
            if stop:
                self.suppress(db, channel, address)
            contact = db.execute("SELECT * FROM contacts WHERE channel=? AND address=?", (channel, address)).fetchone()
            if not contact:
                db.execute("INSERT INTO contacts(channel,address,name,opted_in,consent_source,consent_at) VALUES (?,?,?,0,'','')",
                           (channel, address, clean_name))
                contact = db.execute("SELECT * FROM contacts WHERE channel=? AND address=?", (channel, address)).fetchone()
            elif clean_name and not (contact["name"] or "").strip():
                db.execute("UPDATE contacts SET name=? WHERE id=?", (clean_name, contact["id"]))
            last = db.execute(
                """SELECT m.*,c.auto_reply,c.paused,c.cancelled FROM messages m JOIN campaigns c ON c.id=m.campaign_id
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
            elif last and last["auto_reply"] and not (last["paused"] or last["cancelled"]) and contact["opted_in"] and body:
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
                """INSERT INTO messages(contact_id,campaign_id,kind,subject,body,status,due,created,updated,source_id,detail,variant,unsubscribe,email_message_id,body_html)
                   VALUES (?,?,'inbound',?,?,?,?,?,?,?,?,?,?,?,?)""",
                (contact["id"], campaign, clean_subject, body, status, stamp, stamp, stamp, source, detail,
                 last["variant"] if last else "A", stop, clean_msg_id, clean_html),
            )
            self.bump_event("inbound")
            return True

    def claim(self, queued, working):
        stamp = now()
        with self.db() as db:
            if not db.execute(
                """SELECT 1 FROM messages m LEFT JOIN campaigns cp ON cp.id=m.campaign_id
                   WHERE m.status=? AND m.due<=?
                     AND ((COALESCE(cp.paused,0)=0 AND COALESCE(cp.cancelled,0)=0) OR m.kind='manual')
                   LIMIT 1""",
                (queued, stamp),
            ).fetchone():
                return None
        with self.db(True) as db:
            row = db.execute(
                """SELECT m.*,ct.address,ct.name,ct.channel,ct.opted_in,ct.suppressed,
                          cp.paused,cp.auto_reply,cp.followup,cp.delay_hours,
                          COALESCE(ns.sequence_json,cp.sequence_json) AS sequence_json,cp.window_json,
                          p.name AS prospect_name,p.company,
                          COALESCE(pp.title,'') AS title, COALESCE(pp.city,'') AS city,
                          COALESCE(pp.region,'') AS region, COALESCE(pp.location,'') AS location,
                          COALESCE(pp.niche,'') AS niche,
                          COALESCE(pp.sub_niche,'') AS sub_niche, COALESCE(pp.website,'') AS website,
                          COALESCE(pp.headcount,'') AS headcount, COALESCE(pp.owner,'') AS owner
                   FROM messages m JOIN contacts ct ON ct.id=m.contact_id
                   LEFT JOIN campaigns cp ON cp.id=m.campaign_id
                   LEFT JOIN campaign_niche_sequences ns ON ns.campaign_id=m.campaign_id AND ns.niche_slug=m.niche_slug
                   LEFT JOIN prospect_channels pc ON pc.contact_id=ct.id
                   LEFT JOIN prospects p ON p.id=pc.prospect_id
                   LEFT JOIN prospect_profiles pp ON pp.prospect_id=p.id
                   WHERE m.status=? AND m.due<=?
                     AND ((COALESCE(cp.paused,0)=0 AND COALESCE(cp.cancelled,0)=0) OR m.kind='manual')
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
                """SELECT m.status,ct.opted_in,ct.suppressed,cp.paused,cp.cancelled,
                          cp.subject,cp.auto_payment,cp.offer_json FROM messages m
                   JOIN contacts ct ON ct.id=m.contact_id JOIN campaigns cp ON cp.id=m.campaign_id
                   WHERE m.id=?""", (row["id"],),
            ).fetchone()
            if intent == "opt_out":
                self.suppress(db, row["channel"], row["address"])
                db.execute("UPDATE messages SET status='handled',detail='Opted out',unsubscribe=1,updated=? WHERE id=?",
                           (now(), row["id"]))
                return True
            if current is None or current["status"] != "classifying":
                return True
            if current["suppressed"] or not current["opted_in"] or current["paused"] or current["cancelled"]:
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
                self.make_message(db, row["contact_id"], row["campaign_id"], "auto_reply", reply, subject,
                                  reply=row["id"], variant=row["variant"])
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

    def render(self, db, row, *, preview=False):
        row = dict(row)
        first_name = prospects.known_name(row.get("name")) or prospects.known_name(row.get("prospect_name"))
        company = prospects.known_name(row.get("company"))
        inferred_first = infer_first_name_from_email(row.get("address")) if not first_name else ""
        region_raw = (row.get("region") or "").strip()
        state_label = region_name(region_raw) if region_raw else ""
        city = (row.get("city") or "").strip()
        location = ", ".join(part for part in (city, state_label or region_raw) if part) or (row.get("location") or "").strip()

        def replace(match):
            name = match[1]
            if name == "first_name":
                if first_name and first_name.casefold() != company.casefold():
                    return first_name.split()[0]
                return inferred_first or "there"
            if name == "full_name":
                if first_name and first_name.casefold() != company.casefold():
                    return first_name
                return inferred_first or "there"
            if name == "company":
                return company or "your team"
            if name == "business":
                return self.s.business
            if name == "title":
                return (row.get("title") or "").strip() or "team leader"
            if name == "city":
                return city or "your area"
            if name == "state":
                return state_label or region_raw or "your state"
            if name == "location":
                return location or "your area"
            if name == "niche":
                return (row.get("niche") or "").strip() or "your industry"
            if name == "sub_niche":
                return (row.get("sub_niche") or "").strip() or (row.get("niche") or "").strip() or "your space"
            if name == "website":
                return (row.get("website") or "").strip() or "your website"
            if name == "headcount":
                return (row.get("headcount") or "").strip() or "your team"
            if name == "owner":
                return (row.get("owner") or "").strip() or self.s.business
            if preview:
                return "[Booking link]" if name == "booking_link" else "[Payment link]"
            if row.get("campaign_id") is None:
                return ""
            return self.link(db, row, "booking" if name == "booking_link" else "payment")

        norm_body = normalize_inline_merge_tags(row["body"])
        norm_subject = normalize_inline_merge_tags(row["subject"])
        pattern = (r"{(first_name|full_name|company|business|title|city|state|location|"
                   r"niche|sub_niche|website|headcount|owner|booking_link|payment_link)}")
        if row["kind"] == "manual":
            message = re.sub(pattern, replace, norm_body)
            subject = re.sub(pattern, replace, norm_subject)
        else:
            seed = f"{row.get('contact_id', '')}:{row.get('campaign_id', '')}:{row.get('run_id', '')}:{row.get('step', 0)}"
            message = resolve_spintax(re.sub(pattern, replace, norm_body), seed + ":body")
            subject = resolve_spintax(re.sub(pattern, replace, norm_subject), seed + ":subj")
        if row["channel"] == "sms":
            message = f"{self.s.business}: {message}\nReply STOP to unsubscribe."
            if len(message.encode("utf-16-le")) // 2 > 1500:
                raise Invalid("Rendered SMS is too long. Shorten the template.")
            return dict(row, body=message, subject="", html_body="")
        use_smtp = bool(getattr(self, "mailbox", None) and self.mailbox.ready)
        if use_smtp or (row["kind"] == "manual" and not self.s.postmark_ready):
            is_campaign = row["kind"] in ("initial", "followup")
            unsub_url = ""
            if preview:
                unsub_url = f"{self.s.base_url}/unsubscribe/preview"
            elif row.get("contact_id"):
                unsub_url = self.unsubscribe_url(row["contact_id"], db=db)
            plain, markup = self.mailbox.render_email(
                message,
                is_campaign=is_campaign,
                include_unsubscribe=True,
                unsubscribe_url=unsub_url,
                for_browser=preview,
            )
            return dict(row, raw_body=message, body=plain, subject=subject or "Your message",
                        html_body=markup, unsubscribe_url=unsub_url)
        disclosure = "Promotional message · " if row["kind"] in ("initial", "followup") else ""
        addr_line = f"\n{self.s.address}" if self.s.address else ""
        plain = f"{message}\n\n{disclosure}{self.s.business}{addr_line}\nTo unsubscribe, reply UNSUBSCRIBE."
        # Escaping content before linking keeps contact and operator text inert.
        paragraphs = html.escape(message).replace("\n", "<br>")
        paragraphs = re.sub(r"https://[^\s<]+|http://127\.0\.0\.1:\d+/[^\s<]+",
                            lambda m: '<a href="' + m[0] + '">' + m[0] + "</a>", paragraphs)
        addr_html = f"<br>{html.escape(self.s.address)}" if self.s.address else ""
        unsub_html = '<br><a href="{{{ pm:unsubscribe }}}">Unsubscribe</a>'
        markup = f"<p>{paragraphs}</p><p>{html.escape(disclosure + self.s.business)}{addr_html}{unsub_html}</p>"
        return dict(row, raw_body=message, body=plain, subject=subject or "Your message", html_body=markup)

    def delay_outreach(self, db, row, window, stamp):
        due = self.outreach_time(stamp, window)
        if due > stamp:
            db.execute("UPDATE messages SET status='queued',due=?,updated=? WHERE id=?", (due, stamp, row["id"]))
            return True
        if not window or not window["daily_limit"]:
            return False
        midnight = datetime.fromtimestamp(stamp, ZoneInfo(window["timezone"])).replace(
            hour=0, minute=0, second=0, microsecond=0,
        )
        attempts = db.execute(
            """SELECT COUNT(*) FROM messages WHERE campaign_id=? AND kind IN ('initial','followup')
               AND send_attempted>=?""", (row["campaign_id"], int(midnight.timestamp())),
        ).fetchone()[0]
        if attempts < window["daily_limit"]:
            return False
        due = self.outreach_time(int((midnight + timedelta(days=1)).timestamp()), window)
        db.execute(
            """UPDATE messages SET status='queued',due=?,updated=? WHERE id=? OR
               (campaign_id=? AND status='queued' AND kind IN ('initial','followup') AND due<?)""",
            (due, stamp, row["id"], row["campaign_id"], due),
        )
        return True

    def instrument_outgoing(self, db, row, outgoing):
        """Add the tracking pixel and click links to an email that is about to be sent (ref ``m{id}``).

        Personal one-to-one mail is left alone unless TRACK_PERSONAL_EMAILS is on, and a campaign's
        ``tracking_json`` can switch opens / clicks off for its own mail.  Call inside the write transaction.
        """
        if row["channel"] != "email" or not (outgoing.get("html_body") or outgoing.get("body")):
            return outgoing
        if row["kind"] not in ("initial", "followup") and not self.s.track_personal_emails:
            return outgoing
        overrides = ""
        if row["campaign_id"]:
            campaign = db.execute("SELECT tracking_json FROM campaigns WHERE id=?", (row["campaign_id"],)).fetchone()
            overrides = campaign["tracking_json"] if campaign else ""
        opens, clicks = (self.tracking.enabled(kind, overrides) for kind in ("opens", "clicks"))
        if not (opens or clicks):
            return outgoing
        ref = f"m{row['id']}"
        markup, plain = self.tracking.instrument(
            ref, outgoing.get("html_body") or "", outgoing.get("body") or "",
            unsubscribe_url=outgoing.get("unsubscribe_url") or "", opens=opens, clicks=clicks, db=db)
        db.execute("UPDATE messages SET track_ref=? WHERE id=?", (ref, row["id"]))
        return dict(outgoing, html_body=markup, body=plain)

    def dispatch(self):
        row = self.claim("queued", "sending")
        if row is None:
            return False
        window = json.loads(row["window_json"] or "{}")
        try:
            with self.db(True) as db:
                current = db.execute(
                    """SELECT c.opted_in,c.suppressed,p.paused,p.cancelled FROM contacts c
                       LEFT JOIN campaigns p ON p.id=? WHERE c.id=?""",
                    (row["campaign_id"], row["contact_id"]),
                ).fetchone()
                if current["cancelled"] and row["kind"] != "manual":
                    self.set_status(db, row["id"], "sending", "skipped", "Campaign cancelled")
                    return True
                if current["paused"] and row["kind"] != "manual":
                    self.set_status(db, row["id"], "sending", "queued")
                    return True
                if current["suppressed"]:
                    self.set_status(db, row["id"], "sending", "skipped", "Contact is suppressed")
                    return True
                if not current["opted_in"] and (row["channel"] == "sms" or row["kind"] == "auto_reply"):
                    self.set_status(db, row["id"], "sending", "skipped", "Consent is unavailable")
                    return True
                if row["kind"] in ("initial", "followup") and self.delay_outreach(db, row, window, now()):
                    return True
                if row["kind"] in ("followup", "auto_reply"):
                    answered = db.execute(
                        """SELECT 1 FROM messages WHERE contact_id=? AND id>? AND kind='inbound'
                           AND status!='ignored' LIMIT 1""", (row["contact_id"], row["replied_to"]),
                    ).fetchone()
                    if answered:
                        self.set_status(db, row["id"], "sending", "skipped", "Newer customer reply")
                        return True
                if row["kind"] == "followup" and db.execute(
                    """SELECT 1 FROM messages WHERE contact_id=? AND campaign_id=? AND id<?
                       AND delivery IN ('failed','bounced') LIMIT 1""",
                    (row["contact_id"], row["campaign_id"], row["id"]),
                ).fetchone():
                    self.set_status(db, row["id"], "sending", "skipped", "Previous delivery failed")
                    return True
                outgoing = self.render(db, row)
                if row["channel"] == "email":
                    prior_msg = db.execute(
                        """SELECT email_message_id FROM messages
                           WHERE contact_id=? AND kind='inbound' AND email_message_id!=''
                           ORDER BY id DESC LIMIT 1""",
                        (row["contact_id"],),
                    ).fetchone()
                    if prior_msg and prior_msg["email_message_id"]:
                        outgoing["in_reply_to"] = prior_msg["email_message_id"]
                stored_html = outgoing.get("html_body") or ""
                if stored_html and "cid:gd-signature-banner" in stored_html:
                    stored_html = stored_html.replace("cid:gd-signature-banner", self.mailbox.signature()["banner_url"])
                db.execute("UPDATE messages SET subject=?,rendered=?,body_html=?,send_attempted=? WHERE id=?",
                           (outgoing["subject"], outgoing["body"], stored_html, now(), row["id"]))
                # Stored copies stay clean (the CRM preview must not fire the pixel); only the sender gets tracking.
                outgoing = self.instrument_outgoing(db, row, outgoing)
            provider_id = self.providers.send(outgoing)
        except (ProviderError, Invalid) as exc:
            status = "unknown" if isinstance(exc, ProviderError) and exc.uncertain else "failed"
            with self.db(True) as db:
                confirmed = db.execute("SELECT provider_id FROM messages WHERE id=?", (row["id"],)).fetchone()[0]
                self.set_status(db, row["id"], "sending", "accepted" if confirmed else status,
                                "Provider confirmed the send" if confirmed else str(exc))
                if not confirmed and status == "failed" and bounces.is_bad_recipient(str(exc)):
                    self.mark_bad_email(db, "", str(exc), contact_id=row["contact_id"])
            return True
        with self.db(True) as db:
            self.set_status(db, row["id"], "sending", "accepted", provider_id=provider_id)
            db.execute("""UPDATE messages SET opened=COALESCE(opened,(SELECT opened FROM open_events WHERE provider_id=?)),
                          delivery=CASE WHEN ? THEN 'delivered' ELSE delivery END WHERE id=?""",
                       (provider_id, not self.s.live, row["id"]))
            if row["kind"] == "initial" or (window and row["kind"] == "followup"):
                self.queue_followups(db, row, window)
        return True

    def queue_followups(self, db, row, window):
        sequence = json.loads(row["sequence_json"])
        if not sequence and row["followup"]:
            sequence = [{"body": row["followup"], "hours": row["delay_hours"]}]
        step_index = row["step"]
        if step_index >= len(sequence):
            return
        anchor = row["replied_to"] or row["id"]
        state = db.execute(
            """SELECT m.delivery,c.opted_in,c.suppressed,p.cancelled,
                      EXISTS(SELECT 1 FROM messages r WHERE r.contact_id=c.id AND r.id>?
                             AND r.kind='inbound' AND r.status!='ignored') AS replied
               FROM messages m JOIN contacts c ON c.id=m.contact_id JOIN campaigns p ON p.id=m.campaign_id
               WHERE m.id=?""", (anchor, row["id"]),
        ).fetchone()
        if state["delivery"] in ("failed", "bounced") or (row["channel"] == "sms" and not state["opted_in"]) or (
            state["suppressed"] or state["replied"] or state["cancelled"]
        ):
            return
        first_subject = row["subject"] if not row["replied_to"] else db.execute(
            "SELECT subject FROM messages WHERE id=?", (anchor,),
        ).fetchone()[0]
        stamp = now()
        if window:
            step = sequence[step_index]
            delay = step["hours"] - (sequence[step_index - 1]["hours"] if step_index else 0)
            plans = [(step_index + 1, (self.outreach_time(stamp + delay * 3600, window), step))]
        else:
            plans = enumerate(self.followup_times(stamp, sequence), 1)
        for index, (due, step) in plans:
            self.make_message(db, row["contact_id"], row["campaign_id"], "followup", step["body"],
                              step.get("subject") or first_subject, due, anchor, index, row["variant"], row["niche_slug"])

    def recover_stale(self):
        cutoff = now() - 120
        with self.db() as db:
            stale = (
                db.execute("SELECT 1 FROM messages WHERE status IN ('sending','classifying') AND updated<? LIMIT 1", (cutoff,)).fetchone()
                or db.execute("SELECT 1 FROM campaign_tests WHERE status='sending' AND created<? LIMIT 1", (cutoff,)).fetchone()
            )
            if not stale:
                return
        with self.db(True) as db:
            db.execute("""UPDATE messages SET status='unknown',detail='Interrupted send. Check provider before resending.'
                          WHERE status='sending' AND updated<?""", (cutoff,))
            db.execute("""UPDATE messages SET status='review',detail='Interrupted AI classification'
                          WHERE status='classifying' AND updated<?""", (cutoff,))
            db.execute("""UPDATE campaign_tests SET status='unknown',detail='Check the provider before retrying.'
                          WHERE status='sending' AND created<?""", (cutoff,))

    def prospect_criteria(self, data):
        if not isinstance(data, dict):
            raise Invalid("Choose valid prospect filter settings.")
        stage = field(data, "stage", 20, False)
        called = field(data, "called", 10, False)
        if stage and stage not in prospects.STAGES:
            raise Invalid("Choose a valid prospect stage.")
        if called not in ("", "called", "uncalled"):
            raise Invalid("Choose a valid call filter.")
        criteria = {"list_id": number({"list_id": 0, **data}, "list_id", 0), "q": field(data, "q", 120, False),
                    "stage": stage, "called": called, "filters": segments.clean_filters(data.get("filters", {}), Invalid)}
        if engagement := segments.clean_engagement(data.get("engagement"), Invalid):
            criteria["engagement"] = engagement
        return criteria

    def directory_settings(self, data):
        criteria = self.prospect_criteria(data)
        sort = field(data, "sort", 24, False) or "default"
        direction = field(data, "direction", 8, False) or "asc"
        if sort not in (*prospects.DIRECTORY_FIELDS, "default") or direction not in ("asc", "desc"):
            raise Invalid("Choose a valid sort column and direction.")
        return {**criteria, "sort": sort, "direction": direction, "grouped": data.get("grouped") is True}

    def prospect_map(self, data):
        if data.get("directory") is True or "filters" in data or "sort" in data or data.get("grouped") is True:
            settings = self.directory_settings(data)
            offset = number({"offset": data.get("after", 0), **data}, "offset", 0)
            group = field(data, "group", 160, False) if "group" in data else None
            with self.db() as db:
                db.execute("BEGIN")
                keys = prospect_scale.facet_keys(data, Invalid)
                if data.get("facets_only") is True:
                    return {"options": prospects.directory_options(db, settings, keys, available_only=True)}
                cursor = data.get("cursor")
                if cursor is not None and (not isinstance(cursor, list) or len(cursor) not in (2, 4)
                        or type(cursor[-1]) is not int or cursor[-1] < 1
                        or any(not isinstance(value, str) or len(value) > 240 for value in cursor[:-1])):
                    raise Invalid("Choose a valid directory page.")
                return prospects.directory(db, settings, settings["sort"], settings["direction"].upper(), offset,
                                           grouped=settings["grouped"], group=group, facet_keys=keys, cursor=cursor)
        criteria = self.prospect_criteria(data)
        after = number({"after": 0, **data}, "after", 0)
        with self.db() as db:
            db.execute("BEGIN")
            return prospects.snapshot(db, criteria["list_id"], criteria["q"], criteria["called"], criteria["stage"], after)

    def saved_views(self):
        with self.db() as db:
            rows = db.execute("SELECT id,name,settings FROM saved_views ORDER BY name COLLATE NOCASE")
            return {"views": [dict(row, settings=json.loads(row["settings"])) for row in rows]}

    def save_view(self, data):
        name = field(data, "name", 100)
        settings = self.directory_settings(data.get("settings"))
        with self.db(True) as db:
            row = db.execute("""INSERT INTO saved_views(name,settings,created,updated) VALUES (?,?,?,?)
                              ON CONFLICT(name) DO UPDATE SET settings=excluded.settings,updated=excluded.updated
                              RETURNING id,name""", (name, json.dumps(settings), now(), now())).fetchone()
        return {**dict(row), "settings": settings}

    def segment_record(self, db, segment_id):
        row = db.execute("SELECT id,name,filters_json,created,updated FROM segments WHERE id=?", (segment_id,)).fetchone()
        if not row:
            raise Invalid("This segment is unavailable. Choose another segment.")
        return self.read_segment(row)

    def read_segment(self, row):
        entry = dict(row)
        entry["criteria"] = json.loads(entry.pop("filters_json"))
        return entry

    def segments(self):
        with self.db() as db:
            rows = db.execute("SELECT * FROM segments ORDER BY name COLLATE NOCASE")
            return {"segments": [self.read_segment(row) for row in rows]}

    def save_segment(self, data):
        name = field(data, "name", 100)
        criteria = self.prospect_criteria(data.get("criteria", data))
        segments.require_segment(criteria["filters"], Invalid)
        segment_id = number({"id": 0, **data}, "id", 0)
        encoded = json.dumps(criteria)
        stamp = now()
        with self.db(True) as db:
            try:
                if segment_id:
                    self.segment_record(db, segment_id)
                    db.execute("UPDATE segments SET name=?,filters_json=?,updated=? WHERE id=?",
                               (name, encoded, stamp, segment_id))
                else:
                    segment_id = db.execute("INSERT INTO segments(name,filters_json,created,updated) VALUES (?,?,?,?)",
                                            (name, encoded, stamp, stamp)).lastrowid
            except sqlite3.IntegrityError as exc:
                raise Invalid("A segment already uses that name.") from exc
            return self.segment_record(db, segment_id)

    def delete_segment(self, data):
        segment_id = number(data, "id")
        with self.db(True) as db:
            db.execute("DELETE FROM segments WHERE id=?", (segment_id,))
        return {"ok": True}

    def prospect(self, prospect_id):
        with self.db() as db:
            db.execute("BEGIN")
            detail = prospects.detail(db, prospect_id)
        if detail is None:
            raise Invalid("This prospect was not found.")
        return detail

    def prospect_permission(self, data):
        prospect_id, contact_id = number(data, "prospect_id"), number(data, "contact_id")
        if data.get("confirm_consent") is not True:
            raise Invalid("Confirm permission for this channel.")
        source = field(data, "source", 240)
        stamp = read_date(field(data, "consent_at", 50), past=True)
        date = datetime.fromtimestamp(stamp, timezone.utc).isoformat()
        with self.db(True) as db:
            contact = db.execute(
                """SELECT c.suppressed FROM prospect_channels pc JOIN contacts c ON c.id=pc.contact_id
                   WHERE pc.prospect_id=? AND c.id=?""", (prospect_id, contact_id),
            ).fetchone()
            if not contact or contact["suppressed"]:
                raise Invalid("Permission cannot be recorded for an unavailable or suppressed address.")
            db.execute(
                """UPDATE contacts SET opted_in=1,
                   consent_source=CASE WHEN consent_at<=? THEN ? ELSE consent_source END,
                   consent_at=MAX(consent_at,?) WHERE id=?""", (date, source, date, contact_id),
            )
        return self.prospect(prospect_id)

    def prospect_graph(self, data):
        search = field(data, "q", 120, False)
        with self.db() as db:
            db.execute("BEGIN")
            if search:
                return prospects.graph_matches(db, search, number({"through": 0, **data}, "through", 0))
            return prospects.graph_page(db, number(data, "after", 0), number(data, "through", 0))

    def prospect_stage(self, data):
        prospect_id = number(data, "prospect_id")
        stage = field(data, "stage", 20, False)
        if stage and stage not in prospects.MANUAL_STAGES:
            raise Invalid("Choose a valid prospect stage.")
        stage_to_status = {
            "engaged": "interested",
            "booked": "meeting_booked",
            "qualified": "meeting_completed",
            "won": "won",
            "lost": "not_interested",
        }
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
                mapped_status = stage_to_status.get(stage)
                if mapped_status:
                    db.execute(
                        """UPDATE contacts SET lead_status=?, lead_status_source='manual',
                                               lead_status_reason='Synced from pipeline stage'
                           WHERE id IN (SELECT contact_id FROM prospect_channels WHERE prospect_id=?)""",
                        (mapped_status, prospect_id),
                    )
        self.bump_event("stage")
        return self.prospect(prospect_id)

    def _clean_deal_fields(self, data, existing=None):
        existing = existing or {}
        if "deal_value_cents" in data and data["deal_value_cents"] is not None:
            deal_cents = number(data, "deal_value_cents", 0, 10_000_000_000)
        elif "deal_value" in data:
            raw_val = str(data.get("deal_value") or "").replace("$", "").replace(",", "").strip()
            if not raw_val:
                deal_cents = 0
            else:
                try:
                    deal_cents = max(0, min(10_000_000_000, int(round(float(raw_val) * 100))))
                except ValueError as exc:
                    raise Invalid("Enter a valid dollar amount for deal value.") from exc
        else:
            deal_cents = int(existing.get("deal_value_cents") or 0)
        if "deal_probability" in data and data["deal_probability"] is not None and str(data["deal_probability"]).strip() != "":
            try:
                prob = int(data["deal_probability"])
            except (TypeError, ValueError) as exc:
                raise Invalid("Deal probability must be a whole number from 0 to 100.") from exc
            if not 0 <= prob <= 100:
                raise Invalid("Deal probability must be between 0 and 100.")
        else:
            prob = int(existing.get("deal_probability") or 0)
        expected_close = field({"expected_close": existing.get("expected_close", ""), **data}, "expected_close", 10, False)
        if expected_close and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", expected_close):
            raise Invalid("Expected close date must use YYYY-MM-DD format.")
        return deal_cents, prob, expected_close

    def create_prospect(self, data):
        name = field(data, "name", 120, False)
        company = field(data, "company", 140, False)
        raw_email = field(data, "email", 254, False)
        raw_phone = field(data, "phone", 40, False)
        if not (name or company or raw_email or raw_phone):
            raise Invalid("Enter at least a name, company, email, or phone number.")
        email_addr = address_for("email", raw_email) if raw_email else ""
        phone_addr = address_for("sms", raw_phone) if raw_phone else ""
        stage = field(data, "stage", 20, False)
        if stage and stage not in prospects.MANUAL_STAGES:
            raise Invalid("Choose a valid pipeline stage.")
        deal_cents, prob, expected_close = self._clean_deal_fields(data)
        list_id = number({"list_id": 0, **data}, "list_id", 0)
        opted_in = 1 if data.get("opted_in") is True else 0
        consent_source = field(data, "consent_source", 240, False) if opted_in else ""
        consent_at = datetime.now(timezone.utc).isoformat() if opted_in else ""
        if opted_in and not consent_source:
            consent_source = "Manual CRM entry"
        profile_vals = {
            "niche": field(data, "niche", 120, False),
            "city": field(data, "city", 100, False),
            "region": field(data, "region", 40, False),
            "country": field(data, "country", 40, False),
            "location": field(data, "location", 160, False),
            "title": field(data, "title", 120, False),
            "website": field(data, "website", 240, False),
            "linkedin": field(data, "linkedin", 240, False),
            "owner": field(data, "owner", 100, False),
            "notes": field(data, "notes", 2000, False),
            "source": field(data, "source", 120, False) or "Manual",
            "headcount": field(data, "headcount", 60, False),
            "outreach_status": field(data, "outreach_status", 60, False),
            "email_verification": field(data, "email_verification", 60, False),
            "sub_niche": field(data, "sub_niche", 120, False),
        }
        import geography as _geo
        if profile_vals["region"] and not re.fullmatch(r"(US|CA)-[A-Z]{2}", profile_vals["region"]):
            profile_vals["region"] = _geo._match_region(profile_vals["region"]) or ""
        if profile_vals["region"] and not profile_vals["country"]:
            profile_vals["country"] = profile_vals["region"].split("-", 1)[0]
        if not profile_vals["location"]:
            profile_vals["location"] = ", ".join(p for p in (profile_vals["city"], _geo.region_name(profile_vals["region"]) or profile_vals["region"]) if p)
        profile_vals["niche_slug"] = segments.niche_slug(profile_vals["niche"])
        stamp = now()
        with self.db(True) as db:
            pid = db.execute(
                """INSERT INTO prospects(name, company, stage, created, deal_value_cents, deal_probability, expected_close)
                   VALUES (?,?,?,?,?,?,?)""",
                (name, company, stage or None, stamp, deal_cents, prob, expected_close),
            ).lastrowid
            cols = list(profile_vals.keys())
            db.execute(
                f"INSERT INTO prospect_profiles(prospect_id,{','.join(cols)}) VALUES (?,{','.join('?' for _ in cols)})",
                (pid, *(profile_vals[c] for c in cols)),
            )
            created_contacts = []
            for ch, addr in (("email", email_addr), ("sms", phone_addr)):
                if not addr:
                    continue
                existing_c = db.execute("SELECT id FROM contacts WHERE channel=? AND address=?", (ch, addr)).fetchone()
                if existing_c:
                    cid = existing_c["id"]
                    if name:
                        db.execute("UPDATE contacts SET name=CASE WHEN name='' THEN ? ELSE name END WHERE id=?", (name, cid))
                    if ch == "email" and phone_addr:
                        db.execute("UPDATE contacts SET phone=CASE WHEN phone='' THEN ? ELSE phone END WHERE id=?", (phone_addr, cid))
                else:
                    cid = db.execute(
                        """INSERT INTO contacts(channel, address, name, opted_in, consent_source, consent_at, phone)
                           VALUES (?,?,?,?,?,?,?)""",
                        (ch, addr, name or company, opted_in, consent_source, consent_at, phone_addr if ch == "email" else ""),
                    ).lastrowid
                db.execute("INSERT OR IGNORE INTO prospect_channels(contact_id, prospect_id) VALUES (?,?)", (cid, pid))
                created_contacts.append(cid)
            if list_id:
                if db.execute("SELECT 1 FROM lists WHERE id=?", (list_id,)).fetchone():
                    db.execute("INSERT OR IGNORE INTO prospect_lists(prospect_id, list_id) VALUES (?,?)", (pid, list_id))
                    for cid in created_contacts:
                        db.execute("INSERT OR IGNORE INTO list_members(list_id, contact_id) VALUES (?,?)", (list_id, cid))
        self.bump_event("prospect")
        return self.prospect(pid)

    def update_prospect(self, data):
        pid = number(data, "prospect_id")
        with self.db(True) as db:
            current = db.execute("SELECT * FROM prospects WHERE id=?", (pid,)).fetchone()
            if not current:
                raise Invalid("This prospect was not found.")
            prof = db.execute("SELECT * FROM prospect_profiles WHERE prospect_id=?", (pid,)).fetchone()
            prof_d = dict(prof) if prof else {}
            name = field({"name": current["name"], **data}, "name", 120, False)
            company = field({"company": current["company"], **data}, "company", 140, False)
            stage = field({"stage": current["stage"] or "", **data}, "stage", 20, False)
            if stage and stage not in prospects.MANUAL_STAGES:
                raise Invalid("Choose a valid pipeline stage.")
            deal_cents, prob, expected_close = self._clean_deal_fields(data, dict(current))
            db.execute(
                """UPDATE prospects SET name=?, company=?, stage=?, deal_value_cents=?, deal_probability=?, expected_close=?
                   WHERE id=?""",
                (name, company, stage or None, deal_cents, prob, expected_close, pid),
            )
            if current["stage"] != (stage or None):
                db.execute(
                    "INSERT INTO prospect_events(prospect_id,kind,value,created) VALUES (?,'stage',?,?)",
                    (pid, stage or "auto", now()),
                )
            import geography as _geo
            editable = ("niche", "sub_niche", "city", "region", "country", "location", "title",
                        "website", "linkedin", "owner", "notes", "source", "headcount",
                        "outreach_status", "email_verification")
            updated_prof = {k: field({k: prof_d.get(k, ""), **data}, k, 2000 if k == "notes" else 240, False) for k in editable}
            if updated_prof["region"] and not re.fullmatch(r"(US|CA)-[A-Z]{2}", updated_prof["region"]):
                updated_prof["region"] = _geo._match_region(updated_prof["region"]) or ""
            if updated_prof["region"] and not updated_prof["country"]:
                updated_prof["country"] = updated_prof["region"].split("-", 1)[0]
            if updated_prof["city"] or updated_prof["region"]:
                updated_prof["location"] = ", ".join(p for p in (
                    updated_prof["city"], _geo.region_name(updated_prof["region"]) or updated_prof["region"]
                ) if p)
            updated_prof["niche_slug"] = segments.niche_slug(updated_prof["niche"])
            cols = list(updated_prof.keys())
            db.execute(
                f"""INSERT INTO prospect_profiles(prospect_id,{','.join(cols)})
                    VALUES (?,{','.join('?' for _ in cols)})
                    ON CONFLICT(prospect_id) DO UPDATE SET {', '.join(f'{c}=excluded.{c}' for c in cols)}""",
                (pid, *(updated_prof[c] for c in cols)),
            )
            # Optional add/update email or phone channel
            raw_email = field(data, "email", 254, False) if "email" in data else ""
            raw_phone = field(data, "phone", 40, False) if "phone" in data else ""
            if raw_email:
                email_addr = address_for("email", raw_email)
                existing_c = db.execute("SELECT id FROM contacts WHERE channel='email' AND address=?", (email_addr,)).fetchone()
                cid = existing_c["id"] if existing_c else db.execute(
                    "INSERT INTO contacts(channel,address,name,opted_in,consent_source,consent_at) VALUES ('email',?,?,0,'','')",
                    (email_addr, name or company),
                ).lastrowid
                db.execute("INSERT OR IGNORE INTO prospect_channels(contact_id, prospect_id) VALUES (?,?)", (cid, pid))
            if raw_phone:
                phone_addr = address_for("sms", raw_phone)
                existing_p = db.execute("SELECT id FROM contacts WHERE channel='sms' AND address=?", (phone_addr,)).fetchone()
                cid = existing_p["id"] if existing_p else db.execute(
                    "INSERT INTO contacts(channel,address,name,opted_in,consent_source,consent_at) VALUES ('sms',?,?,0,'','')",
                    (phone_addr, name or company),
                ).lastrowid
                db.execute("INSERT OR IGNORE INTO prospect_channels(contact_id, prospect_id) VALUES (?,?)", (cid, pid))
                db.execute(
                    """UPDATE contacts SET phone=? WHERE channel='email' AND id IN (
                           SELECT contact_id FROM prospect_channels WHERE prospect_id=?
                       )""",
                    (phone_addr, pid),
                )
        self.bump_event("prospect")
        return self.prospect(pid)

    def delete_prospects(self, ids):
        clean_ids = sorted({int(x) for x in (ids or []) if type(x) is int and x > 0})[:10000]
        if not clean_ids:
            raise Invalid("Choose at least one prospect to delete.")
        deleted = 0
        with self.db(True) as db:
            for start in range(0, len(clean_ids), 500):
                batch = clean_ids[start:start + 500]
                placeholders_sql = ",".join("?" for _ in batch)
                db.execute(f"DELETE FROM tasks WHERE prospect_id IN ({placeholders_sql})", batch)
                db.execute(f"DELETE FROM prospect_events WHERE prospect_id IN ({placeholders_sql})", batch)
                db.execute(f"DELETE FROM prospect_lists WHERE prospect_id IN ({placeholders_sql})", batch)
                db.execute(f"DELETE FROM prospect_channels WHERE prospect_id IN ({placeholders_sql})", batch)
                db.execute(f"DELETE FROM prospect_profiles WHERE prospect_id IN ({placeholders_sql})", batch)
                db.execute(f"DELETE FROM prospect_business_keys WHERE prospect_id IN ({placeholders_sql})", batch)
                db.execute(f"DELETE FROM leadfinder_owned WHERE prospect_id IN ({placeholders_sql})", batch)
                deleted += db.execute(f"DELETE FROM prospects WHERE id IN ({placeholders_sql})", batch).rowcount
        self.bump_event("prospect")
        return {"deleted": deleted}

    def bulk_prospect_action(self, data):
        action = field(data, "action", 30)
        ids = data.get("ids")
        if data.get("criteria") is not None and not ids:
            criteria = self.prospect_criteria(data["criteria"])
            active = bool(criteria["list_id"] or criteria["q"] or criteria["stage"] or criteria["called"] or criteria["filters"])
            if not active:
                raise Invalid("Apply a filter or choose a list before running a bulk action on all matching prospects.")
            with self.db() as db:
                clauses, params = prospects.criteria_scope(criteria, include_stage=True)
                filter_where, filter_params = segments.predicates(criteria["filters"])
                all_clauses = clauses + filter_where
                all_params = params + filter_params
                where_sql = (" WHERE " + " AND ".join(all_clauses)) if all_clauses else ""
                rows = db.execute(
                    f"SELECT p.id {segments.PROSPECT_SOURCE}{where_sql} ORDER BY p.id LIMIT 10000",
                    all_params,
                ).fetchall()
                clean_ids = [int(r["id"]) for r in rows]
        else:
            if not isinstance(ids, list) or not ids:
                raise Invalid("Select at least one prospect.")
            clean_ids = sorted({int(x) for x in ids if type(x) is int and x > 0})[:5000]
        if not clean_ids:
            raise Invalid("Select valid prospects.")
        if action == "delete":
            return self.delete_prospects(clean_ids)
        stamp = now()
        with self.db(True) as db:
            if action == "set_stage":
                stage = field(data, "stage", 20, False)
                if stage and stage not in prospects.MANUAL_STAGES:
                    raise Invalid("Choose a valid pipeline stage.")
                for start in range(0, len(clean_ids), 500):
                    batch = clean_ids[start:start + 500]
                    placeholders_sql = ",".join("?" for _ in batch)
                    db.execute(f"UPDATE prospects SET stage=? WHERE id IN ({placeholders_sql})", [stage or None, *batch])
                    db.executemany(
                        "INSERT INTO prospect_events(prospect_id,kind,value,created) VALUES (?,'stage',?,?)",
                        [(pid, stage or "auto", stamp) for pid in batch],
                    )
                self.bump_event("prospect")
                return {"updated": len(clean_ids), "action": action}
            if action == "set_owner":
                owner = field(data, "owner", 100, False)
                db.executemany(
                    """INSERT INTO prospect_profiles(prospect_id, owner) VALUES (?,?)
                       ON CONFLICT(prospect_id) DO UPDATE SET owner=excluded.owner""",
                    [(pid, owner) for pid in clean_ids],
                )
                self.bump_event("prospect")
                return {"updated": len(clean_ids), "action": action}
            if action == "add_to_list":
                list_id = number(data, "list_id")
                if not db.execute("SELECT 1 FROM lists WHERE id=?", (list_id,)).fetchone():
                    raise Invalid("Choose an existing customer list.")
                for start in range(0, len(clean_ids), 500):
                    batch = clean_ids[start:start + 500]
                    placeholders_sql = ",".join("?" for _ in batch)
                    db.executemany(
                        "INSERT OR IGNORE INTO prospect_lists(prospect_id, list_id) VALUES (?,?)",
                        [(pid, list_id) for pid in batch],
                    )
                    db.execute(
                        f"""INSERT OR IGNORE INTO list_members(list_id, contact_id)
                            SELECT ?, contact_id FROM prospect_channels WHERE prospect_id IN ({placeholders_sql})""",
                        [list_id, *batch],
                    )
                self.bump_event("prospect")
                return {"updated": len(clean_ids), "action": action}
        raise Invalid("Choose a valid bulk action.")

    def export_prospects_csv(self, data):
        criteria = self.prospect_criteria(data or {})
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(["Name", "Company", "Title", "Email", "Phone", "Stage", "Deal Value ($)", "Niche", "City", "State/Province", "Country", "Owner", "Website", "LinkedIn", "Notes"])

        def safe(val):
            text = str(val or "")
            return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r", "\n") else text

        with self.db() as db:
            clauses, params = prospects.criteria_scope(criteria, include_stage=True)
            where_sql = (" WHERE " + " AND ".join(clauses)) if clauses else ""
            rows = db.execute(
                f"""SELECT p.id, p.name, p.company, {prospects.STAGE_SQL} AS stage, p.deal_value_cents,
                           COALESCE(pp.title,'') AS title, COALESCE(pp.niche,'') AS niche,
                           COALESCE(pp.city,'') AS city, COALESCE(pp.region,'') AS region,
                           COALESCE(pp.country,'') AS country, COALESCE(pp.owner,'') AS owner,
                           COALESCE(pp.website,'') AS website, COALESCE(pp.linkedin,'') AS linkedin,
                           COALESCE(pp.notes,'') AS notes,
                           (SELECT c.address FROM prospect_channels pc JOIN contacts c ON c.id=pc.contact_id
                            WHERE pc.prospect_id=p.id AND c.channel='email' ORDER BY c.suppressed,c.id LIMIT 1) AS email,
                           COALESCE(
                               (SELECT c.address FROM prospect_channels pc JOIN contacts c ON c.id=pc.contact_id
                                WHERE pc.prospect_id=p.id AND c.channel='sms' ORDER BY c.suppressed,c.id LIMIT 1),
                               (SELECT c.phone FROM prospect_channels pc JOIN contacts c ON c.id=pc.contact_id
                                WHERE pc.prospect_id=p.id AND c.phone!='' ORDER BY c.id LIMIT 1),
                               ''
                           ) AS phone
                    FROM prospects p LEFT JOIN prospect_profiles pp ON pp.prospect_id=p.id
                    {where_sql}
                    ORDER BY p.id LIMIT 25000""",
                params,
            ).fetchall()
        for r in rows:
            writer.writerow([
                safe(r["name"]), safe(r["company"]), safe(r["title"]), safe(r["email"]), safe(r["phone"]),
                safe(prospects.STAGES.get(r["stage"], r["stage"])),
                f"{(r['deal_value_cents'] or 0) / 100:.2f}",
                safe(r["niche"]), safe(r["city"]), safe(region_name(r["region"]) or r["region"]),
                safe(r["country"]), safe(r["owner"]), safe(r["website"]), safe(r["linkedin"]), safe(r["notes"]),
            ])
        return out.getvalue()

    def save_discovered_emails(self, data):
        list_id = number({"list_id": 0, **data}, "list_id", 0)
        list_name = field(data, "list_name", 80, False)
        items = data.get("emails")
        if not isinstance(items, list) or not items:
            raise Invalid("Select at least one discovered email to save.")
        if not list_id and not list_name:
            raise Invalid("Choose an existing list or enter a new list name.")
        stamp = now()
        saved = 0
        with self.db(True) as db:
            if not list_id:
                existing = db.execute("SELECT id FROM lists WHERE name=?", (list_name,)).fetchone()
                list_id = existing["id"] if existing else db.execute("INSERT INTO lists(name) VALUES (?)", (list_name,)).lastrowid
            elif not db.execute("SELECT 1 FROM lists WHERE id=?", (list_id,)).fetchone():
                raise Invalid("Selected customer list was not found.")
            for raw in items[:200]:
                if isinstance(raw, str):
                    raw_email, source = raw, "Website Email Finder"
                elif isinstance(raw, dict):
                    raw_email = str(raw.get("email") or "")
                    source = str(raw.get("source") or "Website Email Finder")[:240]
                else:
                    continue
                try:
                    addr = address_for("email", raw_email)
                except Invalid:
                    continue
                domain = addr.rsplit("@", 1)[-1]
                existing_c = db.execute("SELECT id FROM contacts WHERE channel='email' AND address=?", (addr,)).fetchone()
                if existing_c:
                    cid = existing_c["id"]
                    link = db.execute("SELECT prospect_id FROM prospect_channels WHERE contact_id=?", (cid,)).fetchone()
                    pid = link["prospect_id"] if link else None
                else:
                    cid = db.execute(
                        "INSERT INTO contacts(channel,address,name,opted_in,consent_source,consent_at) VALUES ('email',?,?,0,'','')",
                        (addr, ""),
                    ).lastrowid
                    pid = None
                if not pid:
                    pid = db.execute(
                        "INSERT INTO prospects(name,company,created) VALUES (?,?,?)",
                        ("", domain, stamp),
                    ).lastrowid
                    db.execute(
                        "INSERT OR IGNORE INTO prospect_profiles(prospect_id,website,source) VALUES (?,?,?)",
                        (pid, "https://" + domain, source),
                    )
                    db.execute("INSERT OR IGNORE INTO prospect_channels(contact_id,prospect_id) VALUES (?,?)", (cid, pid))
                db.execute("INSERT OR IGNORE INTO prospect_lists(prospect_id,list_id) VALUES (?,?)", (pid, list_id))
                db.execute("INSERT OR IGNORE INTO list_members(list_id,contact_id) VALUES (?,?)", (list_id, cid))
                saved += 1
        self.bump_event("prospect")
        return {"saved": saved, "list_id": list_id}

    # ---- Tasks & Follow-up Reminders ----

    def list_tasks(self, prospect_id=None, include_done=False, limit=100):
        clauses = []
        params = []
        if prospect_id:
            clauses.append("t.prospect_id=?")
            params.append(prospect_id)
        if not include_done:
            clauses.append("t.completed_at IS NULL")
        where_sql = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        with self.db() as db:
            rows = db.execute(
                f"""SELECT t.*, p.name AS prospect_name, p.company AS prospect_company,
                           c.address AS contact_address, c.name AS contact_name,
                           COALESCE(
                               NULLIF(c.phone,''),
                               (SELECT c2.address FROM prospect_channels pc2 JOIN contacts c2 ON c2.id=pc2.contact_id
                                WHERE pc2.prospect_id=t.prospect_id AND c2.channel='sms' LIMIT 1),
                               ''
                           ) AS phone
                    FROM tasks t
                    LEFT JOIN prospects p ON p.id=t.prospect_id
                    LEFT JOIN contacts c ON c.id=t.contact_id
                    {where_sql}
                    ORDER BY (t.completed_at IS NOT NULL), t.due_at ASC, t.id DESC
                    LIMIT ?""",
                (*params, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def create_task(self, data):
        title = field(data, "title", 180)
        kind = field({"kind": "followup", **data}, "kind", 20).lower()
        if kind not in ("call", "email", "meeting", "followup"):
            raise Invalid("Task kind must be call, email, meeting, or followup.")
        note = field(data, "note", 1000, False)
        assigned_to = field(data, "assigned_to", 80, False)
        prospect_id = number({"prospect_id": 0, **data}, "prospect_id", 0) or None
        contact_id = number({"contact_id": 0, **data}, "contact_id", 0) or None
        due_raw = field(data, "due_at", 40, False)
        if due_raw:
            due_at = read_date(due_raw)
        elif "due_days" in data and data["due_days"] is not None:
            days = number(data, "due_days", 0, 365)
            due_at = now() + days * 86400
        else:
            due_at = now() + 2 * 86400
        stamp = now()
        with self.db(True) as db:
            if contact_id and not prospect_id:
                link = db.execute("SELECT prospect_id FROM prospect_channels WHERE contact_id=?", (contact_id,)).fetchone()
                if link:
                    prospect_id = link["prospect_id"]
            tid = db.execute(
                """INSERT INTO tasks(prospect_id, contact_id, assigned_to, kind, title, note, due_at, created, updated)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (prospect_id, contact_id, assigned_to, kind, title, note, due_at, stamp, stamp),
            ).lastrowid
            row = dict(db.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone())
        self.bump_event("task")
        return {"task": row}

    def toggle_task(self, data):
        tid = number(data, "id")
        done = data.get("done")
        stamp = now()
        with self.db(True) as db:
            row = db.execute("SELECT completed_at FROM tasks WHERE id=?", (tid,)).fetchone()
            if not row:
                raise Invalid("Task not found.")
            new_done = (stamp if done is True else None) if isinstance(done, bool) else (None if row["completed_at"] else stamp)
            db.execute("UPDATE tasks SET completed_at=?, updated=? WHERE id=?", (new_done, stamp, tid))
            updated = dict(db.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone())
        self.bump_event("task")
        return {"task": updated}

    def delete_task(self, data):
        tid = number(data, "id")
        with self.db(True) as db:
            if not db.execute("DELETE FROM tasks WHERE id=?", (tid,)).rowcount:
                raise Invalid("Task not found.")
        self.bump_event("task")
        return {"ok": True}

    def pipeline_board(self, data=None):
        criteria = self.prospect_criteria(data or {})
        with self.db() as db:
            db.execute("BEGIN")
            return prospects.board(db, criteria)

    def today_summary(self):
        stamp = now()
        day_end = stamp + 86400
        import users as _users
        tasks = self.list_tasks(include_done=False, limit=30)
        with self.db() as db:
            hot_replies = [dict(r) for r in db.execute(
                """SELECT c.id, c.name, c.address, c.channel, c.lead_status, c.lead_status_reason,
                          m.subject, substr(m.body, 1, 180) AS body, m.created
                   FROM (SELECT contact_id, MAX(id) AS id FROM messages WHERE kind='inbound' GROUP BY contact_id) latest
                   JOIN messages m ON m.id=latest.id
                   JOIN contacts c ON c.id=latest.contact_id
                   WHERE c.suppressed=0 AND (c.lead_status IN ('interested','meeting_booked') OR m.status='review')
                   ORDER BY m.created DESC LIMIT 12"""
            ).fetchall()]
            upcoming_slots = [dict(r) for r in db.execute(
                """SELECT s.id, s.starts, s.booked, c.id AS contact_id, c.name, c.address, c.channel
                   FROM slots s LEFT JOIN contacts c ON c.id=s.contact_id
                   WHERE s.booked IS NOT NULL AND s.starts>=? AND s.starts<=?
                   ORDER BY s.starts ASC LIMIT 12""",
                (stamp - 3600, stamp + 7 * 86400),
            ).fetchall()]
            sent_today = db.execute(
                "SELECT COUNT(*) FROM messages WHERE kind!='inbound' AND status='accepted' AND created>=?",
                (stamp - 86400,),
            ).fetchone()[0]
            board = _users.leaderboard(db)
            mission = self._mission_payload(db)
        daily_cap = self.mailbox.total_daily_cap() if hasattr(self.mailbox, "total_daily_cap") else (self.mailbox.status().get("daily_cap") or 100)
        return {
            "tasks": tasks,
            "overdue_count": sum(1 for t in tasks if t["due_at"] < stamp),
            "due_today_count": sum(1 for t in tasks if t["due_at"] <= day_end),
            "hot_replies": hot_replies,
            "upcoming_appointments": upcoming_slots,
            "sent_today": sent_today,
            "daily_cap": daily_cap,
            "leaderboard": board,
            "mission": mission,
        }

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
        won = (prospect_scale.total(db, stage="won") if prospect_scale.ready(db) else
               db.execute("SELECT COUNT(*) FROM prospects WHERE stage='won'").fetchone()[0])
        deal_stats = db.execute(
            """SELECT COALESCE(SUM(CASE WHEN stage='won' THEN deal_value_cents ELSE 0 END), 0) AS won_deals_cents,
                      COALESCE(SUM(CASE WHEN COALESCE(stage,'') NOT IN ('won','lost') THEN deal_value_cents ELSE 0 END), 0) AS pipeline_total_cents,
                      COALESCE(SUM(CASE WHEN COALESCE(stage,'') NOT IN ('won','lost')
                                        THEN (deal_value_cents * CASE WHEN deal_probability>0 THEN deal_probability ELSE 25 END) / 100
                                        ELSE 0 END), 0) AS pipeline_weighted_cents,
                      SUM(CASE WHEN COALESCE(stage,'') NOT IN ('won','lost') THEN 1 ELSE 0 END) AS active_deals_count
               FROM prospects
               WHERE deal_value_cents > 0"""
        ).fetchone()
        won_deals_cents = int(deal_stats["won_deals_cents"] or 0)
        today = local_today(self.s.timezone)
        window = mission_window(goal["start_date"], goal["day_count"], today)
        if goal["revenue_mode"] == "manual":
            revenue = goal["manual_cents"] or 0
            source = "manual"
        elif (usd and usd["total"]) or won_deals_cents:
            revenue = (usd["cents"] if usd else 0) + won_deals_cents
            source = "payments" if (usd and usd["total"] and not won_deals_cents) else ("deals" if not (usd and usd["total"]) else "payments_and_deals")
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
            "won_deals_cents": won_deals_cents,
            "pipeline_total_cents": int(deal_stats["pipeline_total_cents"] or 0),
            "pipeline_weighted_cents": int(deal_stats["pipeline_weighted_cents"] or 0),
            "active_deals_count": int(deal_stats["active_deals_count"] or 0),
            "timezone": self.s.timezone.key,
            "today": today.isoformat(),
            "pace_needed_cents": pace_needed,
            "pace_actual_cents": None if window["elapsed_days"] == 0 else revenue // window["elapsed_days"],
            **window,
        }

    def mission(self):
        with self.db() as db:
            db.execute("BEGIN")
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
        return region, number(data, "list_id", 0), search, niche, call_filter, requested, field(data, "niche_slug", 160, False)

    def territory(self, data):
        _, list_id, search, niche, call_filter, requested, slug = self._territory_args(data)
        with self.db() as db:
            db.execute("BEGIN")
            return prospects.territory(db, list_id, search, niche, call_filter, requested, slug, data.get("options") is True)

    def territory_prospects(self, data):
        region, list_id, search, niche, call_filter, requested, slug = self._territory_args(data)
        if not region:
            raise Invalid("Choose a state or province.")
        after = number(data, "after", 0)
        with self.db() as db:
            db.execute("BEGIN")
            return prospects.territory_prospects(db, region, list_id, search, niche, call_filter, requested, after, slug)

    def dashboard(self):
        t0 = time.monotonic()
        with self.db() as db:
            db.execute("BEGIN")
            t_lists = time.monotonic()
            if prospect_scale.ready(db):
                totals_by_list = prospect_scale.list_totals(db)
                lists = [
                    {
                        "id": row["id"],
                        "name": row["name"],
                        "total": totals_by_list.get(row["id"], {}).get("email_total", 0)
                                 + totals_by_list.get(row["id"], {}).get("sms_total", 0),
                        "sms_total": totals_by_list.get(row["id"], {}).get("sms_total", 0),
                        "email_total": totals_by_list.get(row["id"], {}).get("email_total", 0),
                        "sms": totals_by_list.get(row["id"], {}).get("sms", 0),
                        "email": totals_by_list.get(row["id"], {}).get("email", 0),
                    }
                    for row in db.execute("SELECT id,name FROM lists ORDER BY name").fetchall()
                ]
            else:
                lists = db.execute(
                    """SELECT l.id,l.name, COUNT(lm.contact_id) AS total,
                              COUNT(*) FILTER (WHERE c.channel='sms') AS sms_total,
                              COUNT(*) FILTER (WHERE c.channel='email') AS email_total,
                              SUM(CASE WHEN c.channel='sms' AND c.opted_in=1 AND c.suppressed=0 THEN 1 ELSE 0 END) AS sms,
                              SUM(CASE WHEN c.channel='email' AND c.suppressed=0 THEN 1 ELSE 0 END) AS email
                       FROM lists l LEFT JOIN list_members lm ON lm.list_id=l.id
                       LEFT JOIN contacts c ON c.id=lm.contact_id GROUP BY l.id ORDER BY l.name""",
                ).fetchall()
            t_camp = time.monotonic()
            campaigns = db.execute(
                """SELECT p.id,p.name,p.channel,p.paused,p.created,p.starts,p.next_batch,
                          MIN(CASE WHEN m.status='queued' THEN m.due END) AS next_send,
                          SUM(CASE WHEN m.status='accepted' THEN 1 ELSE 0 END) AS sent,
                          SUM(CASE WHEN m.opened IS NOT NULL THEN 1 ELSE 0 END) AS opened,
                          SUM(CASE WHEN m.kind='inbound' AND m.status!='ignored' AND m.unsubscribe=0
                                   AND m.detail NOT IN ('Opted out','Contact opted out') THEN 1 ELSE 0 END) AS replies,
                          SUM(CASE WHEN m.status IN ('queued','sending') THEN 1 ELSE 0 END) AS queued,
                          SUM(CASE WHEN m.status IN ('failed','unknown') OR m.delivery IN ('failed','bounced') THEN 1 ELSE 0 END) AS issues,
                          SUM(CASE WHEN m.delivery='delivered' THEN 1 ELSE 0 END) AS delivered,p.cancelled,
                          (SELECT COUNT(*) FROM slots WHERE campaign_id=p.id) AS booked,
                          (SELECT COUNT(*) FROM payments a JOIN links b ON b.token=a.token WHERE b.campaign_id=p.id) AS paid
                   FROM campaigns p LEFT JOIN messages m ON m.campaign_id=p.id
                   GROUP BY p.id ORDER BY p.id DESC LIMIT 100""",
            ).fetchall()
            totals = dict(db.execute(
                """SELECT COALESCE(SUM(status='accepted'),0) AS sent,
                          COUNT(opened) AS opened,COALESCE(SUM(delivery='delivered'),0) AS delivered,
                          COALESCE(SUM(kind='inbound' AND status!='ignored' AND unsubscribe=0
                                      AND detail NOT IN ('Opted out','Contact opted out')),0) AS replies,
                          COALESCE(SUM(status='review'),0) AS review,
                          (SELECT COUNT(*) FROM slots WHERE booked IS NOT NULL) AS booked,
                          (SELECT COUNT(*) FROM payments) AS paid
                   FROM messages""",
            ).fetchone())
            t_inbox = time.monotonic()
            inbox = db.execute(
                """SELECT c.id,c.name,c.address,c.channel,c.opted_in,c.suppressed,
                          c.lead_status,c.lead_status_source,c.lead_status_reason,
                          COALESCE(NULLIF(c.phone,''),
                                   (SELECT c2.address FROM prospect_channels pc1
                                    JOIN prospect_channels pc2 ON pc2.prospect_id=pc1.prospect_id
                                    JOIN contacts c2 ON c2.id=pc2.contact_id AND c2.channel='sms'
                                    WHERE pc1.contact_id=c.id LIMIT 1),
                                   CASE WHEN c.channel='sms' THEN c.address ELSE '' END) AS phone,
                          m.campaign_id,m.subject,SUBSTR(m.body,1,300) AS body,m.created,m.updated,m.status,m.detail,m.kind
                   FROM (SELECT contact_id,MAX(id) AS id FROM messages
                         WHERE kind='inbound' OR status IN ('accepted','failed','unknown','queued') GROUP BY contact_id) latest
                   JOIN messages m ON m.id=latest.id JOIN contacts c ON c.id=latest.contact_id
                   ORDER BY m.created DESC, m.id DESC LIMIT 250""",
            ).fetchall()
            slots = db.execute(
                """SELECT s.id,s.starts,s.booked,c.name,c.address,c.channel,c.id AS contact_id FROM slots s
                   LEFT JOIN contacts c ON c.id=s.contact_id WHERE s.starts>? OR s.booked IS NOT NULL
                   ORDER BY CASE WHEN s.booked IS NOT NULL THEN 0 ELSE 1 END, s.starts ASC LIMIT 200""", (now(),),
            ).fetchall()
            t_mission = time.monotonic()
            mission = self._mission_payload(db)
            t_pulse = time.monotonic()
            pulse_data = self.pulse(db=db)
            t_db_end = time.monotonic()
        res = {
            "mode": "live" if self.s.live else "demo", "business": self.s.business,
            "channels": {"sms": not self.s.live or self.s.sms_ready, "email": not self.s.live or self.email_is_ready()},
            "mailbox": self.mailbox.status(),
            "signature": self.mailbox.signature(),
            "voice": self.voice.status(),
            "calls": self.voice.list_calls(limit=80),
            "open_tracking": not self.s.live or self.s.track_opens, "click_tracking": self.s.track_clicks,
            "timezone": self.s.timezone.key, "ai_ready": not self.s.live or bool(self.s.openai_key or self.s.anthropic_key),
            "claude_ready": not self.s.live or bool(self.s.anthropic_key), "payments_ready": self.s.payments_ready,
            "mailboxes": self.mailbox.list_mailboxes() if hasattr(self.mailbox, "list_mailboxes") else [],
            "pulse": pulse_data,
            "totals": totals, "lists": [dict(x) for x in lists], "campaigns": [dict(x) for x in campaigns],
            "inbox": [dict(x) for x in inbox], "slots": [dict(x) for x in slots],
            "mission": mission,
        }
        elapsed_ms = (time.monotonic() - t0) * 1000
        if elapsed_ms >= 500:
            print(
                f"[perf] /api/state {elapsed_ms:.0f}ms "
                f"(lists={(t_camp - t_lists) * 1000:.0f}ms, camp+tot={(t_inbox - t_camp) * 1000:.0f}ms, "
                f"inbox={(t_mission - t_inbox) * 1000:.0f}ms, mission={(t_pulse - t_mission) * 1000:.0f}ms, "
                f"pulse={(t_db_end - t_pulse) * 1000:.0f}ms, extra={(time.monotonic() - t_db_end) * 1000:.0f}ms)",
                flush=True,
            )
        return res

    def thread(self, contact_id):
        with self.db() as db:
            c = db.execute(
                """SELECT c.*,
                          COALESCE(NULLIF(c.phone,''),
                                   (SELECT c2.address FROM prospect_channels pc1
                                    JOIN prospect_channels pc2 ON pc2.prospect_id=pc1.prospect_id
                                    JOIN contacts c2 ON c2.id=pc2.contact_id AND c2.channel='sms'
                                    WHERE pc1.contact_id=c.id LIMIT 1),
                                   CASE WHEN c.channel='sms' THEN c.address ELSE '' END) AS resolved_phone
                   FROM contacts c WHERE c.id=?""",
                (contact_id,),
            ).fetchone()
            if c is None:
                raise Invalid("Contact was not found.")
            values = db.execute(
                """SELECT id,kind,COALESCE(rendered,body) AS body,body_html,subject,status,detail,delivery,delivery_detail,created,opened
                   FROM messages WHERE contact_id=? ORDER BY id DESC LIMIT 100""", (contact_id,),
            ).fetchall()
            plink = db.execute("SELECT prospect_id FROM prospect_channels WHERE contact_id=?", (contact_id,)).fetchone()
            prospect_info = prospects.detail(db, plink["prospect_id"]) if plink else None
        contact_dict = dict(c)
        contact_dict["phone"] = contact_dict.pop("resolved_phone", "") or contact_dict.get("phone", "")
        calls = self.voice.list_calls(contact_id=contact_id, limit=50)
        tasks = self.list_tasks(prospect_id=prospect_info["id"], include_done=False, limit=10) if prospect_info else []
        return {
            "contact": contact_dict,
            "messages": [dict(row) for row in reversed(values)],
            "calls": calls,
            "prospect": prospect_info,
            "tasks": tasks,
        }

    def set_lead_status(self, data):
        from unibox import LEAD_STATUS_SET, STATUS_TO_STAGE
        contact_id = number(data, "contact_id")
        status = field(data, "status", 40).strip().lower()
        if status not in LEAD_STATUS_SET:
            raise Invalid("Choose a valid lead status.")
        reason = field(data, "reason", 140, False) or "Updated manually"
        with self.db(True) as db:
            if not db.execute("UPDATE contacts SET lead_status=?, lead_status_source='manual', lead_status_reason=? WHERE id=?",
                              (status, reason, contact_id)).rowcount:
                raise Invalid("Contact was not found.")
            mapped = STATUS_TO_STAGE.get(status)
            if mapped:
                db.execute(
                    """UPDATE prospects SET stage=?
                       WHERE id IN (SELECT prospect_id FROM prospect_channels WHERE contact_id=?)""",
                    (mapped, contact_id),
                )
        self.bump_event("status")
        booked_slot = None
        if status == "meeting_booked":
            import appointments
            booked_slot = appointments.sync_contact_meeting_slot(self, contact_id, reason=reason)
        return {
            "contact_id": contact_id,
            "lead_status": status,
            "lead_status_source": "manual",
            "lead_status_reason": reason,
            "booked_slot": booked_slot,
        }

    def set_contact_phone(self, data):
        from unibox import normalize_phone
        contact_id = number(data, "contact_id")
        raw = field(data, "phone", 40, False)
        phone = normalize_phone(raw, Invalid) if raw else ""
        with self.db(True) as db:
            if not db.execute("UPDATE contacts SET phone=? WHERE id=?", (phone, contact_id)).rowcount:
                raise Invalid("Contact was not found.")
        return {"contact_id": contact_id, "phone": phone}

    def forward_email(self, data):
        to_addr = address_for("email", field(data, "to", 254))
        contact_id = number(data, "contact_id")
        note = field(data, "note", 4000, False)
        request_id = "forward:" + field(data, "request_id", 80)
        with self.db() as db:
            contact = db.execute("SELECT name, address FROM contacts WHERE id=?", (contact_id,)).fetchone()
            msg = db.execute(
                "SELECT subject, COALESCE(rendered, body) AS body FROM messages WHERE contact_id=? ORDER BY id DESC LIMIT 1",
                (contact_id,),
            ).fetchone()
        if not contact or not msg:
            raise Invalid("No message available to forward.")
        orig_subject = msg["subject"] or "Message"
        fwd_subject = orig_subject if orig_subject.lower().startswith("fwd:") else f"Fwd: {orig_subject}"
        sender_label = f"{contact['name']} <{contact['address']}>" if contact["name"] else contact["address"]
        fwd_body = (
            (note.strip() + "\n\n") if note.strip() else ""
        ) + f"---------- Forwarded message ----------\nFrom: {sender_label}\nSubject: {orig_subject}\n\n{msg['body']}"
        return self.compose_email({
            "to": to_addr,
            "subject": fwd_subject[:130],
            "body": fwd_body[:12000],
            "request_id": request_id,
        })

    def classify_inbox(self, data=None):
        from unibox import classify_contact_lead
        data = data or {}
        cid = number({"contact_id": 0, **data}, "contact_id", 0)
        force = data.get("force") is True
        if cid:
            res = classify_contact_lead(self, cid, force=True)
            if not res:
                raise Invalid("No inbound message found to classify for this conversation.")
            return res
        with self.db() as db:
            rows = db.execute(
                """SELECT DISTINCT c.id FROM contacts c
                   JOIN messages m ON m.contact_id=c.id AND m.kind='inbound'
                   WHERE (? = 1 OR c.lead_status_source != 'manual')
                   ORDER BY m.id DESC LIMIT 60""",
                (1 if force else 0,),
            ).fetchall()
        results = []
        for row in rows:
            try:
                out = classify_contact_lead(self, row["id"], force=force)
                if out and not out.get("skipped"):
                    results.append(out)
            except Exception:
                pass
        return {"classified": len(results), "results": results}

    def message_html(self, message_id):
        with self.db() as db:
            row = db.execute("SELECT body_html FROM messages WHERE id=?", (message_id,)).fetchone()
        if row is None or not row["body_html"]:
            raise Invalid("Formatted email content was not found.")
        from mailbox import sanitize_email_html
        return sanitize_email_html(row["body_html"])

    def manual(self, data):
        contact_id = number(data, "contact_id")
        request_id = "manual:" + field(data, "request_id", 80)
        with self.db(True) as db:
            if db.execute("SELECT 1 FROM messages WHERE source_id=?", (request_id,)).fetchone():
                return
            contact = db.execute("SELECT * FROM contacts WHERE id=?", (contact_id,)).fetchone()
            if not contact or contact["suppressed"] or (contact["channel"] != "email" and not contact["opted_in"]):
                raise Invalid("This contact is unavailable or has opted out.")
            channel = contact["channel"]
            body = field(data, "body", 1000 if channel == "sms" else 12000)
            subject = field(data, "subject", 130, False) if channel == "email" else ""
            if "\r" in subject or "\n" in subject:
                raise Invalid("Subject must be a single line.")
            if self.s.live and not (self.s.sms_ready if channel == "sms" else self.email_is_ready()):
                raise Invalid("Connect your email mailbox in Inbox first.")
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

    def lookup_email_recipient(self, raw_email):
        raw = (raw_email or "").strip().lower()
        if not raw or "@" not in raw:
            return {"found": False, "name": "", "first_name": "", "company": "", "inferred_first_name": ""}
        try:
            to_addr = address_for("email", raw)
        except Invalid:
            return {"found": False, "name": "", "first_name": "", "company": "", "inferred_first_name": ""}
        with self.db() as db:
            row = db.execute(
                """SELECT c.id AS contact_id, c.name, c.suppressed,
                          p.id AS prospect_id, COALESCE(p.name, '') AS prospect_name, COALESCE(p.company, '') AS company,
                          COALESCE(pp.title, '') AS title, COALESCE(pp.city, '') AS city,
                          COALESCE(pp.region, '') AS region, COALESCE(pp.niche, '') AS niche
                   FROM contacts c
                   LEFT JOIN prospect_channels pc ON pc.contact_id=c.id
                   LEFT JOIN prospects p ON p.id=pc.prospect_id
                   LEFT JOIN prospect_profiles pp ON pp.prospect_id=p.id
                   WHERE c.channel='email' AND c.address=?
                   LIMIT 1""",
                (to_addr,),
            ).fetchone()
        if not row:
            inferred = infer_first_name_from_email(to_addr)
            return {
                "found": False,
                "email": to_addr,
                "name": "",
                "first_name": inferred,
                "inferred_first_name": inferred,
                "company": "",
                "suppressed": False,
            }
        full_name = prospects.known_name(row["name"]) or prospects.known_name(row["prospect_name"])
        company = prospects.known_name(row["company"])
        first_name = (
            full_name.split()[0]
            if full_name and full_name.casefold() != company.casefold()
            else infer_first_name_from_email(to_addr)
        )
        return {
            "found": True,
            "email": to_addr,
            "contact_id": row["contact_id"],
            "prospect_id": row["prospect_id"],
            "name": full_name,
            "first_name": first_name,
            "inferred_first_name": "",
            "company": company,
            "title": row["title"] or "",
            "city": row["city"] or "",
            "state": region_name(row["region"]) if row["region"] else "",
            "niche": row["niche"] or "",
            "suppressed": bool(row["suppressed"]),
        }

    def compose_email(self, data):
        to_addr = address_for("email", field(data, "to", 254))
        name = field(data, "name", 120, False)
        company = field(data, "company", 120, False)
        subject = field(data, "subject", 130)
        body = field(data, "body", 12000)
        request_id = "compose:" + field(data, "request_id", 80)
        if "\r" in subject or "\n" in subject:
            raise Invalid("Subject must be a single line.")
        if self.s.live and not self.email_is_ready():
            raise Invalid("Connect your email mailbox in Inbox first.")
        with self.db(True) as db:
            existing_msg = db.execute("SELECT contact_id FROM messages WHERE source_id=?", (request_id,)).fetchone()
            if existing_msg:
                return {"contact_id": existing_msg["contact_id"], "queued": True}
            contact = db.execute("SELECT * FROM contacts WHERE channel='email' AND address=?", (to_addr,)).fetchone()
            if contact and contact["suppressed"]:
                raise Invalid("This email address has opted out.")
            if not contact:
                contact_id = db.execute(
                    "INSERT INTO contacts(channel,address,name,opted_in,consent_source,consent_at) VALUES ('email',?,?,0,'','')",
                    (to_addr, name),
                ).lastrowid
            else:
                contact_id = contact["id"]
                if name and (not (contact["name"] or "").strip() or (contact["name"] or "").strip() != name):
                    db.execute("UPDATE contacts SET name=? WHERE id=?", (name, contact_id))
            if company or name:
                link = db.execute("SELECT prospect_id FROM prospect_channels WHERE contact_id=?", (contact_id,)).fetchone()
                if link:
                    pid = link["prospect_id"]
                    if name and company:
                        db.execute("UPDATE prospects SET name=?, company=? WHERE id=?", (name, company, pid))
                    elif company:
                        db.execute("UPDATE prospects SET company=? WHERE id=?", (company, pid))
                    elif name:
                        db.execute("UPDATE prospects SET name=CASE WHEN TRIM(name)='' THEN ? ELSE name END WHERE id=?", (name, pid))
                elif company:
                    pid = db.execute(
                        "INSERT INTO prospects(name,company,created) VALUES (?,?,?)",
                        (name, company, now()),
                    ).lastrowid
                    db.execute("INSERT OR IGNORE INTO prospect_channels(contact_id,prospect_id) VALUES (?,?)", (contact_id, pid))
            queued = self.make_message(db, contact_id, None, "manual", body, subject)
            db.execute("UPDATE messages SET source_id=? WHERE id=?", (request_id, queued))
        return {"contact_id": contact_id, "queued": True}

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
            if not db.execute("UPDATE campaigns SET paused=? WHERE id=? AND cancelled=0", (paused, cid)).rowcount:
                raise Invalid("This campaign is unavailable or cancelled.")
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

    def booking_details(self, token):
        with self.db() as db:
            row = db.execute(
                """SELECT s.starts, c.name, c.address, c.channel
                   FROM links l
                   JOIN slots s ON s.contact_id=l.contact_id AND s.campaign_id=l.campaign_id AND s.booked IS NOT NULL
                   JOIN contacts c ON c.id=l.contact_id
                   WHERE l.token=? AND l.kind='booking'
                   ORDER BY s.starts DESC LIMIT 1""",
                (token,),
            ).fetchone()
        return dict(row) if row else None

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

    def delivery_event(self, channel, provider_id, address, event, detail="", *, local_id=0, suppress=False):
        stamp = now()
        with self.db(True) as db:
            if suppress and address:
                self.suppress(db, channel, address, detail or "Contact opted out")
                if channel == "email" and event == "bounced" and detail != "Spam complaint":
                    self.mark_bad_email(db, address, detail or "Hard bounce")
            if not provider_id:
                return
            row = db.execute(
                """SELECT m.id,m.contact_id,m.campaign_id,m.status,m.delivery
                   FROM messages m JOIN contacts c ON c.id=m.contact_id
                   WHERE c.channel=? AND (?='' OR c.address=?) AND m.kind!='inbound' AND m.provider_id=? LIMIT 1""",
                (channel, address, address, provider_id),
            ).fetchone()
            if not row and local_id and address:
                row = db.execute(
                    """SELECT m.id,m.contact_id,m.campaign_id,m.status,m.delivery
                       FROM messages m JOIN contacts c ON c.id=m.contact_id
                       WHERE c.channel=? AND c.address=? AND m.id=? AND m.kind!='inbound'
                         AND m.provider_id IS NULL AND m.send_attempted IS NOT NULL""", (channel, address, local_id),
                ).fetchone()
            if not row:
                if event == "open":
                    db.execute("INSERT OR IGNORE INTO open_events VALUES (?,?)", (provider_id, stamp))
                return
            db.execute("""UPDATE messages SET provider_id=COALESCE(provider_id,?),
                          status=CASE WHEN status='unknown' THEN 'accepted' ELSE status END WHERE id=?""",
                       (provider_id, row["id"]))
            if event in ("open", "click", "opted_out"):
                sql = {"open": "opened=COALESCE(opened,?)", "click": "clicked=COALESCE(clicked,?)",
                       "opted_out": "unsubscribe=?"}[event]
                db.execute(f"UPDATE messages SET {sql},updated=? WHERE id=?",
                           (1 if event == "opted_out" else stamp, stamp, row["id"]))
            elif event in ("delivered", "failed", "bounced") and (
                row["delivery"] in ("", "delivered") or event == "bounced"
            ):
                db.execute("UPDATE messages SET delivery=?,delivery_detail=?,updated=? WHERE id=?",
                           (event, detail, stamp, row["id"]))
                if event in ("failed", "bounced"):
                    db.execute("""UPDATE messages SET status='skipped',detail='Previous delivery failed',updated=?
                                  WHERE campaign_id=? AND contact_id=? AND kind='followup' AND status='queued'""",
                               (stamp, row["campaign_id"], row["contact_id"]))

    DEMO_BROWSER = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) "
                    "Version/17.0 Safari/605.1.15")

    def demo_open(self, message_id, click=False):
        """Demo mode: simulate a person opening the email, or (``click``) clicking its first tracked link."""
        from tracking import HONEYPOT_IDX, TOO_FAST_SECONDS
        with self.db() as db:
            row = db.execute(
                """SELECT m.provider_id,m.track_ref,m.send_attempted FROM messages m JOIN contacts c ON c.id=m.contact_id
                   WHERE m.id=? AND m.status='accepted' AND c.channel='email'""", (message_id,),
            ).fetchone()
            if not row:
                raise Invalid("Select an email accepted by the demo sender.")
            link = None
            if click:
                link = db.execute(
                    "SELECT idx FROM email_links WHERE ref=? AND idx<? ORDER BY idx LIMIT 1",
                    (row["track_ref"] or "", HONEYPOT_IDX)).fetchone() if row["track_ref"] else None
                if link is None:
                    raise Invalid("This email has no tracked link to click.")
        if row["track_ref"]:
            token = self.tracking.open_url(row["track_ref"]).rsplit("/t/o/", 1)[1]
            self.tracking.record("open", token, method="GET", user_agent=self.DEMO_BROWSER, ip="203.0.113.7")
        else:   # sent before tracking existed: only the first-open cache can record it
            self.record_open(row["provider_id"])
        if link is not None:
            ref = row["track_ref"]
            token = self.tracking.click_url(ref, link["idx"]).rsplit("/t/c/", 1)[1]
            # A real person needs a moment; clicks inside TOO_FAST_SECONDS of the send are classed as scanners.
            at = max(int(time.time()), (row["send_attempted"] or 0) + TOO_FAST_SECONDS)
            self.tracking.record("click", token, method="GET", user_agent=self.DEMO_BROWSER, ip="203.0.113.7", at=at)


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
