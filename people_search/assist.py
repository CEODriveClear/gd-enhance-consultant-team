"""Server-side place autocomplete and natural-language filter assistance."""
import json
import re

from .filters import FIELDS, TAXONOMY, from_search_filters, string
from .providers import ProviderError, request_json


MOCK_PLACES = (
    {"state": "Texas", "country": "United States", "label": "Texas, United States"},
    {"city": "Austin", "state": "Texas", "label": "Austin, Texas, United States"},
    {"city": "Dallas", "state": "Texas", "label": "Dallas, Texas, United States"},
    {"city": "Boston", "state": "Massachusetts", "label": "Boston, Massachusetts, United States"},
    {"city": "Seattle", "state": "Washington", "label": "Seattle, Washington, United States"},
    {"city": "Toronto", "state": "Ontario", "label": "Toronto, Ontario, Canada"},
    {"country": "Canada", "label": "Canada"},
    {"country": "United States", "label": "United States"},
)


class PlacesResolver:
    def __init__(self, key="", transport=request_json):
        self.key, self.transport = key, transport

    def suggest(self, query):
        query = query.strip()[:100]
        if len(query) < 2:
            return []
        if not self.key:
            return [place for place in MOCK_PLACES if query.casefold() in place["label"].casefold()]
        result = self.transport("https://places.googleapis.com/v1/places:autocomplete",
                                {"X-Goog-Api-Key": self.key,
                                 "X-Goog-FieldMask": "suggestions.placePrediction.placeId,suggestions.placePrediction.text"},
                                {"input": query})
        return [{"place_id": place["placeId"], "label": place["text"]["text"]}
                for item in result.get("suggestions", [])
                if (place := item.get("placePrediction")) and place.get("placeId") and place.get("text")][:8]


def optional(schema):
    return {"anyOf": [schema, {"type": "null"}]}


def schema_object(properties):
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


def schema_list(choices=None):
    item = {"type": "string"}
    if choices:
        item["enum"] = list(TAXONOMY[choices])
    return {"type": "array", "items": item}


def ai_schema():
    properties = {}
    for _, api, kind, choices in FIELDS:
        if kind == "places":
            continue
        schema = schema_list(choices)
        if kind in ("split", "title", "keywords"):
            values = {side: schema for side in ("include", "exclude")}
            mode_fields = {
                "title": {"includeMode": "title_match_modes", "excludeMode": "title_match_modes"},
                "keywords": {"include_mode": "keyword_include_modes"},
            }.get(kind, {})
            values.update({name: optional({"type": "string", "enum": TAXONOMY[enum]})
                           for name, enum in mode_fields.items()})
            schema = schema_object(values)
        if kind == "ranges":
            bounds = schema_object({"op": {"type": "string", "enum": TAXONOMY["employeeCount_custom_ops"]},
                                    "min": optional({"type": "integer"}), "max": optional({"type": "integer"})})
            schema["items"] = {"anyOf": [schema["items"], bounds]}
        if kind == "boolean":
            schema = {"type": "boolean"}
        if kind == "domain":
            schema = {"type": "string"}
        properties[api] = optional(schema)
    return schema_object({"filters": schema_object(properties),
                          "include_locations": schema_list(), "exclude_locations": schema_list(),
                          "location_mode": {"type": "string", "enum": TAXONOMY["location_mode"]}})


FIXTURE_ROLES = {
    "marketing director": ("Marketing Director", "Director", "Marketing"),
    "practice owner": ("Practice Owner", "Owner", "Operations"),
    "engineering vp": ("VP of Engineering", "VP-Level", "Engineering"),
    "vp of engineering": ("VP of Engineering", "VP-Level", "Engineering"),
    "managing partner": ("Managing Partner", "Partner", "Operations"),
    "founder": ("Founder", "Owner", "Sales"),
}
FIXTURE_SECTORS = {
    "software": "Software & Internet", "saas": "Software & Internet",
    "dental": "Healthcare, Pharmaceuticals, & Biotech",
    "legal": "Business Services", "creative": "Business Services",
}


def canned_filters(sentence):
    text = sentence.casefold()
    filters = {}
    for clue, (role, level, department) in FIXTURE_ROLES.items():
        if clue in text:
            filters.update(title={"include": [role]}, level=[level], department=[department])
            break
    sectors = list(dict.fromkeys(industry for clue, industry in FIXTURE_SECTORS.items() if clue in text))
    if sectors:
        filters["industry"] = {"include": sectors}
    between = re.search(r"\b(\d+)\s*(?:to|-|–|and)\s*(\d+)\s+employees?\b", text)
    bound = re.search(r"\b(at least|at most|under|over)\s+(\d+)\s+employees?\b", text)
    if between:
        filters["employeeCount"] = [{"op": "between", "min": int(between[1]), "max": int(between[2])}]
    elif bound:
        lower = bound[1] in ("at least", "over")
        filters["employeeCount"] = [{"op": "gte" if lower else "lte", "min" if lower else "max": int(bound[2])}]
    if "b2b" in text or "b2c" in text:
        filters["customerType"] = {"include": [word for word in ("b2b", "b2c") if word in text]}
    places = []
    for place in MOCK_PLACES:
        city_or_state = place.get("city") or place.get("state") or place["country"]
        if re.search(r"\b" + re.escape(city_or_state.casefold()) + r"\b", text):
            places.append(city_or_state)
    if not filters and not places:
        words = re.findall(r"[\w-]+", sentence)
        filters["keyword_filter"] = {"include": [" ".join(words[:8])[:250] or sentence[:250]]}
    excluded = [place for place in places if re.search(r"(?:except|exclude|excluding|outside)\s+" +
                                                      re.escape(place.casefold()), text)]
    return {"filters": filters, "include_locations": [p for p in places if p not in excluded],
            "exclude_locations": excluded, "location_mode": "company" if "headquartered" in text else "contact"}


