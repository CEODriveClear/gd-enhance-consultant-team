"""AI Campaign Studio attachments: Google Docs reader, document parser, and niche template matcher."""
from __future__ import annotations

from html.parser import HTMLParser
import io
import json
import re
import shutil
import subprocess
import tempfile
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ET
import zipfile

from desk import Invalid

MAX_TEXT_CHARS = 120_000
MAX_DOWNLOAD_BYTES = 4 * 1024 * 1024
MAX_UPLOAD_BYTES = 10 * 1024 * 1024

GOOGLE_DOC_RE = re.compile(
    r"^/document/(?:u/\d+/)?d/(?:e/(?P<pub>[a-zA-Z0-9_-]{10,160})|(?P<id>[a-zA-Z0-9_-]{10,160}))(?:/|$)"
)

MERGE_TAG_ALIASES = {
    "first_name": "first_name",
    "firstname": "first_name",
    "first name": "first_name",
    "fname": "first_name",
    "name": "first_name",
    "contact_name": "first_name",
    "contact name": "first_name",
    "lead_name": "first_name",
    "lead name": "first_name",
    "prospect_name": "first_name",
    "prospect name": "first_name",
    "full_name": "full_name",
    "fullname": "full_name",
    "full name": "full_name",
    "company": "company",
    "company_name": "company",
    "company name": "company",
    "business_name": "company",
    "business name": "company",
    "practice": "company",
    "practice_name": "company",
    "practice name": "company",
    "firm": "company",
    "firm_name": "company",
    "firm name": "company",
    "law_firm": "company",
    "law firm": "company",
    "clinic": "company",
    "clinic_name": "company",
    "clinic name": "company",
    "organization": "company",
    "org": "company",
    "city": "city",
    "state": "state",
    "region": "state",
    "location": "location",
    "city_state": "location",
    "city, state": "location",
    "niche": "niche",
    "industry": "niche",
    "specialty": "niche",
    "vertical": "niche",
    "sub_niche": "sub_niche",
    "subniche": "sub_niche",
    "sub niche": "sub_niche",
    "sub-niche": "sub_niche",
    "sub_industry": "sub_niche",
    "sub industry": "sub_niche",
    "title": "title",
    "job_title": "title",
    "job title": "title",
    "role": "title",
    "website": "website",
    "url": "website",
    "domain": "website",
    "headcount": "headcount",
    "team_size": "headcount",
    "team size": "headcount",
    "employees": "headcount",
    "business": "business",
    "your_name": "business",
    "your name": "business",
    "my_name": "business",
    "my name": "business",
    "your_company": "business",
    "your company": "business",
    "my_company": "business",
    "my company": "business",
    "sender": "business",
    "sender_name": "business",
    "sender name": "business",
    "owner": "owner",
    "account_owner": "owner",
    "account owner": "owner",
    "rep_name": "owner",
    "rep name": "owner",
}

EXTRA_NICHE_SYNONYMS = {
    "dentists-dental-practices": (
        "dentist", "dentists", "dental", "orthodontist", "orthodontists", "orthodontics",
        "implant", "implants", "cosmetic dentistry", "endodontist", "periodontist",
    ),
    "law-firms-attorneys": (
        "law firm", "law firms", "attorney", "attorneys", "lawyer", "lawyers", "legal",
        "personal injury", "pi law", "injury law", "family law", "criminal defense", "immigration law",
    ),
    "medical-practices-clinics": (
        "medical", "clinic", "clinics", "doctor", "doctors", "physician", "physicians",
        "dermatology", "dermatologist", "plastic surgery", "plastic surgeon", "healthcare",
    ),
    "health-wellness": (
        "health", "wellness", "chiropractor", "chiropractors", "chiropractic",
        "medspa", "med spa", "med spas", "aesthetics", "aesthetic", "fitness", "gym", "physical therapy",
    ),
    "ria-wealth-financial-advisors": (
        "ria", "wealth", "financial advisor", "financial advisors", "wealth management",
        "fiduciary", "cfp", "financial planner", "financial planning", "cpa", "accounting",
    ),
    "real-estate-energy": (
        "real estate", "realtor", "realtors", "brokerage", "mortgage", "property management",
        "energy", "solar", "oil and gas",
    ),
    "veterinary": (
        "vet", "vets", "veterinary", "veterinarian", "veterinarians", "animal hospital", "pet clinic",
    ),
    "marketing-technology": (
        "marketing", "martech", "agency", "agencies", "saas", "software",
    ),
    "consulting-business-services": (
        "consulting", "consultant", "consultants", "business services", "b2b services",
    ),
    "banks-insurance": (
        "bank", "banks", "banking", "insurance", "insurance agency", "insurance broker",
    ),
    "other-business-owners-executives": (
        "business owner", "business owners", "executive", "executives", "founder", "founders", "ceo",
    ),
    "education-nonprofit": (
        "education", "nonprofit", "nonprofits", "school", "schools", "university",
    ),
}

