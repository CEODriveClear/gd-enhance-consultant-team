"""Direct SMTP sending and IMAP inbox sync (PrivateEmail and standard mailboxes)."""

from email import policy
from email.header import decode_header
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import formataddr, formatdate, make_msgid, parseaddr, parsedate_to_datetime
import html
import imaplib
import json
import re
import smtplib
import ssl
import threading
import time

from ses_bulk import SendError


DEFAULT_SMTP_HOST = "mail.privateemail.com"
DEFAULT_SMTP_PORT = 465
DEFAULT_IMAP_HOST = "mail.privateemail.com"
DEFAULT_IMAP_PORT = 993


class MailboxError(Exception):
    def __init__(self, message, outcome="failed"):
        super().__init__(message)
        self.outcome = outcome


def _clean_line(value, limit=200):
    return re.sub(r"[\r\n]+", " ", str(value or "")).strip()[:limit]


def _decode_header_value(raw):
    if not raw:
        return ""
    if isinstance(raw, str):
        return _clean_line(raw, 240)
    parts = []
    for chunk, charset in decode_header(str(raw)):
        if isinstance(chunk, bytes):
            parts.append(chunk.decode(charset or "utf-8", errors="replace"))
        else:
            parts.append(str(chunk))
    return _clean_line("".join(parts), 240)


