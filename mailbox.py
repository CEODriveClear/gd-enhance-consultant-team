"""Direct SMTP sending, IMAP inbox sync, rich HTML formatting, and editable email signature/banner."""

from datetime import date
import base64
from email import policy
from email.header import decode_header
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import formataddr, formatdate, make_msgid, parseaddr, parsedate_to_datetime
import html
import imaplib
import json
from pathlib import Path
import re
import smtplib
import ssl
import threading
import time

from security import decrypt_secret, encrypt_secret
from ses_bulk import SendError


ROOT = Path(__file__).resolve().parent
DEFAULT_BANNER_PATH = ROOT / "static" / "gd-enhance-banner.jpg"
DEFAULT_SMTP_HOST = "mail.privateemail.com"
DEFAULT_SMTP_PORT = 465
DEFAULT_IMAP_HOST = "mail.privateemail.com"
DEFAULT_IMAP_PORT = 993
BANNER_CID = "gd-signature-banner"

DEFAULT_SIGNATURE = {
    "name": "Mark Saffa",
    "title": "Co-Founder, GD Enhance",
    "phone": "918.779.8971",
    "extra_line": "",
    "mailing_address": "[GD Enhance mailing address]",
    "banner_alt": "GD Enhance — 5 billion YouTube views, 20 million Instagram and Facebook views, and 60,000+ leads generated",
    "include_banner": True,
    "include_in_inbox": True,
    "include_in_campaigns": True,
}

ALLOWED_IMAGE_MIMES = {
    "image/jpeg": ("image", "jpeg", "gd-enhance-banner.jpg"),
    "image/jpg": ("image", "jpeg", "gd-enhance-banner.jpg"),
    "image/png": ("image", "png", "gd-enhance-banner.png"),
    "image/webp": ("image", "webp", "gd-enhance-banner.webp"),
    "image/gif": ("image", "gif", "gd-enhance-banner.gif"),
}


# How long a mailbox stays out of rotation after the server refuses it. A wrong password does not fix
# itself (and retrying it can lock the account), so it waits until the mailbox is saved again.
BENCH_UNTIL_FIXED = 100 * 365 * 86400
BENCH_REFUSED = 3600


class MailboxError(Exception):
    def __init__(self, message, outcome="failed", bench_seconds=0):
        super().__init__(message)
        self.outcome = outcome
        self.bench_seconds = bench_seconds


def _smtp_reply(exc):
    """The server's own words for a refused send, e.g. 'SMTP 554: 5.7.1 Message rejected as spam'."""
    code, text = getattr(exc, "smtp_code", None), getattr(exc, "smtp_error", b"")
    if isinstance(exc, smtplib.SMTPRecipientsRefused) and exc.recipients:
        code, text = next(iter(exc.recipients.values()))
    if isinstance(text, bytes):
        text = text.decode("utf-8", "replace")
    text = _clean_line(text, 160)
    return f"SMTP {code}: {text}" if text else f"SMTP {code}"


def _smtp_error(exc, sender_email):
    """Map an SMTP failure to a MailboxError whose outcome says what the campaign should do next.

    Only a refused recipient (RCPT TO) is that recipient's problem. Any other permanent refusal --
    sender rejected, message rejected as spam, account over its sending limit or suspended -- fails
    every message from this mailbox the same way, so the campaign pauses instead of marking each
    prospect failed one after another.
    """
    if isinstance(exc, MailboxError):
        return exc
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        return MailboxError(f"Email login failed for {sender_email} — check its password in Inbox.", "pause",
                            BENCH_UNTIL_FIXED)
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        return MailboxError(f"Recipient email address was rejected by the mail server ({_smtp_reply(exc)}).", "failed")
    if isinstance(exc, smtplib.SMTPResponseException):
        code = exc.smtp_code or 500
        if 400 <= code < 500:
            return MailboxError(f"Mail server is temporarily busy ({_smtp_reply(exc)}). Will retry.", "retry")
        return MailboxError(f"Mail server refused to send from {sender_email} ({_smtp_reply(exc)}). "
                            "Campaign paused: fix the mailbox, then resume.", "pause", BENCH_REFUSED)
    if isinstance(exc, (OSError, smtplib.SMTPException)):
        return MailboxError("Could not reach the mail server. Will retry.", "retry")
    return MailboxError(f"Email could not be built or sent ({type(exc).__name__}). Campaign paused.", "pause")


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


def sanitize_email_html(raw_html, cid_map=None):
    """Strip unsafe executable HTML while preserving email layout, styles, links, and inline images."""
    if not raw_html or not isinstance(raw_html, str):
        return ""
    cleaned = raw_html
    # Remove dangerous elements completely.
    cleaned = re.sub(r"(?is)<(script|iframe|object|embed|applet|form|base|link)[^>]*>.*?</\1>", "", cleaned)
    cleaned = re.sub(r"(?is)<(script|iframe|object|embed|applet|form|base|link|meta)[^>]*/?>", "", cleaned)
    # Remove inline event handlers (onclick=, onload=, onerror=, etc.).
    cleaned = re.sub(r'(?is)\s+on[a-z0-9_-]+\s*=\s*(?:"[^"]*"|\'[^\']*\'|[^\s>]+)', "", cleaned)
    # Neutralize javascript: / vbscript: URIs in href/src/action.
    cleaned = re.sub(r'(?is)(href|src)\s*=\s*(["\'])\s*(?:javascript|vbscript):[^"\']*\2', r'\1=\2#\2', cleaned)
    # Rewrite inline cid: image references to safe embedded data URIs.
    if cid_map:
        def replace_cid(match):
            quote = match.group(1)
            raw_cid = match.group(2).strip().strip("<>").lower()
            data_uri = cid_map.get(raw_cid)
            if data_uri:
                return f"src={quote}{data_uri}{quote}"
            return match.group(0)
        cleaned = re.sub(r'(?i)src\s*=\s*(["\'])cid:([^"\']+)\1', replace_cid, cleaned)
    # Replace unresolved CID or Gmail-private GD Enhance banner image tags with our live banner endpoint.
    def fix_gd_banner_img(match):
        tag = match.group(0)
        if re.search(r'(?i)gd\s+enhance', tag) and re.search(r'(?i)src\s*=\s*["\'](?:cid:|https?://mail\.google\.com/)', tag):
            return re.sub(r'(?i)src\s*=\s*(["\'])[^"\']+\1', r'src=\1/api/signature/banner\1', tag)
        return tag
    cleaned = re.sub(r'(?is)<img\b[^>]*>', fix_gd_banner_img, cleaned)
    return cleaned.strip()[:1_500_000]


