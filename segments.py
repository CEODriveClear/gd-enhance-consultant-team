"""Shared prospect segmentation fields and queries."""

import re

from geography import region_name

DERIVED_FIELDS = ("niche_slug", "sub_niche", "headcount")
FACETS = {
    "niche": "niche_slug", "sub_niche": "sub_niche", "region": "region", "country": "country",
    "email_verification": "email_verification", "outreach_status": "outreach_status",
    "owner": "owner", "headcount": "headcount",
}
NICHE_LABELS = {
    "dentists-dental-practices": "Dentists & Dental Practices",
    "other-business-owners-executives": "Other Business Owners & Executives",
    "ria-wealth-financial-advisors": "RIA / Wealth & Financial Advisors",
    "medical-practices-clinics": "Medical Practices & Clinics",
    "dental-industry-vendors-tech": "Dental Industry Vendors & Tech",
    "consulting-business-services": "Consulting & Business Services",
    "advisor-industry-service-providers": "Advisor-Industry Service Providers",
    "law-firms-attorneys": "Law Firms & Attorneys",
    "marketing-technology": "Marketing & Technology",
    "education-nonprofit": "Education & Nonprofit",
    "real-estate-energy": "Real Estate & Energy",
    "medtech-healthcare-vendors": "MedTech & Healthcare Vendors",
    "banks-insurance": "Banks & Insurance",
    "health-wellness": "Health & Wellness",
    "veterinary": "Veterinary",
}
COUNTRIES = {"US": "United States", "CA": "Canada"}
DEFAULT_VALUES = {
    "country": ("US", "CA"),
    "owner": ("Josh", "Mark"),
    "email_verification": ("Verified", "Catch All", "Unknown"),
    "outreach_status": ("Not Contacted", "Contacted", "Follow Up", "Replied", "Booked Call", "Not Interested"),
    "headcount": ("0 - 25", "25 - 100", "100 - 250", "250 - 1K", "1K - 10K", "10K - 50K", "> 100K"),
}
PROSPECT_SOURCE = "FROM prospects p LEFT JOIN prospect_profiles pp ON pp.prospect_id=p.id"
MISSING = {"", "n/a", "none", "no data", "no data found", "unassigned"}
NOTE_PART = re.compile(r"(?:^|[;\r\n])\s*(sub-industry|headcount)\s*:\s*([^;\r\n]*)", re.I)


def niche_slug(label):
    return re.sub(r"[\W_]+", "-", label.lower().replace("&", "").replace("/", "")).strip("-")


def derived_fields(niche, notes):
    parts = {key.lower(): value.strip() for key, value in NOTE_PART.findall(notes)}
    sub_niche = parts.get("sub-industry", "")
    headcount = parts.get("headcount", "")
    return {
        "niche_slug": niche_slug(niche),
        "sub_niche": "" if sub_niche.lower() in MISSING else sub_niche,
        "headcount": headcount if re.fullmatch(r"(?:[<>]\s*)?\d+[\d,.]*[kKmM]?(?:\s*[-–]\s*\d+[\d,.]*[kKmM]?)?", headcount) else "",
    }


def backfill(db, initialize):
    where = "" if initialize else "WHERE niche!='' AND niche_slug=''"
    rows = db.execute(f"SELECT prospect_id,niche,notes,niche_slug,sub_niche,headcount FROM prospect_profiles {where}")
    values = []
    for row in rows:
        derived = derived_fields(row["niche"], row["notes"])
        if row["niche_slug"]:
            derived["niche_slug"] = row["niche_slug"]
        if any(derived[key] != row[key] for key in DERIVED_FIELDS):
            values.append((*derived.values(), row["prospect_id"]))
    db.executemany("UPDATE prospect_profiles SET niche_slug=?,sub_niche=?,headcount=? WHERE prospect_id=?", values)


def clean_filters(raw, invalid):
    if not isinstance(raw, dict) or raw.keys() - FACETS.keys():
        raise invalid("Choose valid prospect filters.")
    result = {}
    for key, values in raw.items():
        if not isinstance(values, list) or len(values) > 100 or any(
            not isinstance(value, str) or len(value) > 160 for value in values
        ):
            raise invalid("Choose valid values for each prospect filter.")
        labels = {value.strip() for value in values}
        if key == "region" and any(value and (not re.fullmatch(r"(?:US|CA)-[A-Z]{2}", value)
                                              or not region_name(value)) for value in labels):
            raise invalid("Choose valid states or provinces.")
        if labels:
            result[key] = sorted(labels)
    return {key: result[key] for key in FACETS if key in result}


