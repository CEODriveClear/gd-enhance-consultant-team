"""People Search adapters. The live adapter uses the documented API v2 only."""
import hashlib
import json
import re
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Protocol
from itertools import islice
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .filters import TAXONOMY


SUPERSEARCH = "/supersearch-enrichment"
PREVIEW_LIMIT = 50
TOTAL_CAP = 1_000_000
PUBLIC_FIELDS = ("firstName", "lastName", "fullName", "jobTitle", "location", "linkedIn",
                 "companyName", "companyLogo", "companyId")


class ProviderError(Exception):
    def __init__(self, status, message, retry_after=None, detail=None):
        super().__init__(message)
        self.status, self.retry_after, self.detail = status, retry_after, detail


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def retry_seconds(header):
    if header and header.isdecimal():
        return min(int(header), 3600)
    if header:
        try:
            return min(3600, max(0, int((parsedate_to_datetime(header) -
                                          datetime.now(timezone.utc)).total_seconds() + 1)))
        except (ValueError, TypeError, OverflowError):
            pass
    return 30


def request_json(url, headers, body=None):
    request = Request(url, data=json.dumps(body).encode() if body is not None else None,
                      headers={"Accept": "application/json", "Content-Type": "application/json", **headers})
    try:
        with build_opener(NoRedirect()).open(request, timeout=12) as response:
            return json.loads(response.read(5_000_000))
    except HTTPError as error:
        status = error.code
        if status == 400:
            detail = {}
            try:
                value = json.loads(error.read(8192))
                for key in ("field", "size", "limit", "unit"):
                    if type(value.get(key)) in (str, int):
                        detail[key] = value[key]
            except (ValueError, AttributeError):
                pass
            field = detail.get("field")
            raise ProviderError(400, f"The provider rejected {field or 'the request'}.", detail=detail) from None
        if status == 429:
            raise ProviderError(429, "The search provider is busy. Try again shortly.",
                                retry_seconds(error.headers.get("Retry-After"))) from None
        messages = {401: "Check the provider API key and scopes.",
                    402: "The provider requires credits or an active plan.",
                    403: "The provider denied access. Check the API key scopes."}
        raise ProviderError(403 if status == 401 else status if status in messages else 502,
                            messages.get(status, "The search provider could not complete the request.")) from None
    except (OSError, URLError, ValueError):
        raise ProviderError(502, "The search provider did not return a usable response.") from None


class LeadSearchProvider(Protocol):
    def preview(self, filters: dict, options: dict) -> dict: ...
    def count(self, filters: dict, options: dict) -> int: ...
    def start_import(self, request: dict) -> dict: ...
    def get_import_status(self, job: dict, request: dict) -> dict: ...
    def capabilities(self) -> dict: ...


class EmailFinderProvider(Protocol):
    id: str
    price_per_hit: float

    def find(self, record: dict) -> dict: ...


def preview_row(row):
    identity = ("jobTitle", "location", "companyId") if row.get("identityHidden") else PUBLIC_FIELDS[:6]
    raw = [row.get(field) for field in identity]
    result = {key: str(row.get(key) or "")[:400] for key in PUBLIC_FIELDS}
    result["id"] = str(row.get("id") or hashlib.sha256(json.dumps(raw).encode()).hexdigest()[:32])
    result["isOwned"] = row.get("isOwned") is True
    result["identityHidden"] = row.get("identityHidden") is True
    if result["identityHidden"]:
        for key in ("firstName", "lastName", "fullName", "linkedIn"):
            result[key] = ""
    return result


def result_preview(rows, total, redacted=0):
    return {"total": min(total, TOTAL_CAP), "capped": total >= TOTAL_CAP, "redacted": redacted,
            "leads": [preview_row(row) for row in rows[:PREVIEW_LIMIT]]}