STOPWORDS = {
    "a", "an", "the", "and", "or", "for", "of", "in", "on", "to", "with", "email", "emails",
    "template", "templates", "cold", "outreach", "campaign", "script", "scripts", "sequence",
    "copy", "niche", "industry", "category", "vertical", "section", "version", "draft",
}

COMMON_NICHE_PHRASES = (
    ("roofing", ("roofing", "roofer", "roofers")),
    ("hvac", ("hvac", "heating and cooling", "air conditioning")),
    ("plumbing", ("plumbing", "plumber", "plumbers")),
    ("electrical", ("electrician", "electricians", "electrical contractor")),
    ("solar", ("solar", "solar installer", "solar installers")),
    ("remodeling", ("remodeling", "remodeler", "home remodeling", "kitchen remodel")),
    ("landscaping", ("landscaping", "landscaper", "lawn care")),
    ("pest-control", ("pest control", "exterminator")),
    ("construction", ("construction", "general contractor", "general contractors")),
    ("auto-repair", ("auto repair", "auto shop", "mechanic", "body shop", "dealership")),
    ("ecommerce", ("ecommerce", "e-commerce", "shopify", "dtc brand")),
    ("restaurants", ("restaurant", "restaurants", "hospitality", "catering")),
    ("accounting-cpa", ("accounting", "accountant", "accountants", "bookkeeping", "cpa")),
    ("cleaning", ("cleaning", "janitorial", "maid service")),
    ("moving", ("moving company", "movers")),
    ("staffing-recruiting", ("recruiting", "recruiter", "staffing agency")),
    ("logistics", ("logistics", "trucking", "freight")),
    ("manufacturing", ("manufacturing", "manufacturer", "manufacturers")),
    ("coaching", ("coach", "coaches", "coaching", "course creator")),
)


class _HTMLTextExtractor(HTMLParser):
    BLOCK_TAGS = {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "hr", "section", "article"}
    SKIP_TAGS = {"script", "style", "noscript", "head"}

    def __init__(self):
        super().__init__()
        self._chunks = []
        self._skip = 0
        self.title = ""
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        if t == "title":
            self._in_title = True
        if t in self.SKIP_TAGS:
            self._skip += 1
        elif self._skip == 0 and t in self.BLOCK_TAGS:
            self._chunks.append("\n")

    def handle_endtag(self, tag):
        t = tag.lower()
        if t == "title":
            self._in_title = False
        if t in self.SKIP_TAGS and self._skip > 0:
            self._skip -= 1
        elif self._skip == 0 and t in self.BLOCK_TAGS:
            self._chunks.append("\n")

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        if self._skip == 0 and data:
            self._chunks.append(data)

    def get_text(self):
        raw = "".join(self._chunks)
        raw = re.sub(r"[ \t]+\n", "\n", raw)
        raw = re.sub(r"\n{3,}", "\n\n", raw)
        return raw.strip()


def _clean_text(text: str) -> str:
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n").lstrip("\ufeff")
    text = re.sub(r"\n{4,}", "\n\n\n", text)
    return text.strip()[:MAX_TEXT_CHARS]


def parse_google_doc_url(url: str) -> tuple[str, str]:
    """Validate a Google Docs URL and return (kind, doc_id). Raises Invalid if invalid."""
    raw = (url or "").strip()
    if not raw:
        raise Invalid("Paste a Google Docs link.")
    if not raw.startswith(("http://", "https://")):
        raw = "https://" + raw
    parsed = urlparse(raw)
    host = (parsed.hostname or "").lower()
    if host != "docs.google.com":
        raise Invalid("Enter a valid Google Docs link (https://docs.google.com/document/d/...).")
    match = GOOGLE_DOC_RE.match(parsed.path or "")
    if not match:
        raise Invalid("Could not find a Google Doc ID in that link. Copy the full docs.google.com/document/d/... URL.")
    if match.group("pub"):
        return "pub", match.group("pub")
    return "id", match.group("id")


