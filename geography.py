"""Place names and the shared map projection for the United States and Canada.

City, state, and country values are normalized here. The atlas file stores the
fitted projection so dots land on the same shapes the browser draws.
"""

from datetime import date, datetime, timedelta
import json
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ATLAS_PATH = ROOT / "static" / "territory-atlas.json"
CITIES_PATH = ROOT / "data" / "cities.json"

US_NAMES = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR", "california": "CA",
    "colorado": "CO", "connecticut": "CT", "delaware": "DE", "district of columbia": "DC",
    "florida": "FL", "georgia": "GA", "hawaii": "HI", "idaho": "ID", "illinois": "IL",
    "indiana": "IN", "iowa": "IA", "kansas": "KS", "kentucky": "KY", "louisiana": "LA",
    "maine": "ME", "maryland": "MD", "massachusetts": "MA", "michigan": "MI", "minnesota": "MN",
    "mississippi": "MS", "missouri": "MO", "montana": "MT", "nebraska": "NE", "nevada": "NV",
    "new hampshire": "NH", "new jersey": "NJ", "new mexico": "NM", "new york": "NY",
    "north carolina": "NC", "north dakota": "ND", "ohio": "OH", "oklahoma": "OK", "oregon": "OR",
    "pennsylvania": "PA", "puerto rico": "PR", "rhode island": "RI", "south carolina": "SC",
    "south dakota": "SD", "tennessee": "TN", "texas": "TX", "utah": "UT", "vermont": "VT",
    "virginia": "VA", "washington": "WA", "west virginia": "WV", "wisconsin": "WI", "wyoming": "WY",
}
US_ALIASES = {
    "dc": "DC", "d c": "DC", "washington dc": "DC", "washington d c": "DC",
    "puerto rico": "PR",
}
CA_NAMES = {
    "alberta": "AB", "british columbia": "BC", "manitoba": "MB", "new brunswick": "NB",
    "newfoundland and labrador": "NL", "newfoundland": "NL", "labrador": "NL",
    "northwest territories": "NT", "nova scotia": "NS", "nunavut": "NU", "ontario": "ON",
    "prince edward island": "PE", "quebec": "QC", "saskatchewan": "SK", "yukon": "YT",
    "yukon territory": "YT",
}
CA_ALIASES = {
    "pei": "PE", "nwt": "NT", "nfld": "NL", "newfoundland labrador": "NL",
}

US_COUNTRIES = {"us", "usa", "u s", "u s a", "united states", "united states of america", "america"}
CA_COUNTRIES = {"ca", "can", "canada"}

# Codes that are a US postal abbreviation. "CA" is California here, never Canada.
US_CODES = {code.lower(): code for code in US_NAMES.values()}
CA_CODES = {code.lower(): code for code in set(CA_NAMES.values())}
US_CODE_NAMES = {code: name.title() for name, code in US_NAMES.items() if len(name) > 2 or name in {"ohio", "iowa", "utah"}}
# title() of the canonical full name
US_CODE_NAMES = {}
for name, code in US_NAMES.items():
    if code not in US_CODE_NAMES or len(name) > len(US_CODE_NAMES[code]):
        US_CODE_NAMES[code] = name
CA_CODE_NAMES = {}
for name, code in {**CA_NAMES, "yukon territory": "YT"}.items():
    if code not in CA_CODE_NAMES or (name not in {"newfoundland", "labrador", "yukon territory"} and len(name) > len(CA_CODE_NAMES[code])):
        CA_CODE_NAMES[code] = name
CA_CODE_NAMES["YT"] = "yukon"

INSET_REGIONS = {"US-AK", "US-HI", "US-PR"}


def fold(value):
    text = unicodedata.normalize("NFKD", value or "")
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.casefold().replace(".", " ").replace("'", "").replace("’", "")
    text = "".join(ch if ch.isalnum() or ch.isspace() else " " for ch in text)
    text = " ".join(text.split())
    if text.startswith("saint "):
        text = "st " + text[6:]
    return text


def pretty_name(value):
    small = {"of", "and", "the"}
    parts = (value or "").split()
    return " ".join(
        word if word.casefold() in small and index else word.capitalize()
        for index, word in enumerate(parts)
    )