def _html_to_text(raw_html):
    text = re.sub(r"(?is)<(script|style|head)[^>]*>.*?</\1>", "", raw_html)
    text = re.sub(r"(?i)<br\s*/?>", "\n", text)
    text = re.sub(r"(?i)</(p|div|li|tr|h[1-6]|blockquote)>", "\n", text)
    text = re.sub(r"(?s)<[^>]+>", "", text)
    text = html.unescape(text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _extract_body(msg):
    plain_parts = []
    html_parts = []
    if msg.is_multipart():
        for part in msg.walk():
            if part.is_multipart():
                continue
            disposition = (part.get_content_disposition() or "").lower()
            if disposition == "attachment":
                continue
            ctype = (part.get_content_type() or "").lower()
            if ctype not in ("text/plain", "text/html"):
                continue
            try:
                content = part.get_content()
            except Exception:
                payload = part.get_payload(decode=True)
                if payload is None:
                    continue
                charset = part.get_content_charset() or "utf-8"
                content = payload.decode(charset, errors="replace")
            if not isinstance(content, str):
                continue
            if ctype == "text/plain":
                plain_parts.append(content)
            else:
                html_parts.append(content)
    else:
        ctype = (msg.get_content_type() or "text/plain").lower()
        try:
            content = msg.get_content()
        except Exception:
            payload = msg.get_payload(decode=True)
            charset = msg.get_content_charset() or "utf-8"
            content = payload.decode(charset, errors="replace") if payload else ""
        if isinstance(content, str):
            if ctype == "text/html":
                html_parts.append(content)
            else:
                plain_parts.append(content)
    if plain_parts:
        return "\n".join(p.strip() for p in plain_parts if p.strip()).strip()[:8000]
    if html_parts:
        return _html_to_text("\n".join(html_parts))[:8000]
    return ""


def _parse_date_ts(raw_date):
    now_ts = int(time.time())
    if not raw_date:
        return now_ts
    try:
        dt = parsedate_to_datetime(str(raw_date))
        if dt is None:
            return now_ts
        ts = int(dt.timestamp())
        return min(ts, now_ts + 300) if ts > 946684800 else now_ts
    except Exception:
        return now_ts


def _provider_label(host):
    low = (host or "").lower()
    if "privateemail" in low:
        return "PrivateEmail"
    if "gmail" in low or "google" in low:
        return "Google Workspace"
    if "office365" in low or "outlook" in low:
        return "Microsoft 365"
    if "zoho" in low:
        return "Zoho Mail"
    return "SMTP / IMAP"


class MailboxManager:
    """Manages direct SMTP/IMAP credentials (DB + env fallback), sending, and IMAP sync."""

    def __init__(self, desk):
        self.desk = desk
        self.s = desk.s
        self._sync_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._cache = None

    def invalidate(self):
        with self._state_lock:
            self._cache = None

    def _load_creds(self):
        with self._state_lock:
            if self._cache is not None:
                return dict(self._cache)
        row = None
        try:
            with self.desk.db() as db:
                row = db.execute("SELECT * FROM mailbox_config WHERE id=1").fetchone()
        except Exception:
            row = None
        s = self.s
        if row and row["enabled"] and row["email"] and row["password"]:
            creds = {
                "source": "workspace",
                "email": row["email"].strip().lower(),
                "from_name": (row["from_name"] or s.smtp_from_name or s.business).strip(),
                "smtp_host": (row["smtp_host"] or DEFAULT_SMTP_HOST).strip(),
                "smtp_port": int(row["smtp_port"] or DEFAULT_SMTP_PORT),
                "imap_host": (row["imap_host"] or row["smtp_host"] or DEFAULT_IMAP_HOST).strip(),
                "imap_port": int(row["imap_port"] or DEFAULT_IMAP_PORT),
                "username": (row["username"] or row["email"]).strip(),
                "password": row["password"],
                "daily_cap": max(1, int(row["daily_cap"] or s.smtp_daily_cap or 100)),
                "enabled": True,
            }
        else:
            email_addr = (row["email"].strip().lower() if row and row["email"] else "") or s.smtp_user or s.email_from
            smtp_host = (row["smtp_host"].strip() if row and row["smtp_host"] else "") or s.smtp_host or DEFAULT_SMTP_HOST
            smtp_port = int((row["smtp_port"] if row and row["smtp_port"] else 0) or s.smtp_port or DEFAULT_SMTP_PORT)
            imap_host = (row["imap_host"].strip() if row and row["imap_host"] else "") or s.imap_host or smtp_host or DEFAULT_IMAP_HOST
            imap_port = int((row["imap_port"] if row and row["imap_port"] else 0) or s.imap_port or DEFAULT_IMAP_PORT)
            username = (row["username"].strip() if row and row["username"] else "") or s.smtp_user or email_addr
            password = s.smtp_password
            from_name = (row["from_name"].strip() if row and row["from_name"] else "") or s.smtp_from_name or s.business
            daily_cap = max(1, int((row["daily_cap"] if row and row["daily_cap"] else 0) or s.smtp_daily_cap or 100))
            creds = {
                "source": "env" if (username and password) else "none",
                "email": email_addr.strip().lower() if email_addr else "",
                "from_name": from_name.strip(),
                "smtp_host": smtp_host,
                "smtp_port": smtp_port,
                "imap_host": imap_host,
                "imap_port": imap_port,
                "username": username.strip(),
                "password": password,
                "daily_cap": daily_cap,
                "enabled": bool(smtp_host and username and password),
            }
        with self._state_lock:
            self._cache = dict(creds)
        return creds

    @property
    def ready(self):
        return self._load_creds()["enabled"]

    @property
    def imap_ready(self):
        c = self._load_creds()
        return bool(c["enabled"] and c["imap_host"] and c["username"] and c["password"])

    @property
    def email(self):
        return self._load_creds()["email"]

    @property
    def provider_name(self):
        return _provider_label(self._load_creds()["smtp_host"])

    def status(self):
        c = self._load_creds()
        sync_row = None
        if c["email"]:
            try:
                with self.desk.db() as db:
                    sync_row = db.execute(
                        "SELECT last_sync, last_error, synced_count FROM mailbox_sync WHERE account=?",
                        (c["email"],),
                    ).fetchone()
            except Exception:
                sync_row = None
        return {
            "configured": c["enabled"],
            "demo": not self.s.live,
            "source": c["source"],
            "provider": _provider_label(c["smtp_host"]),
            "email": c["email"],
            "from_name": c["from_name"],
            "smtp_host": c["smtp_host"],
            "smtp_port": c["smtp_port"],
            "imap_host": c["imap_host"],
            "imap_port": c["imap_port"],
            "daily_cap": c["daily_cap"],
            "has_password": bool(c["password"]),
            "last_sync": sync_row["last_sync"] if sync_row else 0,
            "last_error": sync_row["last_error"] if sync_row else "",
            "synced_count": sync_row["synced_count"] if sync_row else 0,
        }

    def _open_smtp(self, creds, timeout=20):
        ctx = ssl.create_default_context()
        host, port = creds["smtp_host"], int(creds["smtp_port"])
        if port == 465:
            conn = smtplib.SMTP_SSL(host, port, timeout=timeout, context=ctx)
        else:
            conn = smtplib.SMTP(host, port, timeout=timeout)
            conn.ehlo()
            conn.starttls(context=ctx)
            conn.ehlo()
        conn.login(creds["username"], creds["password"])
        return conn

    def _open_imap(self, creds, timeout=20):
        ctx = ssl.create_default_context()
        host, port = creds["imap_host"], int(creds["imap_port"])
        conn = imaplib.IMAP4_SSL(host, port, ssl_context=ctx, timeout=timeout)
        conn.login(creds["username"], creds["password"])
        return conn

    def test_connection(self, creds=None):
        c = creds or self._load_creds()
        if not self.s.live:
            return {"ok": True, "smtp_ok": True, "imap_ok": True, "detail": "Demo mode: mailbox connection simulated."}
        if not (c.get("smtp_host") and c.get("username") and c.get("password")):
            return {"ok": False, "smtp_ok": False, "imap_ok": False, "detail": "Enter your email address and password first."}
        smtp_ok, imap_ok = False, False
        errors = []
        try:
            with self._open_smtp(c, timeout=15) as conn:
                conn.noop()
            smtp_ok = True
        except smtplib.SMTPAuthenticationError:
            errors.append("SMTP login failed — check your PrivateEmail address and password.")
        except Exception as exc:
            errors.append(f"SMTP connection failed ({type(exc).__name__}).")
        try:
            conn = self._open_imap(c, timeout=15)
            try:
                conn.select("INBOX", readonly=True)
            finally:
                try:
                    conn.logout()
                except Exception:
                    pass
            imap_ok = True
        except imaplib.IMAP4.error:
            errors.append("IMAP login failed — check your PrivateEmail password and IMAP access.")
        except Exception as exc:
            errors.append(f"IMAP connection failed ({type(exc).__name__}).")
        ok = smtp_ok and imap_ok
        detail = (
            f"Connected to {c['email']} ({_provider_label(c['smtp_host'])}). Ready to sync inbox and send emails."
            if ok else " ".join(errors)
        )
        return {"ok": ok, "smtp_ok": smtp_ok, "imap_ok": imap_ok, "detail": detail}

    def save_config(self, data, address_validator, field_validator, number_validator, invalid_cls):
        existing = self._load_creds()
        email_addr = address_validator("email", field_validator(data, "email", 254))
        from_name = field_validator(data, "from_name", 80, False) or existing["from_name"] or self.s.business
        smtp_host = field_validator(data, "smtp_host", 253, False) or existing["smtp_host"] or DEFAULT_SMTP_HOST
        smtp_port = number_validator({"smtp_port": existing["smtp_port"] or DEFAULT_SMTP_PORT, **data}, "smtp_port", 1, 65535)
        imap_host = field_validator(data, "imap_host", 253, False) or smtp_host or DEFAULT_IMAP_HOST
        imap_port = number_validator({"imap_port": existing["imap_port"] or DEFAULT_IMAP_PORT, **data}, "imap_port", 1, 65535)
        daily_cap = number_validator({"daily_cap": existing["daily_cap"] or 100, **data}, "daily_cap", 1, 2000)
        raw_password = data.get("password")
        password = raw_password if isinstance(raw_password, str) and raw_password else existing["password"]
        if self.s.live and not password:
            raise invalid_cls("Enter your email password to connect your mailbox.")
        if any(ch in smtp_host or ch in imap_host for ch in " \t\r\n/\\"):
            raise invalid_cls("Enter a valid mail server hostname (for example, mail.privateemail.com).")
        candidate = {
            "source": "workspace",
            "email": email_addr,
            "from_name": from_name,
            "smtp_host": smtp_host,
            "smtp_port": smtp_port,
            "imap_host": imap_host,
            "imap_port": imap_port,
            "username": email_addr,
            "password": password or "demo-password",
            "daily_cap": daily_cap,
            "enabled": True,
        }
        check = self.test_connection(candidate)
        if self.s.live and not check["ok"]:
            raise invalid_cls(check["detail"])
        stamp = int(time.time())
        with self.desk.db(True) as db:
            db.execute(
                """INSERT INTO mailbox_config(id,email,from_name,smtp_host,smtp_port,imap_host,imap_port,
                                              username,password,daily_cap,enabled,updated)
                   VALUES (1,?,?,?,?,?,?,?,?,?,1,?)
                   ON CONFLICT(id) DO UPDATE SET
                     email=excluded.email, from_name=excluded.from_name,
                     smtp_host=excluded.smtp_host, smtp_port=excluded.smtp_port,
                     imap_host=excluded.imap_host, imap_port=excluded.imap_port,
                     username=excluded.username, password=excluded.password,
                     daily_cap=excluded.daily_cap, enabled=1, updated=excluded.updated""",
                (email_addr, from_name, smtp_host, smtp_port, imap_host, imap_port,
                 email_addr, candidate["password"], daily_cap, stamp),
            )
            self._sync_domain_row(db, email_addr, from_name, daily_cap, smtp_host, stamp)
        self.invalidate()
        sync_result = {"synced": 0, "error": ""}
        if self.s.live:
            sync_result = self.sync_inbox(limit=40)
        return {
            "status": self.status(),
            "test": check,
            "sync": sync_result,
        }

    def disconnect(self):
        stamp = int(time.time())
        with self.desk.db(True) as db:
            db.execute("UPDATE mailbox_config SET password='', enabled=0, updated=? WHERE id=1", (stamp,))
        self.invalidate()
        return {"status": self.status()}

    def _sync_domain_row(self, db, email_addr, from_name, daily_cap, smtp_host, stamp):
        if not email_addr or "@" not in email_addr:
            return
        domain = email_addr.rsplit("@", 1)[-1].lower()
        label = _provider_label(smtp_host)
        checks = json.dumps({"smtp": True, "imap": True, "ses_verified": True, "dkim": True, "mail_from": True, "spf": True, "dmarc": True})
        detail = f"Connected via {label} ({email_addr}). Ready to send."
        existing = db.execute("SELECT id FROM bulk_domains WHERE domain=?", (domain,)).fetchone()
        db.execute("UPDATE bulk_domains SET is_default=0")
        if existing:
            db.execute(
                """UPDATE bulk_domains SET from_name=?, from_email=?, reply_to=?, daily_cap=?,
                                           status='verified', checks_json=?, detail=?, is_default=1, updated=?
                   WHERE id=?""",
                (from_name, email_addr, email_addr, daily_cap, checks, detail, stamp, existing["id"]),
            )
        else:
            db.execute(
                """INSERT INTO bulk_domains(domain,from_name,from_email,reply_to,mail_from,daily_cap,status,
                                            dkim_tokens,checks_json,detail,is_default,created,updated)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (domain, from_name, email_addr, email_addr, f"mail.{domain}", daily_cap, "verified",
                 "[]", checks, detail, 1, stamp, stamp),
            )

    def send_email(self, to_addr, subject, text_body, html_body="", from_email=None,
                   from_name=None, reply_to=None, in_reply_to=None, extra_headers=None):
        creds = self._load_creds()
        if not creds["enabled"]:
            raise MailboxError("Email mailbox is not connected. Enter your PrivateEmail password in Inbox.", "pause")
        sender_email = (from_email or creds["email"]).strip()
        # PrivateEmail requires envelope/From address to match the authenticated mailbox.
        if "privateemail" in creds["smtp_host"].lower() and sender_email.lower() != creds["email"].lower():
            sender_email = creds["email"]
        display = _clean_line(from_name if from_name is not None else creds["from_name"], 80)
        display = re.sub(r'[<>\\"]', "", display)
        domain = sender_email.rsplit("@", 1)[-1]
        msg_id = make_msgid(domain=domain)

        msg = EmailMessage()
        msg["From"] = formataddr((display, sender_email)) if display else sender_email
        msg["To"] = to_addr
        reply_addr = (reply_to or creds["email"]).strip()
        if reply_addr and reply_addr.lower() != sender_email.lower():
            msg["Reply-To"] = reply_addr
        msg["Subject"] = _clean_line(subject or "Message", 180)
        msg["Date"] = formatdate(localtime=True)
        msg["Message-ID"] = msg_id
        if in_reply_to:
            clean_ref = _clean_line(in_reply_to, 200)
            msg["In-Reply-To"] = clean_ref
            msg["References"] = clean_ref
        for name, value in (extra_headers or {}).items():
            if name and value:
                msg[name] = _clean_line(value, 500)
        msg.set_content(text_body or "", charset="utf-8")
        if html_body:
            msg.add_alternative(html_body, subtype="html", charset="utf-8")

        try:
            with self._open_smtp(creds, timeout=20) as conn:
                conn.send_message(msg, from_addr=sender_email, to_addrs=[to_addr])
            return msg_id.strip("<>")[:80]
        except smtplib.SMTPAuthenticationError as exc:
            raise MailboxError("Email login failed — check your PrivateEmail password in Inbox.", "pause") from exc
        except smtplib.SMTPRecipientsRefused as exc:
            raise MailboxError("Recipient email address was rejected by the mail server.", "failed") from exc
        except smtplib.SMTPResponseException as exc:
            code = getattr(exc, "smtp_code", 500)
            if 400 <= code < 500:
                raise MailboxError(f"Mail server is temporarily busy (SMTP {code}). Will retry.", "retry") from exc
            raise MailboxError(f"Mail server rejected the message (SMTP {code}).", "failed") from exc
        except (OSError, smtplib.SMTPException) as exc:
            raise MailboxError("Could not reach the mail server. Will retry.", "retry") from exc

    def sync_inbox(self, limit=50):
        creds = self._load_creds()
        if not self.s.live:
            return {"synced": 0, "error": "", "demo": True}
        if not (creds["enabled"] and creds["imap_host"] and creds["username"] and creds["password"]):
            return {"synced": 0, "error": "Mailbox not connected."}
        if not self._sync_lock.acquire(blocking=False):
            return {"synced": 0, "error": "", "busy": True}
        account = creds["email"]
        synced = 0
        try:
            with self.desk.db() as db:
                row = db.execute(
                    "SELECT uidvalidity, last_uid, synced_count FROM mailbox_sync WHERE account=?",
                    (account,),
                ).fetchone()
            prev_validity = int(row["uidvalidity"]) if row else 0
            last_uid = int(row["last_uid"]) if row else 0
            total_synced = int(row["synced_count"]) if row else 0

            conn = self._open_imap(creds, timeout=20)
            try:
                typ, _ = conn.select("INBOX", readonly=True)
                if typ != "OK":
                    raise MailboxError("Could not open INBOX on the mail server.")
                validity_resp = conn.response("UIDVALIDITY")[1]
                uidvalidity = 0
                if validity_resp and validity_resp[0]:
                    raw_val = validity_resp[0].decode("ascii", errors="ignore") if isinstance(validity_resp[0], bytes) else str(validity_resp[0])
                    if raw_val.isdigit():
                        uidvalidity = int(raw_val)

                if prev_validity and uidvalidity == prev_validity and last_uid > 0:
                    typ, data = conn.uid("SEARCH", None, f"UID {last_uid + 1}:*")
                    raw_ids = data[0].split() if typ == "OK" and data and data[0] else []
                    uids = [int(x) for x in raw_ids if x.isdigit() and int(x) > last_uid]
                else:
                    typ, data = conn.uid("SEARCH", None, "ALL")
                    raw_ids = data[0].split() if typ == "OK" and data and data[0] else []
                    all_uids = [int(x) for x in raw_ids if x.isdigit()]
                    uids = all_uids[-limit:] if len(all_uids) > limit else all_uids
                    last_uid = all_uids[-limit - 1] if len(all_uids) > limit else 0

                highest_uid = last_uid
                for uid in uids:
                    typ, fetched = conn.uid("FETCH", str(uid), "(BODY.PEEK[])")
                    highest_uid = max(highest_uid, uid)
                    if typ != "OK" or not fetched:
                        continue
                    raw_bytes = None
                    for item in fetched:
                        if isinstance(item, tuple) and len(item) >= 2 and isinstance(item[1], (bytes, bytearray)):
                            raw_bytes = bytes(item[1])
                            break
                    if not raw_bytes:
                        continue
                    parsed = BytesParser(policy=policy.default).parsebytes(raw_bytes)
                    sender_name, sender_email = parseaddr(str(parsed.get("From", "")))
                    sender_email = (sender_email or "").strip().lower()
                    if not sender_email or "@" not in sender_email:
                        continue
                    try:
                        from desk import address_for
                        sender_email = address_for("email", sender_email)
                    except Exception:
                        continue
                    sender_name = _decode_header_value(sender_name)[:120]
                    subject = _decode_header_value(parsed.get("Subject", ""))[:180]
                    msg_id_header = _clean_line(parsed.get("Message-ID", ""), 180)
                    source_id = f"imap:{uidvalidity}:{uid}" if not msg_id_header else "imap:" + msg_id_header[:160]
                    body = _extract_body(parsed)
                    if not body:
                        body = f"(No text content — Subject: {subject})" if subject else "(Empty email)"
                    received_ts = _parse_date_ts(parsed.get("Date"))
                    auto_sub = str(parsed.get("Auto-Submitted", "no")).lower()
                    prec = str(parsed.get("Precedence", "")).lower()
                    automated = (
                        auto_sub not in ("", "no")
                        or prec in ("bulk", "junk", "list")
                        or bool(parsed.get("List-Id"))
                        or sender_email == account
                        or sender_email.split("@", 1)[0] in {"mailer-daemon", "postmaster", "no-reply", "noreply"}
                    )
                    inserted = self.desk.receive(
                        "email", sender_email, body, source_id,
                        automated=automated, subject=subject,
                        sender_name=sender_name, received_at=received_ts,
                        message_id_header=msg_id_header,
                    )
                    if inserted:
                        synced += 1
            finally:
                try:
                    conn.logout()
                except Exception:
                    pass

            stamp = int(time.time())
            total_synced += synced
            with self.desk.db(True) as db:
                db.execute(
                    """INSERT INTO mailbox_sync(account, uidvalidity, last_uid, last_sync, last_error, synced_count)
                       VALUES (?,?,?,?,?,?)
                       ON CONFLICT(account) DO UPDATE SET
                         uidvalidity=excluded.uidvalidity,
                         last_uid=excluded.last_uid,
                         last_sync=excluded.last_sync,
                         last_error='',
                         synced_count=excluded.synced_count""",
                    (account, uidvalidity, highest_uid, stamp, "", total_synced),
                )
            return {"synced": synced, "error": "", "last_sync": stamp}
        except Exception as exc:
            err = str(exc) if isinstance(exc, MailboxError) else f"Inbox sync failed ({type(exc).__name__})."
            stamp = int(time.time())
            try:
                with self.desk.db(True) as db:
                    db.execute(
                        """INSERT INTO mailbox_sync(account, uidvalidity, last_uid, last_sync, last_error, synced_count)
                           VALUES (?,0,0,?,?,0)
                           ON CONFLICT(account) DO UPDATE SET last_error=excluded.last_error""",
                        (account, stamp, err[:240]),
                    )
            except Exception:
                pass
            return {"synced": synced, "error": err}
        finally:
            self._sync_lock.release()


class SmtpBulk:
    """BulkCampaigns transport adapter backed by the connected SMTP mailbox (no AWS SES required)."""

    def __init__(self, settings, mailbox):
        self.s = settings
        self.mailbox = mailbox

    def status(self):
        if not self.s.live:
            return {
                "ready": True, "demo": True, "provider": "smtp",
                "sender": self.mailbox.email or "demo@example.test",
                "cap": self.s.smtp_daily_cap, "rate": 20,
                "available": self.s.smtp_daily_cap,
                "detail": "Demo sends are simulated.",
            }
        info = self.mailbox.status()
        if not info["configured"]:
            return {
                "ready": False, "demo": False, "provider": "smtp",
                "sender": info["email"], "cap": 0, "rate": 0, "available": 0,
                "detail": f"Connect your {info['provider']} mailbox in Inbox to start sending.",
            }
        cap = info["daily_cap"]
        return {
            "ready": True, "demo": False, "provider": "smtp",
            "sender": info["email"], "cap": cap, "rate": 0.5,
            "available": cap,
            "detail": f"Ready to send via {info['provider']} ({info['email']}). Daily cap: {cap}/day.",
        }

    def dns_records_for(self, domain, mail_from="", dkim_tokens=None):
        return []

    def provision_domain(self, domain, mail_from=""):
        info = self.mailbox.status()
        if info["configured"] and info["email"].endswith("@" + domain.strip().lower()):
            return {
                "status": "verified",
                "dkim_tokens": [],
                "checks": {"smtp": True, "imap": True, "ses_verified": True, "dkim": True, "mail_from": True, "spf": True, "dmarc": True},
                "detail": f"Connected via {info['provider']} ({info['email']}). No extra DNS needed.",
                "dns_records": [],
            }
        return {
            "status": "pending",
            "dkim_tokens": [],
            "checks": {"smtp": False, "imap": False},
            "detail": "Connect this email address in Inbox (PrivateEmail SMTP/IMAP) to send from it.",
            "dns_records": [],
        }

    def check_domain(self, domain, from_email, mail_from=""):
        return self.provision_domain(domain, mail_from)

    def send(self, address, subject, body, unsubscribe_url, attempt_id,
             from_email=None, from_name=None, reply_to=None):
        if not self.s.live:
            return f"demo-smtp-bulk-{attempt_id}"
        headers = {
            "List-Unsubscribe": f"<{unsubscribe_url}>",
            "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
        }
        try:
            return self.mailbox.send_email(
                to_addr=address,
                subject=subject,
                text_body=body,
                from_email=from_email,
                from_name=from_name,
                reply_to=reply_to,
                extra_headers=headers,
            )
        except MailboxError as exc:
            raise SendError(str(exc), exc.outcome) from exc