def fetch_google_doc(url: str, *, opener=None) -> tuple[str, str]:
    """Fetch a Google Doc as plain text. Returns (inferred_title, extracted_text)."""
    kind, doc_id = parse_google_doc_url(url)
    if kind == "pub":
        export_url = f"https://docs.google.com/document/d/e/{doc_id}/pub"
    else:
        export_url = f"https://docs.google.com/document/d/{doc_id}/export?format=txt"

    req = Request(
        export_url,
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; GDEnhanceCRM/1.0)",
            "Accept": "text/plain, text/html;q=0.9, */*;q=0.5",
        },
    )
    fetch_fn = opener or urlopen
    try:
        with fetch_fn(req, timeout=15) as resp:
            final_url = getattr(resp, "geturl", lambda: export_url)() or export_url
            final_host = (urlparse(final_url).hostname or "").lower()
            if "accounts.google.com" in final_host:
                raise Invalid(
                    "This Google Doc is private. In Google Docs click Share → General access → "
                    "'Anyone with the link' (Viewer), then retry — or download as .docx/.txt and upload it."
                )
            ctype = (resp.headers.get("Content-Type") or "").lower() if getattr(resp, "headers", None) else ""
            raw = resp.read(MAX_DOWNLOAD_BYTES + 1)
            if len(raw) > MAX_DOWNLOAD_BYTES:
                raise Invalid("Google Doc is too large (max 4 MB of text).")
    except HTTPError as exc:
        if exc.code in (401, 403):
            raise Invalid(
                "This Google Doc is private. In Google Docs click Share → General access → "
                "'Anyone with the link' (Viewer), then retry — or download as .docx/.txt and upload it."
            ) from exc
        if exc.code == 404:
            raise Invalid("Google Doc not found. Double-check the link and sharing settings.") from exc
        raise Invalid(f"Could not read Google Doc (HTTP {exc.code}).") from exc
    except URLError as exc:
        raise Invalid("Could not reach Google Docs right now. Try again or upload the doc as .docx / .txt.") from exc

    decoded = raw.decode("utf-8", errors="replace")
    lower_head = decoded[:1200].lower()
    if "accounts.google.com" in lower_head or ("servicelogin" in lower_head and "<html" in lower_head):
        raise Invalid(
            "This Google Doc is private. In Google Docs click Share → General access → "
            "'Anyone with the link' (Viewer), then retry — or download as .docx/.txt and upload it."
        )

    title = ""
    if kind == "pub" or "text/html" in ctype or decoded.lstrip().lower().startswith(("<!doctype html", "<html")):
        parser = _HTMLTextExtractor()
        parser.feed(decoded)
        title = re.sub(r"\s*-\s*Google Docs\s*$", "", parser.title.strip(), flags=re.IGNORECASE)
        text = _clean_text(parser.get_text())
    else:
        text = _clean_text(decoded)
        # Try deriving a clean title from the first non-empty line if short
        first_line = next((ln.strip().lstrip("#").strip() for ln in text.splitlines() if ln.strip()), "")
        if 2 <= len(first_line) <= 72 and not first_line.lower().startswith("subject:"):
            title = first_line

    if not text:
        raise Invalid("That Google Doc appears to be empty.")
    return title or f"Google Doc ({doc_id[:8]})", text