def _extract_message_parts(msg):
    """Return (plain_text, sanitized_html) preserving inline CID images."""
    plain_parts = []
    html_parts = []
    cid_map = {}

    if msg.is_multipart():
        for part in msg.walk():
            if part.is_multipart():
                continue
            ctype = (part.get_content_type() or "").lower()
            cid = (part.get("Content-ID") or "").strip().strip("<>").lower()
            disposition = (part.get_content_disposition() or "").lower()

            if ctype.startswith("image/") and (cid or disposition == "inline"):
                payload = part.get_payload(decode=True)
                if payload and len(payload) <= 2_000_000 and len(cid_map) < 8:
                    encoded = base64.b64encode(payload).decode("ascii")
                    uri = f"data:{ctype};base64,{encoded}"
                    if cid:
                        cid_map[cid] = uri
                    filename = (part.get_filename() or "").strip().lower()
                    if filename and filename not in cid_map:
                        cid_map[filename] = uri
                continue

            if disposition == "attachment":
                continue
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

    raw_html = "\n".join(p.strip() for p in html_parts if p.strip()).strip()
    safe_html = sanitize_email_html(raw_html, cid_map) if raw_html else ""

    if plain_parts:
        plain_text = "\n".join(p.strip() for p in plain_parts if p.strip()).strip()[:8000]
    elif raw_html:
        plain_text = _html_to_text(raw_html)[:8000]
    else:
        plain_text = ""

    return plain_text, safe_html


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


def check_domain_dns(domain, live=True):
    """Run real SPF, DMARC, MX, and common DKIM selector DNS checks via dnspython."""
    dom = (domain or "").strip().lower().rstrip(".")
    if not dom or "." not in dom:
        return {"spf": False, "dmarc": False, "mx": False, "dkim": False, "score": 0, "summary": "Invalid domain"}
    if not live:
        return {
            "spf": True, "dmarc": True, "mx": True, "dkim": True, "score": 100,
            "spf_record": "v=spf1 include:spf.privateemail.com ~all (demo)",
            "dmarc_record": "v=DMARC1; p=quarantine; (demo)",
            "summary": "Demo mode: SPF, DKIM, MX, and DMARC healthy.",
        }
    spf_rec, dmarc_rec = "", ""
    has_mx, has_dkim = False, False
    try:
        import dns.resolver

        def resolve_txt(name):
            try:
                ans = dns.resolver.resolve(name, "TXT", lifetime=3)
                return [b"".join(r.strings).decode("ascii", errors="replace") for r in ans]
            except Exception:
                return []

        for txt in resolve_txt(dom):
            if txt.lower().startswith("v=spf1"):
                spf_rec = txt
                break
        for txt in resolve_txt(f"_dmarc.{dom}"):
            if txt.lower().startswith("v=dmarc1"):
                dmarc_rec = txt
                break
        try:
            mx_ans = dns.resolver.resolve(dom, "MX", lifetime=3)
            has_mx = len(list(mx_ans)) > 0
        except Exception:
            has_mx = False
        for selector in ("default", "google", "selector1", "selector2", "dkim", "k1", "privateemail"):
            if resolve_txt(f"{selector}._domainkey.{dom}"):
                has_dkim = True
                break
    except Exception:
        pass
    has_spf = bool(spf_rec)
    has_dmarc = bool(dmarc_rec)
    score = (30 if has_spf else 0) + (30 if has_dmarc else 0) + (20 if has_mx else 0) + (20 if has_dkim else 0)
    missing = [lbl for ok, lbl in ((has_spf, "SPF"), (has_dmarc, "DMARC"), (has_dkim, "DKIM"), (has_mx, "MX")) if not ok]
    summary = "All deliverability DNS records found." if not missing else f"Missing or unverified: {', '.join(missing)}"
    return {
        "spf": has_spf, "dmarc": has_dmarc, "mx": has_mx, "dkim": has_dkim,
        "spf_record": spf_rec[:220], "dmarc_record": dmarc_rec[:220],
        "score": score, "summary": summary,
    }


def effective_daily_cap(row, today_iso=None):
    """Compute today's effective send cap for a mailbox, applying warmup ramp if enabled."""
    base_cap = max(1, int(row.get("daily_cap") or 100))
    if not row.get("warmup_enabled"):
        return base_cap
    inc = max(1, int(row.get("warmup_increment") or 5))
    start_s = (row.get("warmup_start_date") or "").strip()
    today_d = date.fromisoformat(today_iso) if today_iso else date.today()
    try:
        start_d = date.fromisoformat(start_s) if start_s else today_d
    except ValueError:
        start_d = today_d
    elapsed = max(0, (today_d - start_d).days)
    ramped = 10 + elapsed * inc
    return min(base_cap, ramped)


def _linkify_escaped(text_html):
    return re.sub(
        r"https?://[^\s<>&\"']+",
        lambda m: f'<a href="{m.group(0)}" style="color:#1746a2;text-decoration:underline;">{m.group(0)}</a>',
        text_html,
    )


