"""Build and query a read-only regional Overture Places catalog."""

import argparse
import json
import math
from pathlib import Path
import re
import sqlite3
import unicodedata

SOURCE = "Overture Maps Foundation"
LICENSE_URL = "https://docs.overturemaps.org/attribution/"
SOURCE_URL = "https://docs.overturemaps.org/guides/places/"
PAGE_SIZE = 25

STATES = dict(zip(
    ("alabama/alaska/arizona/arkansas/california/colorado/connecticut/delaware/"
     "florida/georgia/hawaii/idaho/illinois/indiana/iowa/kansas/kentucky/louisiana/maine/"
     "maryland/massachusetts/michigan/minnesota/mississippi/missouri/montana/nebraska/"
     "nevada/new hampshire/new jersey/new mexico/new york/north carolina/north dakota/"
     "ohio/oklahoma/oregon/pennsylvania/rhode island/south carolina/south dakota/"
     "tennessee/texas/utah/vermont/virginia/washington/west virginia/wisconsin/wyoming").split("/"),
    "al ak az ar ca co ct de fl ga hi id il in ia ks ky la me md ma mi mn ms mo mt ne nv nh nj nm ny nc nd oh ok or pa ri sc sd tn tx ut vt va wa wv wi wy".split(),
))
NICHE_ALIASES = {
    "roof": "roofing", "roofer": "roofing", "roof repair": "roofing", "roofing contractor": "roofing",
    "plumber": "plumbing", "car dealer": "car dealership", "auto dealer": "car dealership",
    "fence": "fencing", "painter": "painting",
}


def clean(value, length=160):
    return " ".join(value.split())[:length] if isinstance(value, str) else ""


def normalize(value):
    value = unicodedata.normalize("NFKD", clean(value, 1000).casefold())
    value = "".join(c for c in value if not unicodedata.combining(c))
    return " ".join(re.findall(r"\w+", value.replace("_", " "))).strip()


def region_key(value):
    key = normalize(value).removeprefix("us ")
    return STATES.get(key, key)


def first_text(values, length=250):
    return next((clean(x, length) for x in values or [] if clean(x, length)), "")


def feature_row(feature):
    prop = feature.get("properties") or {}
    coords = (feature.get("geometry") or {}).get("coordinates") or []
    if len(coords) != 2 or prop.get("operating_status") in ("permanently_closed", "closed"):
        return None
    lon, lat = coords
    if not isinstance(lat, (float, int)) or not isinstance(lon, (float, int)) or not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    name = clean((prop.get("names") or {}).get("primary"))
    identity = clean(feature.get("id") or prop.get("id"), 180)
    if not identity or not name:
        return None
    taxonomy = prop.get("taxonomy") or {}
    categories = prop.get("categories") or {}
    primary = clean(taxonomy.get("primary") or categories.get("primary"), 120)
    tags = " ".join(normalize(t) for t in [
        primary, *(taxonomy.get("hierarchy") or []), *(taxonomy.get("alternates") or categories.get("alternate") or []),
    ])
    addr = next((x for x in (prop.get("addresses") or []) if isinstance(x, dict)), {})
    locality, region = clean(addr.get("locality")), clean(addr.get("region"))
    address = ", ".join(filter(None, (clean(addr.get("freeform"), 240), locality, region)))
    sources = prop.get("sources") or []
    attribution = ", ".join(sorted({clean(s.get("dataset"), 100) for s in sources if isinstance(s, dict)} - {""}))
    licenses = ", ".join(sorted({clean(s.get("license"), 100) for s in sources if isinstance(s, dict)} - {""}))
    return (identity, name, primary.replace("_", " "), normalize(name + " " + tags), normalize(locality),
            region_key(region), address, lat, lon, first_text(prop.get("websites"), 500), first_text(prop.get("phones"), 70),
            first_text(prop.get("emails"), 254), attribution, licenses)


