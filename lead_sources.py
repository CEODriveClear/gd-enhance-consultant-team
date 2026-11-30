"""Configured directory and email-enrichment providers for the CRM."""

import json
from pathlib import Path
import socket
import sqlite3
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from discovery import DiscoveryError, inspect_site, normal_url, site_host
from lead_catalog import LICENSE_URL, PAGE_SIZE, SOURCE, SOURCE_URL, clean, search_catalog

HUNTER_URL = "https://api.hunter.io/v2/"
HUNTER_EXPORT = "https://hunter.io/transparency/content-policy"
SIZES = ("1-10", "11-50", "51-200", "201-500", "501-1000", "1001-5000", "5001-10000", "10001+")
DEPARTMENTS = ("executive", "sales", "marketing", "support", "hr", "it", "finance", "management", "legal", "communication")


class ProviderIssue(ValueError):
    pass


def website(value):
    try:
        return normal_url(value) if value else ""
    except (DiscoveryError, ValueError):
        return ""


def classify(value, catch_all=False, published=False):
    if value == "invalid":
        return "invalid"
    if catch_all or value in ("accept_all", "catch_all"):
        return "catch_all"
    if value == "valid":
        return "verified"
    return "unverified" if published else "unavailable"


class LeadSources:
    def __init__(self, *, live, catalog="", hunter_key=""):
        self.demo = not live
        self.catalog = catalog
        self.hunter_key = hunter_key

    def available(self):
        return {
            "demo": self.demo,
            "local": self.demo or bool(self.catalog and Path(self.catalog).is_file()),
            "hunter": not self.demo and bool(self.hunter_key),
        }

    def hunter(self, endpoint, query=None, data=None):
        if not self.hunter_key:
            raise ProviderIssue("Add HUNTER_API_KEY to use Hunter.")
        query_string = urlencode({**(query or {}), "api_key": self.hunter_key})
        headers = {"Accept": "application/json"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        req = Request(HUNTER_URL + endpoint + "?" + query_string,
                      data=json.dumps(data).encode() if data is not None else None, headers=headers)
        try:
            with urlopen(req, timeout=12) as response:
                if response.status in (202, 222):
                    raise ProviderIssue("Hunter has no completed verification yet.")
                payload = json.loads(response.read(3_000_001))
                if not isinstance(payload, dict):
                    raise ValueError
                return payload
        except HTTPError as exc:
            messages = {
                401: "Hunter rejected its API key.", 403: "The Hunter plan does not allow this request.",
                429: "Hunter rate limit reached. Resume this job after the limit resets.",
            }
            raise ProviderIssue(messages.get(exc.code, f"Hunter returned HTTP {exc.code}.")) from None
        except (socket.timeout, TimeoutError):
            raise ProviderIssue("Hunter timed out. Check the request before retrying.") from None
        except URLError as exc:
            detail = "Hunter timed out." if isinstance(exc.reason, TimeoutError) else "Hunter could not be reached."
            raise ProviderIssue(detail) from None
        except ProviderIssue:
            raise
        except (ValueError, UnicodeError):
            raise ProviderIssue("Hunter returned an unreadable response.") from None

    def discover(self, filters, cursor):
        if self.demo:
            return self.demo_page(filters, cursor)
        if filters["source"] == "hunter":
            return self.headquarters(filters, cursor)
        if not self.available()["local"]:
            raise ProviderIssue("Load an Overture catalog and set LEAD_PLACES_FILE.")
        try:
            rows, more, partial, detail = search_catalog(self.catalog, filters, cursor)
        except (OSError, sqlite3.Error):
            raise ProviderIssue("The Overture catalog could not be read. Load a valid regional extract.") from None
        return [self.local_row(row) for row in rows], more, partial, detail

    def local_row(self, row):
        return {
            "provider_id": "overture:" + row["provider_id"], "name": row["name"], "category": row["category"],
            "location": row["address"] or f"{row['lat']:.4f}, {row['lon']:.4f}", "location_type": "Business location",
            "website": website(row["website"]), "phone": row["phone"], "source": SOURCE, "source_url": SOURCE_URL,
            "attribution": row["attribution"], "license": row["licenses"], "license_url": LICENSE_URL,
            "email": row["email"], "email_status": "unverified" if row["email"] else "unavailable",
            "email_source": SOURCE if row["email"] else "", "email_source_url": SOURCE_URL if row["email"] else "",
        }

    def headquarters(self, filters, cursor):
        # The API's free plan supports the first page. Show when its limit left more results.
        query = f"{filters['niche']} headquartered in {filters['location']}"
        if filters["keywords"]:
            query += " with keywords " + filters["keywords"]
        if filters["size"]:
            query += " with " + filters["size"] + " employees"
        payload = self.hunter("discover", data={"query": query, "limit": PAGE_SIZE})
        raw = payload.get("data") or []
        if not isinstance(raw, list):
            raise ProviderIssue("Hunter returned unexpected company results.")
        rows = []
        for row in raw:
            url = website(clean(row.get("domain"), 300))
            name = clean(row.get("organization") or row.get("company_name"))
            if not url or not name:
                continue
            raw_location = row.get("location")
            location = clean(raw_location) if isinstance(raw_location, str) else ""
            rows.append({
                "provider_id": "hunter:" + site_host(url), "name": name, "category": clean(row.get("industry")),
                "location": location, "location_type": "Headquarters search", "website": url, "phone": "",
                "source": "Hunter Discover", "source_url": "https://hunter.io/discover", "license_url": HUNTER_EXPORT,
                "attribution": "", "license": "Hunter terms",
            })
        total = (payload.get("meta") or {}).get("results")
        partial = (isinstance(total, int) and total > len(raw)) or len(raw) == PAGE_SIZE
        detail = f"Headquarters filter: {filters['location']}. The provider may omit the address."
        if partial:
            detail += f" Showing the first {PAGE_SIZE} matches."
        return rows, False, partial, detail

    @staticmethod
    def demo_page(filters, cursor):
        if filters["location"].casefold() in ("no coverage", "coverage test"):
            return [], False, True, "This location is outside the sample catalog."
        if filters["location"].casefold() == "timeout test":
            raise ProviderIssue("Sample provider timed out. The search can be resumed.")
        names = ("Juniper Trade Co.", "Red Cedar Services", "Ridgeline Works", "Fieldstone Partners",
                 "Cottonwood Group", "Cypress Services", "Porchlight Pros", "Limestone Workshop")
        end = min(cursor + 4, len(names))
        rows = [{
            "provider_id": "sample:" + str(i + 1), "name": names[i], "category": filters["niche"],
            "location": filters["location"], "location_type": "Sample business location",
            "website": f"https://example-business-{i+1}.test" if i != 7 else "",
            "phone": f"+1469555011{i}" if i != 7 else "", "source": "Sample catalog", "source_url": "",
            "attribution": "Synthetic preview records", "license": "", "license_url": "",
        } for i in range(cursor, end)]
        return rows, end < len(names), False, "Synthetic business results."

    def published_email(self, business):
        url = business["website"]
        if not url:
            return {}
        if self.demo:
            number = int(business["provider_id"].split(":")[-1])
            status = {1: "verified", 2: "catch_all", 3: "invalid"}.get(number, "unverified")
            return {
                "email": f"office@example-business-{number}.test", "email_status": status,
                "email_source": "Sample enrichment", "email_source_url": "",
            }
        try:
            results, _ = inspect_site(url, False)
        except (DiscoveryError, OSError):
            return {}
        if not results:
            return {}
        first = results[0]
        return {
            "email": first["email"], "email_status": "unverified", "email_source": "Business website",
            "email_source_url": website(first.get("source") or first.get("source_url")),
        }

    def domain_email(self, business, department=""):
        domain = site_host(business["website"])
        query = {"domain": domain, "limit": 1}
        if department:
            query["department"] = department
        else:
            query["type"] = "generic"
        data = self.hunter("domain-search", query).get("data") or {}
        candidate = next(iter(data.get("emails") or []), None)
        if not candidate or not candidate.get("value"):
            return {}
        ref = next(iter(candidate.get("sources") or []), {})
        url = website(ref.get("uri"))
        return {
            "email": candidate["value"],
            "email_status": classify((candidate.get("verification") or {}).get("status"), data.get("accept_all"), bool(url)),
            "email_source": "Hunter Domain Search", "email_source_url": url,
        }

    def verify_email(self, email, published):
        data = self.hunter("email-verifier", {"email": email}).get("data") or {}
        return classify(data.get("status") or data.get("result"), data.get("accept_all"), published)