def require_segment(filters, invalid):
    if "niche" not in filters and "region" not in filters:
        raise invalid("Choose at least one niche or state / province.")


def expression(key):
    return f"COALESCE(pp.{FACETS[key]},'')"


def predicates(filters, exclude=None):
    clauses, params = [], []
    for key, values in filters.items():
        if key != exclude:
            placeholders = ",".join("?" for _ in values)
            column = expression(key) if "" in values else f"pp.{FACETS[key]}"
            clauses.append(f"{column} IN ({placeholders})")
            params.extend(values)
    return clauses, params


def where(clauses):
    return " WHERE " + " AND ".join(clauses) if clauses else ""


def option_label(key, value, niche_label=""):
    if not value:
        return "No state" if key == "region" else "Unassigned"
    if key == "region":
        return region_name(value) or value
    if key == "country":
        return COUNTRIES.get(value, value)
    if key == "niche":
        return niche_label or NICHE_LABELS.get(value, value)
    return value


def facet_options(db, clauses, args, filters, keys=FACETS, *, available_only=False):
    import prospect_scale as scale

    accelerated = bool(keys) and not available_only and scale.ready(db)
    options = {}
    for key in keys:
        value = expression(key)
        label = ", MIN(NULLIF(pp.niche,'')) AS label" if key == "niche" else ""
        extra, params = predicates(filters, exclude=key)
        query = f"SELECT {value} AS value, COUNT(*) AS count{label} {PROSPECT_SOURCE}"
        scoped = db.execute(query + where(clauses + extra) + " GROUP BY 1", (*args, *params))
        scope = {row["value"]: dict(row) for row in scoped}
        if available_only:
            labels = {}
        elif accelerated:
            labels = scale.facet_labels(db, key)
        else:
            domain = db.execute(f"SELECT {value} AS value{label} FROM prospect_profiles pp GROUP BY 1")
            labels = {row["value"]: dict(row).get("label") or "" for row in domain}
        options[key] = format_options(key, filters, scope, labels, available_only=available_only)
    return options


def format_options(key, filters, scope, labels, *, available_only=False):
    defaults = () if available_only else (*DEFAULT_VALUES.get(key, ()), "")
    labels.update({value: labels.get(value, "") for value in (*defaults, *filters.get(key, ()), *scope)})
    choices = [
        {"value": value, "label": option_label(key, value, niche_label or scope.get(value, {}).get("label") or ""),
         "count": scope.get(value, {}).get("count", 0)}
        for value, niche_label in labels.items()
    ]
    if key == "region":
        for item in choices:
            item["group"] = COUNTRIES.get(item["value"].split("-", 1)[0], "")
    return sorted(choices, key=lambda item: (not item["value"], item.get("group") == "Canada",
                                                    item["label"].casefold()))


# Engagement segment filters (email tracking).  They are contact-level predicates over ``email_events``
# (human traffic only) and combine with the prospect facets above through the ``contacts`` alias.
ENGAGEMENT_FILTERS = {"opened": "Opened", "clicked": "Clicked", "not_opened": "Did not open"}


def clean_engagement(value, invalid):
    if value in (None, ""):
        return ""
    if value not in ENGAGEMENT_FILTERS:
        raise invalid("Choose a valid engagement filter.")
    return value


def engagement_predicate(value, *, contact="c", since=0):
    """``(sql, params)`` selecting contacts by engagement; ``('', ())`` when ``value`` is empty.

    "Opened" counts a human open or human click (a click implies an open). "Did not open" means the
    contact received at least one tracked email and has no human open or click.  ``since`` limits events to
    those at or after that unix time.
    """
    if not value:
        return "", ()
    if value not in ENGAGEMENT_FILTERS:
        raise ValueError("Unknown engagement filter.")
    human = f"SELECT 1 FROM email_events e WHERE e.contact_id={contact}.id AND e.agent='human' AND e.at>=?"
    if value == "clicked":
        return f"EXISTS ({human} AND e.kind='click')", (int(since),)
    if value == "opened":
        return f"EXISTS ({human})", (int(since),)
    sent = (f"SELECT 1 FROM messages m WHERE m.contact_id={contact}.id AND m.track_ref!='' "
            "AND m.status='accepted' AND m.delivery NOT IN ('failed','bounced','complained','rejected')")
    return f"(EXISTS ({sent}) AND NOT EXISTS ({human}))", (int(since),)