def build_catalog(source, destination, area, bounds=None):
    """Read Overture GeoJSON sequence without reading the full extract into memory."""
    destination = Path(destination)
    with destination.open("xb"):
        pass
    count = 0
    try:
        with sqlite3.connect(destination) as db, Path(source).open(encoding="utf-8") as stream:
            db.executescript("""
                CREATE TABLE coverage(label TEXT NOT NULL, west REAL, south REAL, east REAL, north REAL);
                CREATE TABLE places(
                    provider_id TEXT PRIMARY KEY, name TEXT, category TEXT, search TEXT,
                    locality TEXT, region TEXT, address TEXT, lat REAL, lon REAL,
                    website TEXT, phone TEXT, email TEXT, attribution TEXT, licenses TEXT
                );
                CREATE INDEX place_region ON places(region);
                CREATE INDEX place_locality ON places(locality,region);
                CREATE INDEX place_coords ON places(lat,lon);
            """)
            db.execute("INSERT INTO coverage VALUES (?,?,?,?,?)", (area, *(bounds or (None,) * 4)))
            for line in stream:
                if not line.strip():
                    continue
                row = feature_row(json.loads(line.lstrip("\x1e")))
                if row:
                    count += db.execute("INSERT OR IGNORE INTO places VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", row).rowcount
    except BaseException:
        destination.unlink(missing_ok=True)
        raise
    return count


def distance_km(lat, lon, center_lat, center_lon):
    a, b = math.radians(lat), math.radians(center_lat)
    sine = math.sin((a - b) / 2) ** 2 + math.cos(a) * math.cos(b) * math.sin(math.radians(lon - center_lon) / 2) ** 2
    return 12742 * math.asin(math.sqrt(min(1, sine)))


def area_scope(location, coverage):
    key = normalize(location)
    label = coverage["label"]
    if key == normalize(label):
        return "1=1", []
    parts = [normalize(piece) for piece in location.split(",", 1)]
    if len(parts) == 2:
        return "locality=? AND region=?", [parts[0], region_key(parts[1])]
    return "(locality=? OR region=?)", [key, region_key(key)]


def search_catalog(path, request, cursor):
    with sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True) as db:
        db.row_factory = sqlite3.Row
        coverage = db.execute("SELECT * FROM coverage").fetchone()
        if coverage is None:
            raise sqlite3.DatabaseError("No catalog coverage record")
        scope, params = area_scope(request["location"], coverage)
        center = db.execute(f"SELECT AVG(lat),AVG(lon) FROM places WHERE {scope}", params).fetchone()
        if center[0] is None:
            return [], False, True, f"This location is outside the installed {coverage['label']} catalog."
        miles = request["radius"]
        note = f"Local listings from the {coverage['label']} extract."
        partial = False
        if miles:
            lat, lon = center
            radius = miles * 1.609344
            lat_span = radius / 110
            lon_span = radius / (110 * max(.01, math.cos(math.radians(lat))))
            limits = (lon - lon_span, lat - lat_span, lon + lon_span, lat + lat_span)
            partial = coverage["west"] is None or (
                limits[0] < coverage["west"] or limits[1] < coverage["south"]
                or limits[2] > coverage["east"] or limits[3] > coverage["north"]
            )
            db.create_function("distance_km", 4, distance_km, deterministic=True)
            scope = "lat BETWEEN ? AND ? AND lon BETWEEN ? AND ? AND distance_km(lat,lon,?,?)<=?"
            params = [limits[1], limits[3], limits[0], limits[2], lat, lon, radius]
            note = f"{miles} mi from the catalog center ({lat:.3f}, {lon:.3f})."
            if partial:
                note += " The radius may extend beyond the extract."
        term = normalize(request["niche"])
        term = NICHE_ALIASES.get(term, re.sub(r"\s+(?:contractors?|companies|services?|businesses)$", "", term))
        term = NICHE_ALIASES.get(term, term)
        keywords = normalize(request["keywords"])
        rows = db.execute(
            f"""SELECT * FROM places WHERE {scope} AND instr(' '||search||' ',?)>0
                AND (?='' OR instr(search,?)>0) ORDER BY provider_id LIMIT ? OFFSET ?""",
            (*params, " " + term + " ", keywords, keywords, PAGE_SIZE + 1, cursor),
        ).fetchall()
        return [dict(row) for row in rows[:PAGE_SIZE]], len(rows) > PAGE_SIZE, partial, note


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Index a licensed regional Overture Places GeoJSON sequence.")
    parser.add_argument("source")
    parser.add_argument("destination")
    parser.add_argument("--area", required=True, help="City, region, or metro label used for search")
    parser.add_argument("--bounds", type=float, nargs=4, metavar=("WEST", "SOUTH", "EAST", "NORTH"))
    args = parser.parse_args()
    print(f"{build_catalog(args.source, args.destination, args.area, args.bounds):,} local listings indexed.")