class InstantlyProvider:
    def __init__(self, key, transport=request_json):
        self.key, self.transport = key, transport
        self.retry_at = 0

    def call(self, path, payload=None):
        if not self.key:
            raise ProviderError(503, "Add INSTANTLY_API_KEY to enable live People Search.")
        wait = self.retry_at - time.monotonic()
        if wait > 0:
            raise ProviderError(429, "The provider asked us to wait.", int(wait) + 1)
        try:
            return self.transport("https://api.instantly.ai/api/v2" + path,
                                  {"Authorization": "Bearer " + self.key}, payload)
        except ProviderError as error:
            if error.retry_after is not None:
                self.retry_at = max(self.retry_at, time.monotonic() + error.retry_after)
            raise

    def payload(self, filters, options):
        filters = dict(filters)
        if "keyword_filter" in filters:
            filters["keyword_filter"] = {key: ", ".join(value) if isinstance(value, list) else value
                                         for key, value in filters["keyword_filter"].items()}
        if "locations" in filters:
            filters["locations"] = {key: [
                {k: v for k, v in place.items() if k in (("place_id", "label") if "place_id" in place
                                                       else ("city", "state", "country"))}
                for place in places] for key, places in filters["locations"].items()}
        if "jobListing" in filters:
            jobs = filters.pop("jobListing")
            if jobs.get("exclude"):
                raise ProviderError(400, "The live provider only supports including job listings.")
            filters["jobListing"] = jobs["include"]
        if any(options.get(key) for key in QUALITY):
            raise ProviderError(400, "The public provider API does not support lead quality filters.")
        return {"search_filters": filters, **{key: bool(options.get(key)) for key in
                ("skip_owned_leads", "show_one_lead_per_company")}}

    def preview(self, filters, options):
        response = self.call(SUPERSEARCH + "/preview-leads-from-supersearch", self.payload(filters, options))
        return result_preview(response["leads"], response["number_of_leads"],
                              response.get("number_of_redacted_results", 0))

    def count(self, filters, options):
        return self.call(SUPERSEARCH + "/count-leads-from-supersearch",
                         self.payload(filters, options))["number_of_leads"]

    def start_import(self, request):
        if request["selected"]:
            raise ProviderError(400, "The live provider supports importing by search and count.")
        payload = self.payload(request["filters"], request["options"])
        payload["search_filters"].update({k: payload.pop(k) for k in
                                         ("skip_owned_leads", "show_one_lead_per_company")})
        ai = request.get("ai")
        ai_payload = {ai["name"]: {"output_column": ai["name"], "input_columns": ai["inputs"],
                   "prompt": ai["prompt"], "model_version": ai["model"], "overwrite": ai["overwrite"],
                   "use_instantly_account": True}} if ai else None
        response = self.call(SUPERSEARCH + "/enrich-leads-from-supersearch", {
            **payload, "limit": request["count"], "search_name": request["name"],
            "list_name": request["remote_name"], "work_email_enrichment": request["email"],
            "fully_enriched_profile": request["profile"], "skip_rows_without_email": request["email"],
            **({"custom_flow": request["flow"]} if request["email"] and request["flow"] else {}),
            **({"ai_enrichment": ai_payload} if ai_payload else {}),
        })
        return {"providerJobId": response.get("background_job_id"), "listRef": response["resource_id"]}

    def get_import_status(self, job, request):
        if job["providerJobId"] and not job.get("cursor"):
            result = self.call("/background-jobs/" + quote(job["providerJobId"], safe=""))
            status = result["status"]
            if status in {"failed", "paused", "cancelled"}:
                return {"status": "failed", "error": "Check the provider's background job for details."}
            if status != "success":
                return {"status": "running", "progress": result.get("progress", 0)}
        remaining = request["count"] - job.get("checked", 0)
        cursor = job.get("cursor")
        payload = {"list_id": job["listRef"], "limit": min(100, remaining)}
        if cursor:
            payload["starting_after"] = cursor
        response = self.call("/leads/list", payload)
        return {"status": "complete", "cursor": response.get("next_starting_after"),
                "rows": [self.import_row(item) for item in response["items"]]}

    @staticmethod
    def import_row(item):
        payload = item.get("payload") or {}
        profile = {**payload, "headcount": payload.get("headcount") or payload.get("employeeCount"),
                   "industry": payload.get("industry"), "department": payload.get("department"),
                   "description": payload.get("description") or payload.get("companyDescription"),
                   "contactDescription": payload.get("contactDescription")}
        return {"id": item.get("id"), "fullName": " ".join(filter(None, (
                    item.get("first_name"), item.get("last_name")))),
                "companyName": item.get("company_name"), "jobTitle": payload.get("jobTitle") or payload.get("title"),
                "linkedIn": payload.get("linkedIn") or payload.get("linkedin"),
                "location": payload.get("location"), "domain": item.get("website"),
                "email": item.get("email"), "profile": profile,
                "verified": item.get("verification_status") == "verified" or
                            payload.get("email_verification") == "verified"}

    def capabilities(self):
        return {"mode": "instantly", "selection": False, "quality": False,
                "listing_exclusions": False}