def _extract_docx_text(raw_bytes: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
            xml_bytes = zf.read("word/document.xml")
    except (zipfile.BadZipFile, KeyError) as exc:
        raise Invalid("Could not read that .docx file. Make sure it is a valid Word / Google Docs .docx export.") from exc
    root = ET.fromstring(xml_bytes)
    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    paragraphs = []
    for p in root.iter(ns + "p"):
        parts = []
        for elem in p.iter():
            if elem.tag == ns + "t" and elem.text:
                parts.append(elem.text)
            elif elem.tag == ns + "tab":
                parts.append("\t")
            elif elem.tag == ns + "br":
                parts.append("\n")
        paragraphs.append("".join(parts))
    return _clean_text("\n".join(paragraphs))


def _extract_pdf_text(raw_bytes: bytes) -> str:
    # 1) Try pypdf / PyPDF2 if installed
    for mod_name in ("pypdf", "PyPDF2"):
        try:
            mod = __import__(mod_name)
            reader = mod.PdfReader(io.BytesIO(raw_bytes))
            pages = [(page.extract_text() or "") for page in reader.pages]
            text = _clean_text("\n\n".join(pages))
            if text:
                return text
        except Exception:
            pass
    # 2) Try pdftotext CLI if present
    if shutil.which("pdftotext"):
        try:
            with tempfile.NamedTemporaryFile(suffix=".pdf") as tmp:
                tmp.write(raw_bytes)
                tmp.flush()
                proc = subprocess.run(["pdftotext", tmp.name, "-"], capture_output=True, timeout=10, check=False)
                if proc.returncode == 0:
                    text = _clean_text(proc.stdout.decode("utf-8", errors="replace"))
                    if text:
                        return text
        except Exception:
            pass
    # 3) Lightweight fallback for uncompressed text PDFs
    chunks = re.findall(rb"\(([^()\\]{3,240})\)", raw_bytes)
    if chunks:
        guessed = " ".join(c.decode("latin-1", errors="ignore") for c in chunks)
        guessed = re.sub(r"\s{2,}", " ", guessed).strip()
        if len(guessed) >= 25:
            return _clean_text(guessed)
    raise Invalid(
        "Could not extract text from that PDF (it may be scanned or compressed). "
        "Export your template doc as .docx or .txt, or attach the Google Doc link directly."
    )


def extract_file_text(filename: str, raw_bytes: bytes, mime_type: str = "") -> str:
    if not raw_bytes:
        raise Invalid("Uploaded file is empty.")
    if len(raw_bytes) > MAX_UPLOAD_BYTES:
        raise Invalid("File is too large (max 10 MB).")
    ext = ("." + filename.rsplit(".", 1)[-1].lower()) if "." in (filename or "") else ""
    mime = (mime_type or "").lower()
    if ext == ".docx" or "wordprocessingml" in mime:
        text = _extract_docx_text(raw_bytes)
    elif ext == ".pdf" or mime == "application/pdf":
        text = _extract_pdf_text(raw_bytes)
    elif ext in (".html", ".htm") or "text/html" in mime:
        parser = _HTMLTextExtractor()
        parser.feed(raw_bytes.decode("utf-8", errors="replace"))
        text = _clean_text(parser.get_text())
    elif ext in (".txt", ".md", ".markdown", ".csv", ".json", "") or mime.startswith("text/"):
        try:
            text = _clean_text(raw_bytes.decode("utf-8"))
        except UnicodeDecodeError:
            text = _clean_text(raw_bytes.decode("latin-1", errors="replace"))
    else:
        raise Invalid("Supported attachment types: Google Docs links, .docx, .txt, .md, .html, .csv, or .pdf.")
    if not text:
        raise Invalid("No readable text was found in that file.")
    return text


def normalize_placeholders(text: str, allowed_tokens: set[str] | frozenset[str]) -> str:
    """Convert common agency merge-tag syntax ([First Name], {{company}}, <City>) into CRM {tokens}."""
    if not text:
        return ""
    allowed = set(allowed_tokens)

    def _map_name(raw_name: str, original: str, keep_if_unknown: bool) -> str:
        key = re.sub(r"\s+", " ", raw_name.strip().lower())
        if "|" in key:
            # Preserve spintax like {Hi|Hey|Hello}
            return original
        mapped = MERGE_TAG_ALIASES.get(key) or MERGE_TAG_ALIASES.get(key.replace("-", "_").replace(" ", "_"))
        if mapped and mapped in allowed:
            return "{" + mapped + "}"
        if key in allowed:
            return "{" + key + "}"
        return original if keep_if_unknown else raw_name.strip()

    # 1) Double-curly {{ ... }}
    out = re.sub(r"\{\{\s*([^{}]{1,48})\s*\}\}", lambda m: _map_name(m.group(1), m.group(0), False), text)
    # 2) Square brackets [First Name] / [Company Name]
    out = re.sub(r"\[\s*([^\[\]\n]{2,40})\s*\]", lambda m: _map_name(m.group(1), m.group(0), True), out)
    # 3) Angle brackets <First Name>
    out = re.sub(r"<\s*([A-Za-z][A-Za-z0-9 _-]{1,36})\s*>", lambda m: _map_name(m.group(1), m.group(0), True), out)
    # 4) Single curly {First Name} or unsupported {foo} -> normalize or strip braces so validator passes
    def _clean_curly(m):
        inner = m.group(1)
        if "|" in inner:
            return m.group(0)
        return _map_name(inner, m.group(0), False)

    out = re.sub(r"\{([^{}\n]{1,48})\}", _clean_curly, out)
    return out


def _tokens_of(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+", (text or "").lower())
    out = set()
    for w in words:
        if len(w) <= 1 or w in STOPWORDS:
            continue
        out.add(w)
        if len(w) > 4 and w.endswith("ies"):
            out.add(w[:-3] + "y")
        elif len(w) > 4 and w.endswith("es"):
            out.add(w[:-2])
        elif len(w) > 3 and w.endswith("s"):
            out.add(w[:-1])
    return out


def _infer_niche_slug(label: str, extra_keywords: dict[str, tuple[str, ...]] | None = None) -> str:
    low = (label or "").lower()
    merged = {**EXTRA_NICHE_SYNONYMS, **(extra_keywords or {})}
    best_slug = ""
    best_score = 0
    label_toks = _tokens_of(low)
    for slug, kw_list in merged.items():
        score = 0
        for kw in kw_list:
            kw_low = kw.lower()
            if kw_low in low:
                score += 3 + len(kw_low.split())
            elif _tokens_of(kw_low) and _tokens_of(kw_low).issubset(label_toks):
                score += 2
        if score > best_score:
            best_score = score
            best_slug = slug
    return best_slug


_HEADING_PREFIX_RE = re.compile(
    r"^(?:#{1,4}\s*|(?:niche|industry|vertical|category|template(?:\s*\d+)?|segment)\s*[:\-–—]\s*|\d{1,2}[.)]\s+|[-=]{2,}\s*)",
    re.IGNORECASE,
)
_SUBJECT_RE = re.compile(
    r"^(?:(?:email\s*1|initial\s+email|variant\s*a|option\s*a)?\s*[-–—:]?\s*)?subject(?:\s+line)?(?:\s*a)?\s*[:\-–—]\s*(.+)$",
    re.IGNORECASE,
)
_SUBJECT_B_RE = re.compile(
    r"^(?:variant\s*b|option\s*b|b\s+version|alt(?:ernate)?)\s*[-–—:]?\s*subject(?:\s+line)?\s*[:\-–—]\s*(.+)$|^subject(?:\s+line)?\s*b\s*[:\-–—]\s*(.+)$",
    re.IGNORECASE,
)
_VARIANT_B_HDR_RE = re.compile(r"^(?:#{1,4}\s*)?(?:variant\s*b|option\s*b|a/b\s+variant\s*b|email\s*1b)\b[:\-–—\s]*$", re.IGNORECASE)
_FOLLOWUP_HDR_RE = re.compile(
    r"^(?:#{1,4}\s*)?(?:follow[\s-]*up\s*#?\s*\d*|email\s*#?\s*[2-6]|step\s*#?\s*[2-6]|bump\s*#?\s*\d*)\b.*$",
    re.IGNORECASE,
)
_BODY_LABEL_RE = re.compile(r"^(?:body|message|copy|email\s+body)\s*[:\-–—]\s*(.*)$", re.IGNORECASE)
_DIVIDER_RE = re.compile(r"^\s*[-_=*]{3,}\s*$")


def _clean_heading(line: str) -> str:
    s = line.strip()
    s = _HEADING_PREFIX_RE.sub("", s)
    s = re.sub(r"\s*[-=]{2,}\s*$", "", s)
    s = s.strip("*_:#-–— \t")
    s = re.sub(r"\s*\((?:cold\s+)?email(?:\s+template)?s?\)\s*$", "", s, flags=re.IGNORECASE)
    s = re.sub(r"\s+(?:cold\s+)?email\s+templates?$", "", s, flags=re.IGNORECASE)
    s = re.sub(r"\s+templates?$", "", s, flags=re.IGNORECASE)
    return s.strip()[:80]


def _is_candidate_niche_heading(lines: list[str], idx: int) -> bool:
    line = lines[idx].strip()
    if not line or len(line) > 90:
        return False
    if _SUBJECT_RE.match(line) or _SUBJECT_B_RE.match(line) or _BODY_LABEL_RE.match(line):
        return False
    if _FOLLOWUP_HDR_RE.match(line) or _VARIANT_B_HDR_RE.match(line) or _DIVIDER_RE.match(line):
        return False
    if re.match(r"^(?:hi|hey|hello|dear|thanks|best|cheers|regards|sincerely)\b", line, re.IGNORECASE):
        return False
    # Strong heading signals: markdown #, "Niche:", "Industry:", numbered "1. Dentists", ALL CAPS, or line right before Subject:
    explicit = bool(
        re.match(r"^#{1,4}\s+\S", line)
        or re.match(r"^(?:niche|industry|vertical|category|template(?:\s*\d+)?|segment)\s*[:\-–—]", line, re.IGNORECASE)
        or re.match(r"^\d{1,2}[.)]\s+[A-Za-z]", line)
        or (line.isupper() and 3 <= len(line) <= 60 and not line.endswith("."))
    )
    # Check if a Subject: line appears within the next 4 non-empty lines
    has_soon_subject = False
    seen = 0
    for j in range(idx + 1, min(len(lines), idx + 8)):
        nxt = lines[j].strip()
        if not nxt or _DIVIDER_RE.match(nxt):
            continue
        seen += 1
        if _SUBJECT_RE.match(nxt):
            has_soon_subject = True
            break
        if seen >= 3:
            break
    if explicit and has_soon_subject:
        return True
    if explicit and len(line) <= 65 and not line.endswith((".", "?", "!")):
        # Could be a heading followed by blank line + email body or Subject later
        for j in range(idx + 1, min(len(lines), idx + 12)):
            if _SUBJECT_RE.match(lines[j].strip()):
                return True
    # Plain short title line immediately preceding Subject: (separated by optional blank line)
    if has_soon_subject and len(line) <= 60 and not line.endswith((".", "?", "!", ",")):
        prev_blank = idx == 0 or not lines[idx - 1].strip() or bool(_DIVIDER_RE.match(lines[idx - 1]))
        if prev_blank:
            return True
    return False


def parse_niche_templates(text: str, allowed_tokens: set[str] | frozenset[str] | None = None,
                          niche_keywords: dict[str, tuple[str, ...]] | None = None) -> list[dict]:
    """Parse structured per-niche email templates (with optional Variant B and follow-ups) from raw doc text."""
    if not text:
        return []
    allowed = set(allowed_tokens) if allowed_tokens else set(MERGE_TAG_ALIASES.values())
    lines = text.splitlines()

    # Split into niche sections
    sections: list[tuple[str, list[str]]] = []
    cur_heading = ""
    cur_lines: list[str] = []
    for i, raw_line in enumerate(lines):
        if _is_candidate_niche_heading(lines, i):
            if cur_lines:
                sections.append((cur_heading, cur_lines))
            cur_heading = _clean_heading(raw_line)
            cur_lines = []
        else:
            cur_lines.append(raw_line)
    if cur_lines:
        sections.append((cur_heading, cur_lines))

    # If no headings were detected but there is a Subject:, treat whole doc as a single "General" template
    templates = []
    for heading, sec_lines in sections:
        parsed = _parse_section_emails(heading or "General", sec_lines, allowed, niche_keywords)
        if parsed:
            templates.append(parsed)
    return templates


def _parse_section_emails(heading: str, sec_lines: list[str], allowed: set[str],
                          niche_keywords: dict[str, tuple[str, ...]] | None = None) -> dict | None:
    mode = "primary"  # primary | variant_b | followup
    subject = ""
    body_lines: list[str] = []
    subject_b = ""
    body_b_lines: list[str] = []
    followups: list[dict] = []
    cur_fu: dict | None = None

    def _flush_fu():
        nonlocal cur_fu
        if cur_fu is not None:
            fu_body = "\n".join(cur_fu["body_lines"]).strip()
            fu_sub = cur_fu["subject"].strip()
            if fu_sub or fu_body:
                followups.append({
                    "subject": normalize_placeholders(fu_sub or f"Re: {subject}", allowed)[:130],
                    "body": normalize_placeholders(fu_body, allowed)[:12000],
                    "hours": cur_fu["hours"],
                })
            cur_fu = None

    for raw in sec_lines:
        stripped = raw.strip()
        if _DIVIDER_RE.match(stripped):
            continue

        # Variant B header or inline Subject B
        m_sb = _SUBJECT_B_RE.match(stripped)
        if m_sb:
            _flush_fu()
            mode = "variant_b"
            subject_b = (m_sb.group(1) or m_sb.group(2) or "").strip()
            continue
        if _VARIANT_B_HDR_RE.match(stripped):
            _flush_fu()
            mode = "variant_b"
            continue

        # Follow-up header
        if _FOLLOWUP_HDR_RE.match(stripped) and (subject or body_lines):
            _flush_fu()
            mode = "followup"
            day_match = re.search(r"(\d+)\s*days?", stripped, re.IGNORECASE)
            hours = int(day_match.group(1)) * 24 if day_match else (len(followups) + 1) * 72
            cur_fu = {"subject": "", "body_lines": [], "hours": max(24, min(hours, 1440))}
            continue

        # Subject line
        m_sub = _SUBJECT_RE.match(stripped)
        if m_sub:
            val = m_sub.group(1).strip()
            if mode == "variant_b":
                subject_b = val
            elif mode == "followup" and cur_fu is not None:
                cur_fu["subject"] = val
            else:
                if subject and body_lines:
                    # A second Subject: inside same niche without Follow-up header -> treat as follow-up
                    _flush_fu()
                    mode = "followup"
                    cur_fu = {"subject": val, "body_lines": [], "hours": (len(followups) + 1) * 72}
                else:
                    subject = val
            continue

        # Body label
        m_body = _BODY_LABEL_RE.match(stripped)
        if m_body:
            rest = m_body.group(1).strip()
            if rest:
                if mode == "variant_b":
                    body_b_lines.append(rest)
                elif mode == "followup" and cur_fu is not None:
                    cur_fu["body_lines"].append(rest)
                else:
                    body_lines.append(rest)
            continue

        # Regular content line
        if mode == "variant_b":
            if subject_b or body_b_lines or stripped:
                body_b_lines.append(raw.rstrip())
        elif mode == "followup" and cur_fu is not None:
            if cur_fu["subject"] or cur_fu["body_lines"] or stripped:
                cur_fu["body_lines"].append(raw.rstrip())
        else:
            if subject or body_lines or stripped:
                body_lines.append(raw.rstrip())

    _flush_fu()

    clean_sub = normalize_placeholders(subject.strip(), allowed)[:130]
    clean_body = normalize_placeholders("\n".join(body_lines).strip(), allowed)[:12000]
    if not clean_sub or not clean_body:
        return None

    clean_sub_b = normalize_placeholders(subject_b.strip(), allowed)[:130]
    clean_body_b = normalize_placeholders("\n".join(body_b_lines).strip(), allowed)[:12000]
    slug = _infer_niche_slug(heading, niche_keywords)

    return {
        "niche": heading,
        "niche_slug": slug,
        "keywords": sorted(_tokens_of(heading)),
        "subject": clean_sub,
        "body": clean_body,
        "subject_b": clean_sub_b,
        "body_b": clean_body_b,
        "followups": followups[:5],
    }


def _score_template_against_signal(tpl: dict, signal_slug: str, signal_text: str) -> int:
    score = 0
    tpl_slug = tpl.get("niche_slug") or ""
    tpl_niche = (tpl.get("niche") or "").lower()
    sig_low = (signal_text or "").lower()

    if signal_slug and tpl_slug and signal_slug == tpl_slug:
        score += 20
    if tpl_niche and tpl_niche != "general":
        if tpl_niche in sig_low:
            score += 18
        sig_toks = _tokens_of(sig_low)
        tpl_toks = set(tpl.get("keywords") or _tokens_of(tpl_niche))
        overlap = sig_toks & tpl_toks
        if overlap:
            score += 6 * len(overlap)
            if tpl_toks and overlap == tpl_toks:
                score += 8
    return score


def match_niche_template(
    prompt: str,
    criteria: dict | None,
    preview: dict | None,
    attachments: list[dict],
    niche_keywords: dict[str, tuple[str, ...]] | None = None,
) -> dict:
    """Classify target niche(s) from prompt + criteria + pulled leads and match against attached templates."""
    all_templates: list[dict] = []
    for att in attachments:
        if not att.get("enabled", True):
            continue
        for tpl in (att.get("templates") or []):
            all_templates.append({
                **tpl,
                "attachment_id": att["id"],
                "attachment_name": att["name"],
            })

    # 1) Gather target niche signals from explicit criteria, prompt text, and pulled prospect samples
    target_signals: list[dict] = []
    seen_slugs: set[str] = set()

    filters = (criteria or {}).get("filters") or {}
    for slug in (filters.get("niche") or []) + (filters.get("sub_niche") or []):
        label = slug.replace("-", " ").title()
        if slug not in seen_slugs:
            seen_slugs.add(slug)
            target_signals.append({"slug": slug, "label": label, "source": "filter", "weight": 3, "count": 0})

    # Check prompt against both CRM niche keywords and attached template headings
    prompt_low = (prompt or "").lower()
    merged_kw = {**EXTRA_NICHE_SYNONYMS, **(niche_keywords or {})}
    for slug, kw_list in merged_kw.items():
        if any(re.search(rf"(?<![a-z0-9]){re.escape(kw.lower())}(?![a-z0-9])", prompt_low) for kw in kw_list):
            if slug not in seen_slugs:
                seen_slugs.add(slug)
                target_signals.append({"slug": slug, "label": slug.replace("-", " ").title(), "source": "prompt", "weight": 3, "count": 0})

    # Also detect custom niche names directly from attached template headings mentioned in prompt
    for tpl in all_templates:
        niche_lbl = (tpl.get("niche") or "").strip()
        if not niche_lbl or niche_lbl.lower() == "general":
            continue
        if _score_template_against_signal(tpl, "", prompt_low) >= 6:
            slug = tpl.get("niche_slug") or re.sub(r"[^a-z0-9]+", "-", niche_lbl.lower()).strip("-")
            if slug and slug not in seen_slugs:
                seen_slugs.add(slug)
                target_signals.append({"slug": slug, "label": niche_lbl, "source": "prompt", "weight": 3, "count": 0})

    # Detect common non-CRM niche words explicitly requested in the prompt (e.g. "roofing", "hvac", "solar")
    for slug, phrases in COMMON_NICHE_PHRASES:
        if any(re.search(rf"(?<![a-z0-9]){re.escape(p)}(?![a-z0-9])", prompt_low) for p in phrases):
            if slug not in seen_slugs:
                seen_slugs.add(slug)
                target_signals.append({
                    "slug": slug,
                    "label": slug.replace("-", " ").title(),
                    "source": "prompt",
                    "weight": 3,
                    "count": 0,
                })

    has_explicit_niche = bool(target_signals)

    # Check pulled prospect samples from audience preview
    sample_counts: dict[str, dict] = {}
    for sample in (preview or {}).get("samples") or []:
        raw_niche = (sample.get("niche") or sample.get("sub_niche") or "").strip()
        if not raw_niche:
            continue
        slug = _infer_niche_slug(raw_niche, niche_keywords) or re.sub(r"[^a-z0-9]+", "-", raw_niche.lower()).strip("-")
        entry = sample_counts.setdefault(slug, {"slug": slug, "label": raw_niche, "count": 0})
        entry["count"] += 1

    for entry in sorted(sample_counts.values(), key=lambda x: -x["count"]):
        if entry["slug"] in seen_slugs:
            for sig in target_signals:
                if sig["slug"] == entry["slug"]:
                    sig["count"] = entry["count"]
                    if entry["label"]:
                        sig["label"] = entry["label"]
        elif not has_explicit_niche:
            # Only let pulled prospect samples choose the target niche when the prompt/filter
            # did not already specify an explicit niche (prevents unrelated leads in a state pull
            # from hijacking an explicit niche request like "roofing leads in Oklahoma").
            seen_slugs.add(entry["slug"])
            target_signals.append({
                "slug": entry["slug"],
                "label": entry["label"],
                "source": "prospects",
                "weight": 2,
                "count": entry["count"],
            })

    # Build niche breakdown and score templates
    niche_breakdown = []
    best_match = None
    best_score = 0
    matched_signal_label = ""

    for sig in target_signals:
        sig_best = None
        sig_best_score = 0
        for tpl in all_templates:
            sc = _score_template_against_signal(tpl, sig["slug"], sig["label"] + " " + prompt_low)
            if sc > sig_best_score:
                sig_best_score = sc
                sig_best = tpl
        is_hit = sig_best is not None and sig_best_score >= 6
        niche_breakdown.append({
            "niche": sig["label"],
            "slug": sig["slug"],
            "source": sig["source"],
            "sample_count": sig["count"],
            "matched": is_hit,
            "attachment_id": sig_best["attachment_id"] if is_hit else None,
            "attachment_name": sig_best["attachment_name"] if is_hit else "",
            "template_niche": sig_best["niche"] if is_hit else "",
        })
        weighted = sig_best_score * sig["weight"] + sig["count"]
        if is_hit and weighted > best_score:
            best_score = weighted
            best_match = sig_best
            matched_signal_label = sig["label"]

    # If user has only 1 "General" template attached and no specific niche conflicted, allow fallback only when no niche was detected
    if not best_match and not target_signals and len(all_templates) == 1 and (all_templates[0].get("niche") or "").lower() == "general":
        best_match = all_templates[0]
        matched_signal_label = "General"

    return {
        "matched": best_match is not None,
        "template": best_match,
        "matched_niche": (best_match["niche"] if best_match else ""),
        "detected_niche": matched_signal_label or (target_signals[0]["label"] if target_signals else ""),
        "detected_niches": [s["label"] for s in target_signals],
        "niche_breakdown": niche_breakdown,
        "available_templates": [
            {
                "attachment_id": t["attachment_id"],
                "attachment_name": t["attachment_name"],
                "niche": t["niche"],
                "niche_slug": t.get("niche_slug") or "",
                "subject": t["subject"],
                "body": t["body"],
                "subject_b": t.get("subject_b") or "",
                "body_b": t.get("body_b") or "",
                "followups": t.get("followups") or [],
            }
            for t in all_templates
        ],
    }


def format_attachment_row(row) -> dict:
    try:
        templates = json.loads(row["templates_json"] or "[]")
    except Exception:
        templates = []
    return {
        "id": int(row["id"]),
        "name": row["name"],
        "source_type": row["source_type"],
        "source_url": row["source_url"] or "",
        "mime_type": row["mime_type"] or "text/plain",
        "enabled": bool(row["enabled"]),
        "char_count": len(row["extracted_text"] or ""),
        "detected_niches": [t["niche"] for t in templates if t.get("niche")],
        "template_count": len(templates),
        "templates": templates,
        "preview": (row["extracted_text"] or "")[:280],
        "created": int(row["created"]),
        "updated": int(row["updated"]),
    }