def without_nulls(value):
    if isinstance(value, dict):
        return {key: without_nulls(item) for key, item in value.items() if item is not None}
    if isinstance(value, list):
        return [without_nulls(item) for item in value]
    return value


class AiFilterGenerator:
    def __init__(self, places, key="", model="gpt-4.1-mini", transport=request_json):
        self.places, self.key, self.model, self.transport = places, key, model, transport

    def generate(self, sentence):
        if not isinstance(sentence, str) or not 0 < len(sentence.strip()) <= 800:
            raise ValueError("Enter a description between 1 and 800 characters.")
        sentence = sentence.strip()
        if self.key:
            response = self.transport("https://api.openai.com/v1/chat/completions",
                {"Authorization": "Bearer " + self.key},
                {"model": self.model, "messages": [
                    {"role": "system", "content": "Translate a B2B audience description into search filters. Use null for unused filters. Separate included and excluded locations. Preserve the user's intent and avoid adding assumptions."},
                    {"role": "user", "content": sentence}],
                 "response_format": {"type": "json_schema", "json_schema": {"name": "people_search_filters",
                                     "strict": True, "schema": ai_schema()}}})
            try:
                parsed = json.loads(response["choices"][0]["message"]["content"])
            except (IndexError, KeyError, ValueError, TypeError):
                raise ProviderError(502, "The assistant could not translate this search.") from None
        else:
            parsed = canned_filters(sentence)
        filters = without_nulls(parsed["filters"])
        locations = {}
        for side in ("include", "exclude"):
            names = parsed.get(side + "_locations", [])
            if not isinstance(names, list) or len(names) > 10:
                raise ValueError("Search for up to 10 locations at a time.")
            for name in names:
                name = string(name)
                matches = self.places.suggest(name)
                place = matches[0] if matches else {"city": name}
                locations.setdefault(side, []).append(place)
        if locations:
            filters["locations"] = locations
            filters["location_mode"] = parsed["location_mode"]
        return from_search_filters(filters)


AI_STARTERS = {
    "opening": {"name": "Opening line", "prompt": "Write one opening line for {{first_name}} at {{company_name}}.",
                "cost": 2},
    "email": {"name": "Email draft", "prompt": "Write a short introduction for {{first_name}} at {{company_name}}.",
              "cost": 2},
    "research": {"name": "Company brief", "prompt": "Summarize available facts about {{company_name}}.",
                 "cost": 4},
    "cleanup": {"name": "Clean company name", "prompt": "Standardize {{company_name}} for a contact list.",
                "cost": 2},
    "custom": {"name": "", "prompt": "", "cost": 2},
}
AI_MODELS = ("gpt-4.1-mini", "gpt-4.1")
AI_INPUTS = ("first_name", "full_name", "company_name", "title", "location")


def ai_column(value):
    if not isinstance(value, dict) or value.get("template", "custom") not in AI_STARTERS:
        raise ValueError("Choose an AI column template.")
    template = value.get("template", "custom")
    starter = AI_STARTERS[template]
    name = string(value.get("name") or starter["name"])
    prompt = value.get("prompt") or starter["prompt"]
    model = value.get("model", AI_MODELS[0])
    if not isinstance(prompt, str) or not 0 < len(prompt.strip()) <= 2000 or model not in AI_MODELS:
        raise ValueError("Enter an AI column prompt and choose a supported model.")
    if len(name) > 100:
        raise ValueError("Use an AI column name of at most 100 characters.")
    variables = set(re.findall(r"\{\{\s*([^{}]+?)\s*\}\}", prompt))
    if variables - set(AI_INPUTS):
        raise ValueError("Use only the available AI column variables.")
    return {"name": name, "prompt": prompt, "model": model, "template": template,
            "overwrite": value.get("overwrite") is True, "inputs": sorted(variables),
            "cost": starter["cost"]}


def canned_column(config, variables):
    rendered = re.sub(r"\{\{\s*(\w+)\s*\}\}", lambda match: str(variables.get(match[1]) or ""), config["prompt"])
    company = variables.get("company_name") or "this company"
    first = variables.get("first_name") or "there"
    outputs = {
        "opening": f"Hi {first}, I noticed your team at {company} is growing.",
        "email": f"Hi {first}, I’m reaching out to learn what your team at {company} is focused on this quarter.",
        "research": f"{company} is listed in {variables.get('location') or 'the sample directory'}. "
                    f"The contact’s listed role is {variables.get('title') or 'unavailable'}.",
        "cleanup": " ".join(company.strip().split()),
        "custom": rendered,
    }
    return outputs[config["template"]][:2000]
