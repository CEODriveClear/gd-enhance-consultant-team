"""Canonical People Search filters and their editable URL representation."""
import json
import re
from pathlib import Path
from urllib.parse import quote, unquote


TAXONOMY = json.loads((Path(__file__).resolve().parents[1] /
                       "docs/leadfinder/filter-taxonomy.json").read_text(encoding="utf-8"))
# Keys are UI state, API state, control type, and optional fixed choices.
FIELDS = (
    ("title", "title", "title", None),
    ("level", "level", "options", "level"),
    ("department", "department", "options", "department"),
    ("location", "locations", "places", None),
    ("industry", "industry", "split", "industry"),
    ("subIndustry", "subIndustry", "split", "subIndustry"),
    ("businessType", "businessType", "split", "businessType"),
    ("customerType", "customerType", "split", "customerType"),
    ("keywords", "keyword_filter", "keywords", None),
    ("employees", "employeeCount", "ranges", "employeeCount_presets"),
    ("revenue", "revenue", "options", "revenue"),
    ("lookalikeDomain", "look_alike", "domain", None),
    ("domains", "domains", "options", None),
    ("websiteVisitors", "website_visitors", "boolean", None),
    ("jobListing", "jobListing", "split", None),
    ("name", "name", "options", None),
    ("companyName", "company_name", "split", None),
    ("technologies", "technologies", "options", None),
    ("signals", "signals", "signals", "signals"),
    ("news", "news", "options", "news"),
    ("fundingType", "funding_type", "options", "funding_type"),
)
OPTIONS = {
    "skipOwnedLeads": "skip_owned_leads",
    "showOneLeadPerCompany": "show_one_lead_per_company",
    "neverBeenEmailed": "never_been_emailed",
    "hasRepliedToColdEmail": "has_replied_to_cold_email",
    "excludeOversaturated": "skip_overcontacted",
}
MAX_STATE = 12_000
DOMAIN = re.compile(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+")


def object_value(value, keys):
    if not isinstance(value, dict) or value.keys() - set(keys):
        raise ValueError("Invalid filter fields.")
    return value


def string(value, choices=None):
    if not isinstance(value, str) or not 0 < len(value.strip()) <= 250:
        raise ValueError("Invalid filter value.")
    value = value.strip()
    if choices is not None and value not in TAXONOMY[choices]:
        raise ValueError(f"Unknown option for {choices}.")
    return value


def domain(value):
    value = string(value).lower().rstrip(".")
    if not DOMAIN.fullmatch(value):
        raise ValueError("Enter a domain such as example.com.")
    return value


def array(values):
    if not isinstance(values, (list, dict)) or len(values) > 100:
        raise ValueError("Enter up to 100 values for a filter.")
    if isinstance(values, dict) and any(value is not True for value in values.values()):
        raise ValueError("Invalid filter selection.")
    return values


def strings(values, choices=None):
    return list(dict.fromkeys(string(item, choices) for item in array(values)))


def places(values):
    if isinstance(values, dict):
        values = list(values.values())
    result = []
    for item in array(values):
        item = object_value(item, ("place_id", "label", "city", "state", "country"))
        clean = {key: string(value) for key, value in item.items()}
        if not (("place_id" in clean and "label" in clean) or
                any(key in clean for key in ("city", "state", "country"))):
            raise ValueError("Select a place or enter a city, state or country.")
        if clean not in result:
            result.append(clean)
    return result


def integer(value, minimum, maximum):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"Use a whole number between {minimum} and {maximum}.")
    return value


def ranges(values):
    result = []
    for item in array(values):
        if isinstance(item, str):
            item = string(item, "employeeCount_presets")
        else:
            item = object_value(item, ("op", "min", "max"))
            op = string(item.get("op"), "employeeCount_custom_ops")
            expected = {"gte": {"min"}, "lte": {"max"}}.get(op, {"min", "max"})
            if item.keys() - {"op"} != expected:
                raise ValueError("Enter the employee bounds for the chosen range.")
            item = {**{key: integer(item[key], 0, 10_000_000) for key in expected}, "op": op}
            if item.get("min", 0) > item.get("max", 10_000_000):
                raise ValueError("Maximum employees must be at least the minimum.")
        if item not in result:
            result.append(item)
    return result


def signals(values):
    result = []
    if isinstance(values, dict):
        values = list(values.values())
    for item in array(values):
        if isinstance(item, str):
            item = string(item, "signals")
        else:
            item = object_value(item, ("key", "period_days", "keywords"))
            item = {"key": string(item.get("key"), "signals"),
                    "period_days": integer(item.get("period_days", 30), 1, 365),
                    "keywords": strings(item.get("keywords", []))}
        if item not in result:
            result.append(item)
    return result