def format_email_document(body_text, signature, *, include_signature=True, promotional=False,
                          include_unsubscribe=False, unsubscribe_url="", banner_src=f"cid:{BANNER_CID}"):
    """Build matched plain-text + crisp HTML email matching the GD Enhance template."""
    clean_body = (body_text or "").replace("\r\n", "\n").replace("\r", "\n").strip()

    # Body paragraphs (Arial 11pt / 14.5px, #182439)
    raw_paragraphs = re.split(r"\n{2,}", clean_body) if clean_body else []
    body_html_parts = []
    for para in raw_paragraphs:
        escaped = _linkify_escaped(html.escape(para)).replace("\n", "<br>")
        body_html_parts.append(
            f'<p style="margin:0 0 12px 0;color:#182439;font-family:Arial,Helvetica,sans-serif;'
            f'font-size:14.5px;line-height:1.5;">{escaped}</p>'
        )

    plain_sections = [clean_body] if clean_body else []
    sig_html = ""
    if include_signature and signature:
        sig_name = (signature.get("name") or "").strip()
        sig_title = (signature.get("title") or "").strip()
        sig_phone = (signature.get("phone") or "").strip()
        sig_extra = (signature.get("extra_line") or "").strip()
        banner_alt = (signature.get("banner_alt") or DEFAULT_SIGNATURE["banner_alt"]).strip()
        show_banner = bool(signature.get("include_banner", True)) and bool(banner_src)

        sig_text_lines = [line for line in (sig_name, sig_title, sig_phone, sig_extra) if line]
        if sig_text_lines:
            plain_sections.append("\n".join(sig_text_lines))
        if show_banner and banner_alt:
            plain_sections.append(f"[{banner_alt}]")

        html_lines = []
        if sig_name:
            html_lines.append(f'<strong style="font-weight:700;color:#182439;">{html.escape(sig_name)}</strong>')
        for line in (sig_title, sig_phone, sig_extra):
            if line:
                html_lines.append(html.escape(line))
        if html_lines:
            sig_html += (
                '<p style="margin:18px 0 10px 0;color:#182439;font-family:Arial,Helvetica,sans-serif;'
                f'font-size:14.5px;line-height:1.45;">{"<br>".join(html_lines)}</p>'
            )
        if show_banner:
            sig_html += (
                '<p style="margin:0 0 14px 0;">'
                f'<img src="{html.escape(banner_src, quote=True)}" '
                f'alt="{html.escape(banner_alt, quote=True)}" '
                'style="display:block;width:100%;max-width:600px;height:auto;border:0;border-radius:6px;">'
                "</p>"
            )

    footer_html = ""
    if promotional or include_unsubscribe:
        mailing_addr = (signature.get("mailing_address") or "").strip() or "[GD Enhance mailing address]"
        unsub_href = (unsubscribe_url or "").strip() or "#unsubscribe"
        if promotional:
            plain_footer = (
                f"Promotional email from GD Enhance\n"
                f"{mailing_addr}\n"
                f"Link or reply\n"
                f"To stop receiving marketing emails from GD Enhance, unsubscribe here"
                + (f" ({unsubscribe_url})" if unsubscribe_url else "")
                + " or reply to this email."
            )
            plain_sections.append(plain_footer)
            footer_html = (
                '<div style="margin-top:18px;padding-top:12px;border-top:1px solid #e5e7eb;'
                'font-family:Arial,Helvetica,sans-serif;font-size:11.5px;line-height:1.45;color:#526071;">'
                '<p style="margin:0 0 6px 0;font-size:11.5px;color:#526071;">'
                f'Promotional email from GD Enhance<br>{html.escape(mailing_addr)}'
                "</p>"
                '<p style="margin:0;font-size:11.5px;color:#526071;">'
                '<strong style="font-weight:700;color:#182439;">Link or reply</strong><br>'
                'To stop receiving marketing emails from GD Enhance, '
                f'<a href="{html.escape(unsub_href, quote=True)}" style="color:#1746a2;text-decoration:underline;">unsubscribe here</a> '
                "or reply to this email."
                "</p>"
                "</div>"
            )
        else:
            addr_plain = f"{mailing_addr}\n" if mailing_addr and mailing_addr != "[GD Enhance mailing address]" else ""
            plain_footer = (
                f"{addr_plain}"
                f"To stop receiving emails from GD Enhance, unsubscribe here"
                + (f" ({unsubscribe_url})" if unsubscribe_url else "")
                + " or reply to this email."
            )
            plain_sections.append(plain_footer)
            addr_html = (
                f'<p style="margin:0 0 6px 0;font-size:11.5px;color:#526071;">{html.escape(mailing_addr)}</p>'
                if mailing_addr and mailing_addr != "[GD Enhance mailing address]"
                else ""
            )
            footer_html = (
                '<div style="margin-top:18px;padding-top:12px;border-top:1px solid #e5e7eb;'
                'font-family:Arial,Helvetica,sans-serif;font-size:11.5px;line-height:1.45;color:#526071;">'
                f"{addr_html}"
                '<p style="margin:0;font-size:11.5px;color:#526071;">'
                'To stop receiving emails from GD Enhance, '
                f'<a href="{html.escape(unsub_href, quote=True)}" style="color:#1746a2;text-decoration:underline;">unsubscribe here</a> '
                "or reply to this email."
                "</p>"
                "</div>"
            )

    full_plain = "\n\n".join(s for s in plain_sections if s)
    full_html = (
        '<div style="font-family:Arial,Helvetica,sans-serif;color:#182439;font-size:14.5px;line-height:1.5;max-width:640px;">'
        + "".join(body_html_parts)
        + sig_html
        + footer_html
        + "</div>"
    )
    return full_plain, full_html