QUALITY = ("skip_overcontacted", "never_been_emailed", "has_replied_to_cold_email")
FIRST = ("Avery", "Sofia", "Miles", "Jordan", "Emilia", "Morgan", "Riley", "Noah", "Iris", "Elliot")
LAST = ("Valen", "Rook", "Wilton", "Ashby", "Hartwell", "Merrick", "Vale", "Rowan", "Bramley", "Keene")
# Repeating profiles per company intentionally exercise deduplication and targeting.
COHORTS = (
    ("Juniper", "Software", "Marketing Director", "Director", "Marketing", "Software & Internet",
     "Computer Software", "software_saas", "b2b", "Austin, Texas, United States", 85, "$1 - 10M",
     "growth demand generation", "Marketing Analyst", "HubSpot", "hires", "series_a"),
    ("Harbor", "Advisory", "Managing Partner", "Partner", "Operations", "Business Services",
     "Law Practice", "consulting", "b2b", "Seattle, Washington, United States", 22, "$0 - 1M",
     "legal compliance", "Paralegal", "Salesforce", "partners_with", "seed"),
    ("Skyline", "Dental", "Practice Owner", "Owner", "Operations", "Healthcare, Pharmaceuticals, & Biotech",
     "Medical Practice", "consulting", "b2c", "Dallas, Texas, United States", 14, "$0 - 1M",
     "dentist dental clinic", "Dental Assistant", "Dentrix", "opens_new_location", "angel"),
    ("Northwind", "Systems", "VP of Engineering", "VP-Level", "Engineering", "Software & Internet",
     "Information Technology and Services", "it_services", "b2b", "Toronto, Ontario, Canada", 280, "$10 - 50M",
     "cloud security", "Software Engineer", "React", "launches", "series_b"),
    ("Meadow", "Creative", "Founder", "Owner", "Sales", "Business Services",
     "Marketing and Advertising", "agency", "b2b", "Boston, Massachusetts, United States", 42, "$1 - 10M",
     "advertising creative", "Account Manager", "Salesforce", "expands_offices_to", "pre_seed"),
)


