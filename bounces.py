"""Recognise permanent email failures: refused recipients and bounce-back (NDR) emails in the inbox."""

import re

RECIPIENT_REFUSED = "Recipient email address was rejected"

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+'-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
BOUNCE_SENDERS = {"mailer-daemon", "postmaster", "mail-daemon", "mailerdaemon"}
BOUNCE_SUBJECT_RE = re.compile(
    r"undeliver|delivery status notification \(failure\)|delivery has failed|delivery failure|"
    r"returned mail|failure notice|mail delivery failed|could not be delivered|address not found|"
    r"non-?delivery|message not delivered",
    re.I,
)
# Phrases that mean the address itself is bad (a permanent failure).
PERMANENT_RE = re.compile(
    r"\b5\.[0-9]\.[0-9]{1,3}\b|\b55[0-4]\b|user unknown|unknown user|no such user|does not exist|"
    r"doesn'?t exist|address not found|mailbox unavailable|mailbox not found|recipient address rejected|"
    r"invalid recipient|unknown recipient|no such recipient|account (?:has been )?disabled|"
    r"address (?:couldn'?t|could not) be found|permanent(?:ly)? (?:error|failure|fatal)",
    re.I,
)
# Phrases that mean the server will keep trying: not a bad address (yet).
TEMPORARY_RE = re.compile(
    r"\b4\.[0-9]\.[0-9]{1,3}\b|will (?:retry|continue trying|keep trying)|delayed|has been delayed|"
    r"temporar(?:y|ily)|not yet been delivered",
    re.I,
)


def is_bad_recipient(detail):
    """True when a send error says the recipient address itself was refused."""
    return str(detail or "").startswith(RECIPIENT_REFUSED)


def _report_recipients(message):
    """Failed recipients from a standard delivery report (message/delivery-status), or None if there is none."""
    found, saw_report = [], False
    for part in message.walk():
        if part.get_content_type() != "message/delivery-status":
            continue
        saw_report = True
        payload = part.get_payload()
        blocks = payload if isinstance(payload, list) else []
        for block in blocks:
            action = str(block.get("Action", "")).strip().lower()
            status = str(block.get("Status", "")).strip()
            recipient = str(block.get("Final-Recipient", "") or block.get("Original-Recipient", ""))
            if action != "failed" or (status and not status.startswith("5")):
                continue
            match = EMAIL_RE.search(recipient.split(";", 1)[-1])
            if match:
                found.append(match.group(0).lower())
    return found if saw_report else None


def looks_like_bounce(sender_email, subject, content_type=""):
    local = str(sender_email or "").split("@", 1)[0].lower()
    return (local in BOUNCE_SENDERS or "report-type=delivery-status" in str(content_type).lower().replace(" ", "")
            or bool(BOUNCE_SUBJECT_RE.search(str(subject or ""))))


def failed_recipients(message, sender_email, subject, body, own_addresses=()):
    """Addresses a bounce-back email says permanently failed. Empty for anything that is not a hard bounce.

    Prefers the machine-readable delivery report. Without one, falls back to the text, but only when it reads
    as a permanent failure. Callers must still check the addresses against people they actually emailed.
    """
    if not looks_like_bounce(sender_email, subject, message.get("Content-Type", "") if message is not None else ""):
        return []
    own = {str(a).lower() for a in own_addresses if a} | {str(sender_email or "").lower()}
    reported = _report_recipients(message) if message is not None else None
    if reported is not None:
        return sorted({a for a in reported if a not in own})
    text = str(body or "")
    if not PERMANENT_RE.search(text) or TEMPORARY_RE.search(text):
        return []
    return sorted({a.lower() for a in EMAIL_RE.findall(text)} - own)