class MailboxManager:
    """Manages direct SMTP/IMAP credentials (DB + env fallback), signature/banner, sending, and IMAP sync."""

    def __init__(self, desk):
        self.desk = desk
        self.s = desk.s
        self._sync_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._cache = None
        self._sig_cache = None

    def invalidate(self):
        with self._state_lock:
            self._cache = None

    def invalidate_signature(self):
        with self._state_lock:
            self._sig_cache = None

    # ---- Signature & Banner ----

    def signature(self):
        """Return safe JSON-serializable signature settings (without raw binary blob)."""
        with self._state_lock:
            if self._sig_cache is not None:
                return dict(self._sig_cache)
        row = None
        try:
            with self.desk.db() as db:
                row = db.execute(
                    """SELECT name, title, phone, extra_line, mailing_address, banner_alt,
                              banner_mime, (banner_data IS NOT NULL AND length(banner_data) > 0) AS custom_banner,
                              include_banner, include_in_inbox, include_in_campaigns, updated
                       FROM signature_config WHERE id=1"""
                ).fetchone()
        except Exception:
            row = None
        env_address = (self.s.address or "").strip()
        if row:
            sig = {
                "name": row["name"],
                "title": row["title"],
                "phone": row["phone"],
                "extra_line": row["extra_line"],
                "mailing_address": row["mailing_address"] or env_address or DEFAULT_SIGNATURE["mailing_address"],
                "banner_alt": row["banner_alt"] or DEFAULT_SIGNATURE["banner_alt"],
                "custom_banner": bool(row["custom_banner"]),
                "include_banner": bool(row["include_banner"]),
                "include_in_inbox": bool(row["include_in_inbox"]),
                "include_in_campaigns": bool(row["include_in_campaigns"]),
                "updated": int(row["updated"] or 0),
                "banner_url": f"/api/signature/banner?v={int(row['updated'] or 1)}",
            }
        else:
            sig = {
                **DEFAULT_SIGNATURE,
                "name": getattr(self.s, "default_sender_name", "") or DEFAULT_SIGNATURE["name"],
                "title": getattr(self.s, "default_sender_title", "") or DEFAULT_SIGNATURE["title"],
                "phone": getattr(self.s, "default_sender_phone", "") or DEFAULT_SIGNATURE["phone"],
                "mailing_address": env_address or DEFAULT_SIGNATURE["mailing_address"],
                "custom_banner": False,
                "updated": 1,
                "banner_url": "/api/signature/banner?v=1",
            }
        with self._state_lock:
            self._sig_cache = dict(sig)
        return sig

    def banner_asset(self):
        """Return (bytes, mime_type, filename) for the active banner image."""
        try:
            with self.desk.db() as db:
                row = db.execute("SELECT banner_mime, banner_data FROM signature_config WHERE id=1").fetchone()
            if row and row["banner_data"] and row["banner_mime"]:
                mime = row["banner_mime"].lower()
                _, _, fname = ALLOWED_IMAGE_MIMES.get(mime, ("image", "jpeg", "gd-enhance-banner.jpg"))
                return bytes(row["banner_data"]), mime, fname
        except Exception:
            pass
        if DEFAULT_BANNER_PATH.exists():
            return DEFAULT_BANNER_PATH.read_bytes(), "image/jpeg", "gd-enhance-banner.jpg"
        return b"", "image/jpeg", "gd-enhance-banner.jpg"

    def save_signature(self, data, field_validator, invalid_cls):
        if not isinstance(data, dict):
            raise invalid_cls("Enter valid signature details.")
        current = self.signature()
        name = field_validator({"name": current["name"], **data}, "name", 120, False)
        title = field_validator({"title": current["title"], **data}, "title", 140, False)
        phone = field_validator({"phone": current["phone"], **data}, "phone", 60, False)
        extra_line = field_validator({"extra_line": current["extra_line"], **data}, "extra_line", 160, False)
        mailing_address = field_validator({"mailing_address": current["mailing_address"], **data}, "mailing_address", 240, False)
        banner_alt = field_validator({"banner_alt": current["banner_alt"], **data}, "banner_alt", 260, False)
        include_banner = bool(data.get("include_banner", current["include_banner"]))
        include_in_inbox = bool(data.get("include_in_inbox", current["include_in_inbox"]))
        include_in_campaigns = bool(data.get("include_in_campaigns", current["include_in_campaigns"]))

        reset_banner = data.get("reset_banner") is True
        banner_data_url = data.get("banner_data_url")
        new_mime, new_bytes = None, None
        if isinstance(banner_data_url, str) and banner_data_url.strip():
            match = re.match(r"^data:(image/[a-zA-Z0-9.+-]+);base64,([A-Za-z0-9+/=\s]+)$", banner_data_url.strip())
            if not match:
                raise invalid_cls("Upload a valid PNG, JPG, WEBP, or GIF banner image.")
            mime = match.group(1).lower()
            if mime not in ALLOWED_IMAGE_MIMES:
                raise invalid_cls("Banner image must be PNG, JPG, WEBP, or GIF.")
            try:
                raw = base64.b64decode(match.group(2), validate=True)
            except Exception as exc:
                raise invalid_cls("Could not decode the uploaded banner image.") from exc
            if not raw or len(raw) > 4_000_000:
                raise invalid_cls("Banner image must be smaller than 4 MB.")
            new_mime, new_bytes = mime, raw

        stamp = int(time.time())
        with self.desk.db(True) as db:
            existing = db.execute("SELECT banner_mime, banner_data FROM signature_config WHERE id=1").fetchone()
            keep_mime = "" if reset_banner else (new_mime if new_mime is not None else (existing["banner_mime"] if existing else ""))
            keep_bytes = None if reset_banner else (new_bytes if new_bytes is not None else (existing["banner_data"] if existing else None))
            db.execute(
                """INSERT INTO signature_config(
                       id, name, title, phone, extra_line, mailing_address, banner_alt,
                       banner_mime, banner_data, include_banner, include_in_inbox, include_in_campaigns, updated
                   ) VALUES (1,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(id) DO UPDATE SET
                     name=excluded.name, title=excluded.title, phone=excluded.phone,
                     extra_line=excluded.extra_line, mailing_address=excluded.mailing_address,
                     banner_alt=excluded.banner_alt, banner_mime=excluded.banner_mime,
                     banner_data=excluded.banner_data, include_banner=excluded.include_banner,
                     include_in_inbox=excluded.include_in_inbox, include_in_campaigns=excluded.include_in_campaigns,
                     updated=excluded.updated""",
                (name, title, phone, extra_line, mailing_address, banner_alt,
                 keep_mime, keep_bytes, int(include_banner), int(include_in_inbox), int(include_in_campaigns), stamp),
            )
        self.invalidate_signature()
        return {"signature": self.signature()}

    def render_email(self, body_text, *, is_campaign=False, include_unsubscribe=None, unsubscribe_url="", for_browser=False):
        sig = self.signature()
        include_sig = sig["include_in_campaigns"] if is_campaign else sig["include_in_inbox"]
        banner_src = sig["banner_url"] if for_browser else f"cid:{BANNER_CID}"
        show_unsub = is_campaign if include_unsubscribe is None else bool(include_unsubscribe)
        return format_email_document(
            body_text,
            sig,
            include_signature=include_sig,
            promotional=is_campaign,
            include_unsubscribe=show_unsub,
            unsubscribe_url=unsubscribe_url,
            banner_src=banner_src,
        )

    # ---- SMTP / IMAP Credentials ----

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
        decrypted_pw = decrypt_secret(row["password"], s.secret_key) if (row and row["password"]) else ""
        if row and row["enabled"] and row["email"] and decrypted_pw:
            creds = {
                "source": "workspace",
                "email": row["email"].strip().lower(),
                "from_name": (row["from_name"] or s.smtp_from_name or s.business).strip(),
                "smtp_host": (row["smtp_host"] or DEFAULT_SMTP_HOST).strip(),
                "smtp_port": int(row["smtp_port"] or DEFAULT_SMTP_PORT),
                "imap_host": (row["imap_host"] or row["smtp_host"] or DEFAULT_IMAP_HOST).strip(),
                "imap_port": int(row["imap_port"] or DEFAULT_IMAP_PORT),
                "username": (row["username"] or row["email"]).strip(),
                "password": decrypted_pw,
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
        encrypted_pw = encrypt_secret(candidate["password"], self.s.secret_key)
        dns_info = check_domain_dns(email_addr.rsplit("@", 1)[-1], live=self.s.live)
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
                 email_addr, encrypted_pw, daily_cap, stamp),
            )
            db.execute("UPDATE mailboxes SET is_primary=0")
            db.execute(
                """INSERT INTO mailboxes(email,from_name,smtp_host,smtp_port,imap_host,imap_port,
                                         username,password,daily_cap,dns_json,enabled,is_primary,updated)
                   VALUES (?,?,?,?,?,?,?,?,?,?,1,1,?)
                   ON CONFLICT(email) DO UPDATE SET
                     from_name=excluded.from_name, smtp_host=excluded.smtp_host, smtp_port=excluded.smtp_port,
                     imap_host=excluded.imap_host, imap_port=excluded.imap_port, username=excluded.username,
                     password=excluded.password, daily_cap=excluded.daily_cap, dns_json=excluded.dns_json,
                     enabled=1, is_primary=1, updated=excluded.updated, health_error='', benched_until=0""",
                (email_addr, from_name, smtp_host, smtp_port, imap_host, imap_port,
                 email_addr, encrypted_pw, daily_cap, json.dumps(dns_info), stamp),
            )
            self._sync_domain_row(db, email_addr, from_name, daily_cap, smtp_host, stamp, dns_info)
        self.invalidate()
        sync_result = {"synced": 0, "error": ""}
        if self.s.live:
            sync_result = self.sync_inbox(limit=40, refresh_html=True)
        return {
            "status": self.status(),
            "test": check,
            "sync": sync_result,
        }

    def disconnect(self):
        stamp = int(time.time())
        with self.desk.db(True) as db:
            db.execute("UPDATE mailbox_config SET password='', enabled=0, updated=? WHERE id=1", (stamp,))
            db.execute("UPDATE mailboxes SET password='', enabled=0, updated=? WHERE is_primary=1", (stamp,))
        self.invalidate()
        return {"status": self.status()}

    # ---- Multi-Inbox Pool & Rotation ----

    def list_mailboxes(self):
        today_s = date.today().isoformat()
        try:
            with self.desk.db() as db:
                rows = db.execute(
                    """SELECT id, email, from_name, smtp_host, smtp_port, imap_host, imap_port,
                              daily_cap, warmup_enabled, warmup_start_date, warmup_increment,
                              sent_today, sent_day, dns_json, enabled, is_primary, last_used, updated,
                              health_error, benched_until
                       FROM mailboxes ORDER BY is_primary DESC, id ASC"""
                ).fetchall()
        except Exception:
            return []
        result = []
        for row in rows:
            d = dict(row)
            d["enabled"] = bool(d["enabled"])
            d["is_primary"] = bool(d["is_primary"])
            d["warmup_enabled"] = bool(d["warmup_enabled"])
            d["sent_today"] = int(d["sent_today"] or 0) if d["sent_day"] == today_s else 0
            d["effective_cap"] = effective_daily_cap(d, today_s)
            d["healthy"] = int(d["benched_until"] or 0) <= int(time.time())
            if d["healthy"]:
                d["health_error"] = ""
            d["provider"] = _provider_label(d["smtp_host"])
            try:
                d["dns"] = json.loads(d.pop("dns_json") or "{}")
            except Exception:
                d["dns"] = {}
            result.append(d)
        return result

    def total_daily_cap(self):
        items = [m for m in self.list_mailboxes() if m["enabled"]]
        if items:
            return sum(m["effective_cap"] for m in items)
        return self._load_creds()["daily_cap"]

    def save_mailbox(self, data, address_validator, field_validator, number_validator, invalid_cls):
        email_addr = address_validator("email", field_validator(data, "email", 254))
        from_name = field_validator({"from_name": self.s.business, **data}, "from_name", 80, False)
        smtp_host = field_validator({"smtp_host": DEFAULT_SMTP_HOST, **data}, "smtp_host", 253)
        smtp_port = number_validator({"smtp_port": DEFAULT_SMTP_PORT, **data}, "smtp_port", 1, 65535)
        imap_host = field_validator({"imap_host": smtp_host, **data}, "imap_host", 253)
        imap_port = number_validator({"imap_port": DEFAULT_IMAP_PORT, **data}, "imap_port", 1, 65535)
        daily_cap = number_validator({"daily_cap": 100, **data}, "daily_cap", 1, 2000)
        warmup_enabled = 1 if data.get("warmup_enabled") is True else 0
        warmup_inc = number_validator({"warmup_increment": 5, **data}, "warmup_increment", 1, 200)
        warmup_start = field_validator({"warmup_start_date": date.today().isoformat(), **data}, "warmup_start_date", 10, False) or date.today().isoformat()
        is_primary = 1 if data.get("is_primary") is True else 0
        if any(ch in smtp_host or ch in imap_host for ch in " \t\r\n/\\"):
            raise invalid_cls("Enter a valid mail server hostname.")
        existing_pw = ""
        with self.desk.db() as db:
            prev = db.execute("SELECT password FROM mailboxes WHERE email=?", (email_addr,)).fetchone()
            if prev and prev["password"]:
                existing_pw = decrypt_secret(prev["password"], self.s.secret_key)
        raw_pw = data.get("password")
        password = raw_pw if isinstance(raw_pw, str) and raw_pw else existing_pw
        if self.s.live and not password:
            raise invalid_cls("Enter the mailbox password.")
        candidate = {
            "email": email_addr, "from_name": from_name, "smtp_host": smtp_host, "smtp_port": smtp_port,
            "imap_host": imap_host, "imap_port": imap_port, "username": email_addr,
            "password": password or "demo-password", "daily_cap": daily_cap, "enabled": True,
        }
        check = self.test_connection(candidate)
        if self.s.live and not check["ok"]:
            raise invalid_cls(check["detail"])
        dns_info = check_domain_dns(email_addr.rsplit("@", 1)[-1], live=self.s.live)
        encrypted_pw = encrypt_secret(candidate["password"], self.s.secret_key)
        stamp = int(time.time())
        with self.desk.db(True) as db:
            count = db.execute("SELECT COUNT(*) FROM mailboxes").fetchone()[0]
            if is_primary or count == 0:
                db.execute("UPDATE mailboxes SET is_primary=0")
                is_primary = 1
            db.execute(
                """INSERT INTO mailboxes(
                       email, from_name, smtp_host, smtp_port, imap_host, imap_port,
                       username, password, daily_cap, warmup_enabled, warmup_start_date,
                       warmup_increment, dns_json, enabled, is_primary, updated
                   ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,1,?,?)
                   ON CONFLICT(email) DO UPDATE SET
                     from_name=excluded.from_name, smtp_host=excluded.smtp_host, smtp_port=excluded.smtp_port,
                     imap_host=excluded.imap_host, imap_port=excluded.imap_port, username=excluded.username,
                     password=excluded.password, daily_cap=excluded.daily_cap,
                     warmup_enabled=excluded.warmup_enabled, warmup_start_date=excluded.warmup_start_date,
                     warmup_increment=excluded.warmup_increment, dns_json=excluded.dns_json,
                     enabled=1, is_primary=CASE WHEN excluded.is_primary=1 THEN 1 ELSE mailboxes.is_primary END,
                     updated=excluded.updated, health_error='', benched_until=0""",
                (email_addr, from_name, smtp_host, smtp_port, imap_host, imap_port,
                 email_addr, encrypted_pw, daily_cap, warmup_enabled, warmup_start,
                 warmup_inc, json.dumps(dns_info), is_primary, stamp),
            )
            if is_primary:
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
                     email_addr, encrypted_pw, daily_cap, stamp),
                )
            self._sync_domain_row(db, email_addr, from_name, daily_cap, smtp_host, stamp, dns_info)
        self.invalidate()
        return {"mailboxes": self.list_mailboxes(), "dns": dns_info, "test": check}

    def delete_mailbox(self, data, number_validator, invalid_cls):
        mid = number_validator(data, "id")
        with self.desk.db(True) as db:
            row = db.execute("SELECT id, is_primary FROM mailboxes WHERE id=?", (mid,)).fetchone()
            if not row:
                raise invalid_cls("Mailbox not found.")
            db.execute("DELETE FROM mailboxes WHERE id=?", (mid,))
            if row["is_primary"]:
                nxt = db.execute("SELECT * FROM mailboxes WHERE enabled=1 ORDER BY id LIMIT 1").fetchone()
                if nxt:
                    db.execute("UPDATE mailboxes SET is_primary=1 WHERE id=?", (nxt["id"],))
        self.invalidate()
        return {"mailboxes": self.list_mailboxes()}

    def check_mailbox_dns(self, data, number_validator, invalid_cls):
        mid = number_validator(data, "id")
        with self.desk.db() as db:
            row = db.execute("SELECT email FROM mailboxes WHERE id=?", (mid,)).fetchone()
        if not row:
            raise invalid_cls("Mailbox not found.")
        dom = row["email"].rsplit("@", 1)[-1]
        dns_info = check_domain_dns(dom, live=self.s.live)
        with self.desk.db(True) as db:
            db.execute("UPDATE mailboxes SET dns_json=?, updated=? WHERE id=?", (json.dumps(dns_info), int(time.time()), mid))
        return {"id": mid, "domain": dom, "dns": dns_info, "mailboxes": self.list_mailboxes()}

    def _pick_sending_creds(self, preferred_email=None):
        """Pick an enabled mailbox using round-robin rotation respecting daily warmup caps."""
        today_s = date.today().isoformat()
        with self.desk.db(True) as db:
            rows = db.execute(
                "SELECT * FROM mailboxes WHERE enabled=1 AND password!='' ORDER BY last_used ASC, id ASC"
            ).fetchall()
            if not rows:
                return self._load_creds()
            stamp = int(time.time())
            candidates = [dict(r) for r in rows if int(r["benched_until"] or 0) <= stamp]
            if not candidates:
                problems = "; ".join(f"{r['email']}: {r['health_error'] or 'failing'}" for r in rows)
                raise MailboxError(f"Every sending mailbox is out of rotation ({problems[:400]}). "
                                   "Fix them in Inbox, then resume the campaign.", "pause")
            chosen = None
            if preferred_email:
                pref_low = preferred_email.strip().lower()
                for c in candidates:
                    if c["email"].lower() == pref_low:
                        sent = int(c["sent_today"] or 0) if c["sent_day"] == today_s else 0
                        if sent < effective_daily_cap(c, today_s):
                            chosen = c
                            break
            if chosen is None:
                for c in candidates:
                    sent = int(c["sent_today"] or 0) if c["sent_day"] == today_s else 0
                    if sent < effective_daily_cap(c, today_s):
                        chosen = c
                        break
            if chosen is None:
                raise MailboxError("Connected mailboxes reached today's sending limits.", "defer")
            new_sent = (int(chosen["sent_today"] or 0) if chosen["sent_day"] == today_s else 0) + 1
            db.execute(
                "UPDATE mailboxes SET sent_today=?, sent_day=?, last_used=? WHERE id=?",
                (new_sent, today_s, int(time.time()), chosen["id"]),
            )
        return {
            "source": "workspace",
            "mailbox_id": chosen["id"],
            "email": chosen["email"].strip().lower(),
            "from_name": (chosen["from_name"] or self.s.business).strip(),
            "smtp_host": (chosen["smtp_host"] or DEFAULT_SMTP_HOST).strip(),
            "smtp_port": int(chosen["smtp_port"] or DEFAULT_SMTP_PORT),
            "imap_host": (chosen["imap_host"] or chosen["smtp_host"] or DEFAULT_IMAP_HOST).strip(),
            "imap_port": int(chosen["imap_port"] or DEFAULT_IMAP_PORT),
            "username": (chosen["username"] or chosen["email"]).strip(),
            "password": decrypt_secret(chosen["password"], self.s.secret_key),
            "daily_cap": effective_daily_cap(chosen, today_s),
            "enabled": True,
        }

    def sync_all_inboxes(self, limit=50):
        """Sync all enabled mailboxes in the pool (or fallback to primary)."""
        total_synced = 0
        last_err = ""
        with self.desk.db() as db:
            rows = db.execute("SELECT * FROM mailboxes WHERE enabled=1 AND password!='' ORDER BY is_primary DESC, id ASC").fetchall()
        if not rows:
            return self.sync_inbox(limit=limit)
        for row in rows:
            creds = {
                "email": row["email"].strip().lower(),
                "from_name": row["from_name"] or self.s.business,
                "smtp_host": row["smtp_host"] or DEFAULT_SMTP_HOST,
                "smtp_port": int(row["smtp_port"] or DEFAULT_SMTP_PORT),
                "imap_host": row["imap_host"] or row["smtp_host"] or DEFAULT_IMAP_HOST,
                "imap_port": int(row["imap_port"] or DEFAULT_IMAP_PORT),
                "username": row["username"] or row["email"],
                "password": decrypt_secret(row["password"], self.s.secret_key),
                "enabled": True,
            }
            res = self.sync_inbox(limit=limit, creds_override=creds)
            total_synced += res.get("synced", 0)
            if res.get("error"):
                last_err = res["error"]
        return {"synced": total_synced, "error": last_err}

    def _sync_domain_row(self, db, email_addr, from_name, daily_cap, smtp_host, stamp, dns_info=None):
        if not email_addr or "@" not in email_addr:
            return
        domain = email_addr.rsplit("@", 1)[-1].lower()
        label = _provider_label(smtp_host)
        dns_res = dns_info or check_domain_dns(domain, live=self.s.live)
        checks = json.dumps({
            "smtp": True, "imap": True, "ses_verified": True,
            "dkim": bool(dns_res.get("dkim")), "mail_from": bool(dns_res.get("mx")),
            "spf": bool(dns_res.get("spf")), "dmarc": bool(dns_res.get("dmarc")),
        })
        detail = f"Connected via {label} ({email_addr}). {dns_res.get('summary', 'Ready to send.')}"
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
                   from_name=None, reply_to=None, in_reply_to=None, extra_headers=None,
                   rotate=False, ics_content=None):
        creds = self._pick_sending_creds(from_email) if rotate else self._load_creds()
        if not creds["enabled"]:
            raise MailboxError("Email mailbox is not connected. Enter your PrivateEmail password in Inbox.", "pause")
        try:
            return self._deliver(creds, to_addr, subject, text_body, html_body, from_email, from_name,
                                 reply_to, in_reply_to, extra_headers, rotate, ics_content)
        except Exception as exc:
            # The server did not take the message, so it must not use up this mailbox's daily cap.
            self._refund_send(creds)
            error = _smtp_error(exc, creds.get("email", ""))
            if error.bench_seconds and creds.get("mailbox_id"):
                self._bench(creds["mailbox_id"], str(error), error.bench_seconds)
                if self._healthy_count() > 0:
                    # Other mailboxes still work: requeue this prospect for one of them instead of pausing.
                    error = MailboxError(f"{error} {creds['email']} was taken out of rotation; "
                                         "sending continues from the other mailboxes.", "defer")
            raise error from exc

    def _deliver(self, creds, to_addr, subject, text_body, html_body, from_email, from_name,
                 reply_to, in_reply_to, extra_headers, rotate, ics_content):
        sender_email = (from_email or creds["email"]).strip()
        if rotate or "privateemail" in creds["smtp_host"].lower() and sender_email.lower() != creds["email"].lower():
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
            if f"cid:{BANNER_CID}" in html_body:
                banner_bytes, banner_mime, banner_fname = self.banner_asset()
                if banner_bytes:
                    maintype, subtype, _ = ALLOWED_IMAGE_MIMES.get(banner_mime, ("image", "jpeg", banner_fname))
                    html_part = msg.get_payload()[-1]
                    html_part.add_related(
                        banner_bytes,
                        maintype=maintype,
                        subtype=subtype,
                        cid=f"<{BANNER_CID}>",
                        filename=banner_fname,
                        disposition="inline",
                    )
        if ics_content:
            msg.add_attachment(
                ics_content.encode("utf-8"),
                maintype="text",
                subtype="calendar",
                filename="invite.ics",
            )

        with self._open_smtp(creds, timeout=20) as conn:
            conn.send_message(msg, from_addr=sender_email, to_addrs=[to_addr])
        return msg_id.strip("<>")[:80]

    def _bench(self, mailbox_id, error, seconds):
        with self.desk.db(True) as db:
            db.execute("UPDATE mailboxes SET health_error=?, benched_until=? WHERE id=?",
                       (_clean_line(error, 500), int(time.time()) + seconds, mailbox_id))

    def _healthy_count(self):
        with self.desk.db() as db:
            return db.execute("SELECT COUNT(*) FROM mailboxes WHERE enabled=1 AND password!='' AND benched_until<=?",
                              (int(time.time()),)).fetchone()[0]

    def _refund_send(self, creds):
        mailbox_id = creds.get("mailbox_id")
        if not mailbox_id:
            return
        with self.desk.db(True) as db:
            db.execute("UPDATE mailboxes SET sent_today=MAX(0,sent_today-1) WHERE id=? AND sent_day=?",
                       (mailbox_id, date.today().isoformat()))

    def sync_inbox(self, limit=50, refresh_html=False, creds_override=None):
        creds = creds_override or self._load_creds()
        if not self.s.live:
            return {"synced": 0, "error": "", "demo": True}
        if not (creds["enabled"] and creds["imap_host"] and creds["username"] and creds["password"]):
            return {"synced": 0, "error": "Mailbox not connected."}
        if not self._sync_lock.acquire(blocking=False):
            return {"synced": 0, "error": "", "busy": True}
        account = creds["email"]
        synced = 0
        updated_html = 0
        try:
            with self.desk.db() as db:
                row = db.execute(
                    "SELECT uidvalidity, last_uid, synced_count FROM mailbox_sync WHERE account=?",
                    (account,),
                ).fetchone()
                missing_html = bool(
                    db.execute(
                        "SELECT 1 FROM messages WHERE source_id LIKE 'imap:%' AND body_html='' LIMIT 1"
                    ).fetchone()
                )
            prev_validity = int(row["uidvalidity"]) if row else 0
            last_uid = int(row["last_uid"]) if row else 0
            total_synced = int(row["synced_count"]) if row else 0
            do_backfill = refresh_html or missing_html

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

                if prev_validity and uidvalidity == prev_validity and last_uid > 0 and not do_backfill:
                    typ, data = conn.uid("SEARCH", None, f"UID {last_uid + 1}:*")
                    raw_ids = data[0].split() if typ == "OK" and data and data[0] else []
                    uids = [int(x) for x in raw_ids if x.isdigit() and int(x) > last_uid]
                else:
                    typ, data = conn.uid("SEARCH", None, "ALL")
                    raw_ids = data[0].split() if typ == "OK" and data and data[0] else []
                    all_uids = [int(x) for x in raw_ids if x.isdigit()]
                    uids = all_uids[-limit:] if len(all_uids) > limit else all_uids
                    if not (prev_validity and uidvalidity == prev_validity and last_uid > 0):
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
                    body, body_html = _extract_message_parts(parsed)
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
                        message_id_header=msg_id_header, body_html=body_html,
                    )
                    if inserted:
                        synced += 1
                    elif body_html:
                        # Upgrade an earlier plain-text-only synced message to rich HTML.
                        with self.desk.db(True) as db:
                            cur = db.execute(
                                "UPDATE messages SET body_html=?, subject=CASE WHEN subject='' THEN ? ELSE subject END WHERE source_id=? AND body_html=''",
                                (body_html, subject, source_id),
                            )
                            if cur.rowcount:
                                updated_html += 1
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
            return {"synced": synced, "updated_html": updated_html, "error": "", "last_sync": stamp}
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
        enabled = [m for m in self.mailbox.list_mailboxes() if m["enabled"]]
        pool = [m for m in enabled if m["healthy"]]
        benched = [m for m in enabled if not m["healthy"]]
        if enabled and not pool:
            problems = "; ".join(f"{m['email']}: {m['health_error']}" for m in benched)
            return {
                "ready": False, "demo": False, "provider": "smtp",
                "sender": info["email"], "cap": 0, "rate": 0, "available": 0,
                "detail": f"Every sending mailbox is out of rotation ({problems[:400]}). Fix them in Inbox.",
            }
        pool_count = len(pool)
        cap = sum(m["effective_cap"] for m in pool) if pool else self.mailbox.total_daily_cap()
        available = sum(max(0, m["effective_cap"] - m["sent_today"]) for m in pool) if pool else cap
        pool_note = f" across {pool_count} rotating mailboxes" if pool_count > 1 else f" ({info['email']})"
        return {
            "ready": True, "demo": False, "provider": "smtp",
            "sender": info["email"], "cap": cap, "rate": 0.5,
            "available": available,
            "detail": f"Ready to send via {info['provider']}{pool_note}. Daily cap: {cap}/day." + (
                f" Out of rotation: {', '.join(m['email'] for m in benched)}." if benched else ""),
        }

    def dns_records_for(self, domain, mail_from="", dkim_tokens=None):
        return []

    def provision_domain(self, domain, mail_from=""):
        info = self.mailbox.status()
        dom = domain.strip().lower()
        pool = [m for m in self.mailbox.list_mailboxes() if m["enabled"] and m["email"].endswith("@" + dom)]
        if (info["configured"] and info["email"].endswith("@" + dom)) or pool:
            dns_res = check_domain_dns(dom, live=self.s.live)
            return {
                "status": "verified",
                "dkim_tokens": [],
                "checks": {
                    "smtp": True, "imap": True, "ses_verified": True,
                    "dkim": bool(dns_res.get("dkim")), "mail_from": bool(dns_res.get("mx")),
                    "spf": bool(dns_res.get("spf")), "dmarc": bool(dns_res.get("dmarc")),
                },
                "detail": f"Connected via {info['provider']} ({pool[0]['email'] if pool else info['email']}). {dns_res.get('summary', '')}",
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
             from_email=None, from_name=None, reply_to=None, html_body=""):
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
                html_body=html_body,
                from_email=from_email,
                from_name=from_name,
                reply_to=reply_to,
                extra_headers=headers,
                rotate=True,
            )
        except MailboxError as exc:
            raise SendError(str(exc), exc.outcome) from exc