def mock_rows():
    for i in range(250):
        (brand, sector, job, level, department, industry, subindustry, business, customer,
         location, size, revenue, words, open_role, tech, news, funding) = COHORTS[i % len(COHORTS)]
        company = f"{brand} {sector} {i // 10 + 1:02}"
        domain = f"{brand.lower()}{sector.lower()}{i // 10 + 1:02}.example"
        first, last = FIRST[(i // 3) % 10], LAST[(i // 7) % 10]
        yield {"id": str(i + 1), "firstName": first, "lastName": last, "fullName": f"{first} {last}",
               "jobTitle": job, "location": location, "hq": COHORTS[(i + 5 * (i % 2) + i % 2) % 5][9],
               "linkedIn": "", "companyName": company, "companyId": domain, "domain": domain,
               "level": level, "department": department, "industry": industry, "subIndustry": subindustry,
               "businessType": business, "customerType": customer, "size": size, "revenue": revenue,
               "keyword_filter": words, "jobListing": open_role, "technologies": tech, "news": news,
               "funding_type": funding, "signals": ("job_change", "promotion", "website_expansion")[i % 3],
               "signal_age": i % 32 + 1, "website_visitors": i % 3 == 1,
               "identityHidden": i % 29 == 28, "skip_overcontacted": i % 5 != 1,
               "never_been_emailed": i % 4 != 0, "has_replied_to_cold_email": i % 4 == 0}


DEFAULT_FLOW = ("instantly", "findymail", "leadmagic", "icypeas", "prospeo", "wiza", "contactout")


def mock_waterfall(row, flow):
    number = int(row["id"])
    trail = []
    for provider in flow:
        index = TAXONOMY["waterfall_provider_ids"].index(provider)
        hit = number % 7 != 0 and index in {number % 3, (number + 1) % 4}
        trail.append({"provider": provider, "status": "verified" if hit else "not found"})
        if hit:
            local = f"{row['firstName']}.{row['lastName']}.{number}".lower()
            return f"{local}@{row['domain']}", trail, 4 if provider == "instantly" else 8
    return "", trail, 0


MOCK_FIELDS = {"title": "jobTitle", "name": "fullName", "company_name": "companyName", "domains": "domain"}
PRESET_BOUNDS = dict(zip(TAXONOMY["employeeCount_presets"], zip(
    (0, 25, 100, 250, 1_000, 10_000, 50_000, 100_000),
    (25, 100, 250, 1_000, 10_000, 50_000, 100_000, 10_000_000))))


def contains(value, needle, exact=False):
    return value.casefold() == needle.casefold() if exact else needle.casefold() in value.casefold()


def matches(row, filters):
    for key, terms in filters.items():
        if key == "location_mode":
            continue
        if key == "locations":
            location = row["hq"] if filters.get("location_mode") == "company" else row["location"]
            def located(place):
                return all(contains(location, text) for text in ([place["label"]] if "label" in place else
                           [place[k] for k in ("city", "state", "country") if k in place]))
            if ((terms.get("include") and not any(map(located, terms["include"]))) or
                    any(map(located, terms.get("exclude", [])))):
                return False
            continue
        if key == "employeeCount":
            def in_range(term):
                lower, upper = (PRESET_BOUNDS[term] if isinstance(term, str)
                                else (term.get("min", 0), term.get("max", 10_000_000)))
                return lower <= row["size"] <= upper
            if not any(map(in_range, terms)):
                return False
            continue
        if key == "signals":
            if not any(row["signals"] == (term if isinstance(term, str) else term["key"]) and
                       row["signal_age"] <= (30 if isinstance(term, str) else term["period_days"]) and
                       (isinstance(term, str) or not term["keywords"] or
                        any(contains(row["keyword_filter"], word) for word in term["keywords"]))
                       for term in terms):
                return False
            continue
        if key == "look_alike":
            industry = re.sub(r"\d+\.example$", "", terms)
            if not row["domain"].startswith(industry):
                return False
            continue
        value = row[MOCK_FIELDS.get(key, key)]
        if key == "website_visitors":
            if not value:
                return False
        elif isinstance(terms, dict):
            exact = key in ("industry", "subIndustry", "businessType", "customerType")
            include = terms.get("include", [])
            check = all if terms.get("include_mode") == "ALL" else any
            if (include and not check(contains(value, term, exact or terms.get("includeMode") == "EXACT")
                                      for term in include) or
                any(contains(value, term, exact or terms.get("excludeMode") == "EXACT")
                    for term in terms.get("exclude", []))):
                return False
        elif not any(contains(value, term, key not in ("name", "technologies")) for term in terms):
            return False
    return True


class MockProvider:
    def rows(self, filters, options):
        companies = set()
        for row in mock_rows():
            owned = row["id"] in options.get("owned", ())
            if row["id"] in options.get("blocked", ()) or (owned and options.get("skip_owned_leads")):
                continue
            if not matches(row, filters) or any(options.get(key) and not row[key] for key in QUALITY):
                continue
            if options.get("show_one_lead_per_company") and row["companyId"] in companies:
                continue
            companies.add(row["companyId"])
            if filters.get("location_mode") == "company":
                row["location"] = row["hq"]
            yield {**row, "isOwned": owned, "identityHidden": row["identityHidden"] and not owned}

    def preview(self, filters, options):
        rows = list(self.rows(filters, options))
        return result_preview(rows, len(rows), sum(row["identityHidden"] for row in rows[:PREVIEW_LIMIT]))

    def count(self, filters, options):
        return sum(1 for _ in self.rows(filters, options))

    def capabilities(self):
        return {"mode": "mock", "selection": True, "quality": True, "listing_exclusions": True}

    def start_import(self, request):
        return {"providerJobId": request["job_id"], "listRef": None}

    def get_import_status(self, job, request):
        rows = self.rows(request["filters"], request["options"])
        if request["selected"]:
            rows = (row for row in rows if row["id"] in request["selected"])
        rows = list(islice(rows, request["count"]))
        if request["selected"] and len(rows) != len(request["selected"]):
            raise ProviderError(400, "Some selected profiles are no longer available. Refresh the search.")
        offset = job.get("checked", 0)
        page = rows[offset:offset + 25]
        for row in page:
            row["email"], row["trail"], row["email_cost"] = (
                mock_waterfall(row, request["flow"]) if request["email"] else ("", [], 0))
            row["verified"] = bool(row["email"])
            row["profile"] = {"headcount": row["size"], "industry": row["industry"],
                              "department": row["department"], "description": row["keyword_filter"]} if request["profile"] else {}
        return {"status": "complete", "rows": page,
                "cursor": str(offset + len(page)) if offset + len(page) < len(rows) else None}