def region_name(code):
    if not code or "-" not in code:
        return ""
    country, abbr = code.split("-", 1)
    source = US_CODE_NAMES if country == "US" else CA_CODE_NAMES
    return pretty_name(source.get(abbr, ""))


def _match_region(token):
    key = fold(token)
    if not key:
        return ""
    if key in US_CODES:
        return "US-" + US_CODES[key]
    if key in CA_CODES:
        return "CA-" + CA_CODES[key]
    if key in US_NAMES:
        return "US-" + US_NAMES[key]
    if key in US_ALIASES:
        return "US-" + US_ALIASES[key]
    if key in CA_NAMES:
        return "CA-" + CA_NAMES[key]
    if key in CA_ALIASES:
        return "CA-" + CA_ALIASES[key]
    return ""


def _match_country(token):
    key = fold(token)
    if key in US_COUNTRIES:
        return "US"
    if key in CA_COUNTRIES:
        return "CA"
    return ""


def _split_location(location):
    """Read a free-text location from the right, where state and country usually sit."""
    parts = [" ".join(part.split()) for part in (location or "").replace(";", ",").split(",")]
    parts = [part for part in parts if part and not part.replace(" ", "").isdigit()]
    city = state = country = ""
    if not parts:
        return city, state, country
    if _match_country(parts[-1]):
        country = parts.pop()
    if parts and _match_region(parts[-1]):
        state = parts.pop()
    elif parts and len(parts) >= 2 and _match_region(parts[-1].split()[0]) and parts[-1].split()[-1].isdigit():
        # "TX 78701"
        state = parts[-1].split()[0]
        parts.pop()
    if parts:
        city = parts[-1]
    return city, state, country


def resolve_place(city="", state="", country="", location=""):
    """Return city, region code (US-CA / CA-ON), and country (US / CA / '')."""
    city, state, country = " ".join((city or "").split()), " ".join((state or "").split()), " ".join((country or "").split())
    if not (city and state) and location:
        parsed_city, parsed_state, parsed_country = _split_location(location)
        city = city or parsed_city
        state = state or parsed_state
        country = country or parsed_country
    country_code = _match_country(country)
    region = _match_region(state)
    if region and country_code and not region.startswith(country_code + "-"):
        # "CA" plus a US state, or a province with United States. Keep the
        # state when it is a full name; keep the country when the state is only
        # a two-letter code that belongs to the other country.
        if len(fold(state)) > 2:
            country_code = region.split("-", 1)[0]
        else:
            region = ""
    if region and not country_code:
        country_code = region.split("-", 1)[0]
    city_key = fold(city)
    if city_key in {"new york city", "nyc"}:
        city, city_key = "New York", "new york"
    if city_key in {"washington dc", "washington d c"} and (region in {"", "US-DC"} or country_code in {"", "US"}):
        city, city_key, region, country_code = "Washington", "washington", "US-DC", "US"
    return {"city": city[:80], "region": region, "country": country_code, "city_key": city_key}


def albers(lon, lat, lon0, lat0, lat1, lat2):
    import math
    phi = math.radians(lat)
    lam = math.radians(lon)
    phi0 = math.radians(lat0)
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    lam0 = math.radians(lon0)
    n = 0.5 * (math.sin(phi1) + math.sin(phi2))
    c = math.cos(phi1) ** 2 + 2 * n * math.sin(phi1)
    rho0 = math.sqrt(c - 2 * n * math.sin(phi0)) / n
    rho = math.sqrt(max(c - 2 * n * math.sin(phi), 0)) / n
    theta = n * (lam - lam0)
    return rho * math.sin(theta), rho0 - rho * math.cos(theta)


def project_point(lon, lat, region, frames):
    frame = frames["US-AK" if region == "US-AK" else "US-HI" if region == "US-HI" else "US-PR" if region == "US-PR" else "main"]
    adjusted = lon
    if region == "US-AK" and adjusted > 0:
        adjusted -= 360
    x, y = albers(adjusted, lat, frame["lon0"], frame["lat0"], frame["lat1"], frame["lat2"])
    return frame["tx"] + frame["sx"] * x, frame["ty"] + frame["sy"] * y