def split_values(value, kind, choices, reverse):
    mode_keys = {"title": ("includeMode", "excludeMode"), "keywords": ("include_mode",),
                 "places": ("mode",)}.get(kind, ())
    value = object_value(value, ("include", "exclude", *mode_keys))
    result = {}
    for part in ("include", "exclude"):
        if kind == "places":
            items = places(value.get(part, []))
            if reverse:
                items = {p.get("label") or ", ".join(p[k] for k in ("city", "state", "country") if k in p): p
                         for p in items}
        else:
            items = strings(value.get(part, []), choices)
            if reverse:
                items = dict.fromkeys(items, True)
        if items:
            result[part] = items
    mode_taxonomy = {"title": "title_match_modes", "keywords": "keyword_include_modes", "places": "location_mode"}
    for key in mode_keys:
        if key in value:
            selected = string(value[key], mode_taxonomy[kind])
            part = "exclude" if key == "excludeMode" else "include"
            if result and (kind == "places" or part in result):
                result["includeMode" if reverse and kind == "keywords" else key] = selected
    return result


def to_search_filters(state):
    state = object_value(state, (*[field[0] for field in FIELDS], *OPTIONS))
    if len(json.dumps(state, ensure_ascii=False)) > MAX_STATE:
        raise ValueError("Search filters are too large.")
    filters = {}
    for ui, api, kind, choices in FIELDS:
        if ui not in state:
            continue
        value = state[ui]
        if kind in ("split", "title", "places", "keywords"):
            if kind == "keywords":
                value = object_value(value, ("include", "exclude", "includeMode"))
                value = {("include_mode" if k == "includeMode" else k): v for k, v in value.items()}
            value = split_values(value, kind, choices, False)
            if kind == "places" and "mode" in value:
                filters["location_mode"] = value.pop("mode")
        elif kind == "ranges":
            value = object_value(value, ("include", "customRanges"))
            value = ranges([*strings(value.get("include", []), choices), *array(value.get("customRanges", []))])
        elif kind == "signals":
            value = signals(value)
        elif kind == "boolean":
            if type(value) is not bool:
                raise ValueError("Use a checkbox value.")
        elif kind == "domain":
            value = domain(value) if value else ""
        else:
            value = strings(value, choices)
            if ui == "domains":
                value = list(dict.fromkeys(map(domain, value)))
        if value:
            filters[api] = value
    for option in OPTIONS:
        if option in state and type(state[option]) is not bool:
            raise ValueError("Use a checkbox value.")
    return filters


def from_search_filters(filters):
    filters = object_value(filters, (*[field[1] for field in FIELDS], "location_mode"))
    state = {}
    mode = filters.get("location_mode")
    if mode is not None:
        string(mode, "location_mode")
    for ui, api, kind, choices in FIELDS:
        if api not in filters:
            continue
        value = filters[api]
        if kind in ("split", "title", "places", "keywords"):
            if kind == "places" and mode is not None:
                value = {**object_value(value, ("include", "exclude")), "mode": mode}
            value = split_values(value, kind, choices, True)
        elif kind == "ranges":
            values = ranges(value)
            value = {"include": dict.fromkeys([v for v in values if isinstance(v, str)], True),
                     "customRanges": [v for v in values if isinstance(v, dict)]}
        elif kind == "signals":
            value = signals(value)
        elif kind == "domain":
            value = domain(value)
        elif kind != "boolean":
            value = dict.fromkeys(strings(value, choices), True)
        if value:
            state[ui] = value
    to_search_filters(state)
    return state


def normalize_state(state):
    filters = to_search_filters(state)
    result = from_search_filters(filters)
    result.update({key: True for key in OPTIONS if state.get(key)})
    return result


def count_active_filters(state):
    filters = to_search_filters(state)
    for group in (("title", "level", "department"), ("industry", "subIndustry"), ("locations", "location_mode")):
        if any(filters.pop(key, None) is not None for key in group[:1]):
            for key in group[1:]:
                filters.pop(key, None)
            filters[group[0]] = True
        elif any(key in filters for key in group[1:]):
            for key in group[1:]:
                filters.pop(key, None)
            filters[group[0]] = True
    return len(filters) + sum(state.get(key, False) for key in OPTIONS)


def search_title(state):
    filters = to_search_filters(state)
    values = [*filters.get("keyword_filter", {}).get("include", []), *filters.get("title", {}).get("include", [])]
    return " · ".join(values)[:100] or "People search"


def encode_state(state):
    return quote(json.dumps(normalize_state(state), separators=(",", ":"), ensure_ascii=False), safe="")


def decode_state(encoded):
    if len(encoded) > MAX_STATE * 4:
        raise ValueError("Search link is too large.")
    return normalize_state(json.loads(unquote(encoded, errors="strict")))