class Gazetteer:
    def __init__(self, path=CITIES_PATH):
        self.by_region = {}
        if path.exists():
            raw = json.loads(path.read_text(encoding="utf-8"))
            for region, rows in raw.items():
                self.by_region[region] = {name: (lon, lat, pop) for name, lon, lat, pop in rows}

    def infer_region(self, city_key, country):
        if not city_key:
            return ""
        found = []
        for region, cities in self.by_region.items():
            if country and not region.startswith(country + "-"):
                continue
            hit = cities.get(city_key)
            if hit:
                found.append((hit[2], region))
        if not found:
            return ""
        found.sort(reverse=True)
        if len(found) == 1:
            return found[0][1]
        if found[0][0] >= found[1][0] * 5 and found[0][0] >= 20000:
            return found[0][1]
        return ""

    def locate(self, region, city_key):
        hit = self.by_region.get(region, {}).get(city_key)
        if not hit:
            return None
        return hit[0], hit[1]


_GAZETTEER = None
_ATLAS = None


def gazetteer():
    global _GAZETTEER
    if _GAZETTEER is None:
        _GAZETTEER = Gazetteer()
    return _GAZETTEER


def atlas():
    global _ATLAS
    if _ATLAS is None:
        _ATLAS = json.loads(ATLAS_PATH.read_text(encoding="utf-8"))
    return _ATLAS


def locate_record(city="", state="", country="", location=""):
    place = resolve_place(city, state, country, location)
    if not place["region"] and place["city_key"]:
        inferred = gazetteer().infer_region(place["city_key"], place["country"])
        if inferred:
            place["region"] = inferred
            place["country"] = inferred.split("-", 1)[0]
    return place


def city_coordinates(region, city):
    """Longitude and latitude from the city gazetteer, when available."""
    key = fold(city)
    if key in {"new york city", "nyc"}:
        key = "new york"
    books = gazetteer()
    hit = books.locate(region, key)
    if hit is None:
        head = fold(city.replace("–", "-").replace("/", "-").split("-", 1)[0])
        if head and head != key:
            hit = books.locate(region, head)
    return hit


def city_point(region, city, coordinates=None):
    """SVG coordinates for a known city, or None when the gazetteer has no match."""
    coordinates = coordinates if coordinates is not None else city_coordinates(region, city)
    if not coordinates:
        return None
    frames = atlas().get("frames")
    if not frames:
        return None
    lon, lat = coordinates
    x, y = project_point(lon, lat, region, frames)
    return round(x, 1), round(y, 1)


def mission_window(start_date, day_count, today):
    start = date.fromisoformat(start_date)
    deadline = start + timedelta(days=day_count)
    if today < start:
        phase, elapsed, remaining = "scheduled", 0, day_count
    elif today >= deadline:
        phase, elapsed, remaining = "complete", day_count, 0
    else:
        phase = "active"
        elapsed = (today - start).days
        remaining = (deadline - today).days
    return {
        "phase": phase,
        "elapsed_days": elapsed,
        "remaining_days": remaining,
        "end_date": (deadline - timedelta(days=1)).isoformat(),
    }


def local_today(timezone):
    return datetime.now(timezone).date()


def backfill_places(db, *, dirty_only=False):
    """Fill region codes from location text already stored on prospect profiles."""
    source = ("FROM scale_dirty d CROSS JOIN prospect_profiles pp ON pp.prospect_id=d.prospect_id"
              if dirty_only else "FROM prospect_profiles pp")
    rows = db.execute(f"SELECT pp.prospect_id,pp.location {source} WHERE pp.region='' AND pp.location!=''").fetchall()
    for row in rows:
        place = locate_record(location=row["location"])
        if not (place["region"] or place["city"]):
            continue
        db.execute(
            """UPDATE prospect_profiles
               SET city=CASE WHEN city='' THEN ? ELSE city END,
                   region=CASE WHEN region='' THEN ? ELSE region END,
                   country=CASE WHEN country='' THEN ? ELSE country END
               WHERE prospect_id=?""",
            (place["city"], place["region"], place["country"], row["prospect_id"]),
        )
