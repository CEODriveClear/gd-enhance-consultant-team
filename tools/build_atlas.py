"""Build the bundled USA + Canada atlas and city gazetteer.

Run from the repository root: python tools/build_atlas.py
Source files are read from /tmp/geo when regenerating locally.
"""

import json
import math
from pathlib import Path
import zipfile

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from geography import CA_CODE_NAMES, US_CODE_NAMES, fold, pretty_name  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
GEO = Path("/tmp/geo")

MAIN = {"lon0": -96.0, "lat0": 49.0, "lat1": 33.0, "lat2": 62.0}
ALASKA = {"lon0": -152.0, "lat0": 64.0, "lat1": 55.0, "lat2": 68.0}
HAWAII = {"lon0": -157.2, "lat0": 20.5, "lat1": 19.0, "lat2": 22.2}
PUERTO_RICO = {"lon0": -66.4, "lat0": 18.2, "lat1": 17.9, "lat2": 18.5}

# Inset rectangles in the 1200×820 viewBox, sitting on open water.
INSETS = {
    "US-AK": (36, 560, 250, 748),
    "US-HI": (268, 688, 430, 778),
    "US-PR": (1036, 690, 1164, 778),
}
VIEWBOX = (0, 0, 1200, 820)
MAIN_RECT = (24, 12, 1176, 620)

CA_ADMIN = {
    "01": "AB", "02": "BC", "03": "MB", "04": "NB", "05": "NL", "07": "NS",
    "08": "ON", "09": "PE", "10": "QC", "11": "SK", "12": "YT", "13": "NT", "14": "NU",
}
FIPS = {
    "01": "AL", "02": "AK", "04": "AZ", "05": "AR", "06": "CA", "08": "CO", "09": "CT",
    "10": "DE", "11": "DC", "12": "FL", "13": "GA", "15": "HI", "16": "ID", "17": "IL",
    "18": "IN", "19": "IA", "20": "KS", "21": "KY", "22": "LA", "23": "ME", "24": "MD",
    "25": "MA", "26": "MI", "27": "MN", "28": "MS", "29": "MO", "30": "MT", "31": "NE",
    "32": "NV", "33": "NH", "34": "NJ", "35": "NM", "36": "NY", "37": "NC", "38": "ND",
    "39": "OH", "40": "OK", "41": "OR", "42": "PA", "44": "RI", "45": "SC", "46": "SD",
    "47": "TN", "48": "TX", "49": "UT", "50": "VT", "51": "VA", "53": "WA", "54": "WV",
    "55": "WI", "56": "WY", "72": "PR",
}
KEEP = {f"US-{code}" for code in FIPS.values()} | {f"CA-{code}" for code in CA_CODE_NAMES}


def albers_params(frame, lon, lat):
    phi = math.radians(lat)
    lam = math.radians(lon)
    phi0 = math.radians(frame["lat0"])
    phi1 = math.radians(frame["lat1"])
    phi2 = math.radians(frame["lat2"])
    lam0 = math.radians(frame["lon0"])
    n = 0.5 * (math.sin(phi1) + math.sin(phi2))
    c = math.cos(phi1) ** 2 + 2 * n * math.sin(phi1)
    rho0 = math.sqrt(c - 2 * n * math.sin(phi0)) / n
    rho = math.sqrt(max(c - 2 * n * math.sin(phi), 0)) / n
    theta = n * (lam - lam0)
    return rho * math.sin(theta), rho0 - rho * math.cos(theta)


def decode_topology(topo):
    scale = topo["transform"]["scale"]
    translate = topo["transform"]["translate"]
    arcs = []
    for arc in topo["arcs"]:
        x = y = 0
        points = []
        for dx, dy in arc:
            x += dx
            y += dy
            points.append((x * scale[0] + translate[0], y * scale[1] + translate[1]))
        arcs.append(points)

    def line(index):
        reverse = index < 0
        arc = arcs[~index if reverse else index]
        coords = list(reversed(arc) if reverse else arc)
        return coords

    def ring(indexes):
        coords = []
        for position, index in enumerate(indexes):
            part = line(index)
            coords.extend(part if position == 0 else part[1:])
        return coords

    features = []
    for geometry in topo["objects"]["states"]["geometries"]:
        code = FIPS.get(str(geometry.get("id", "")).zfill(2))
        if not code:
            continue
        kind = geometry["type"]
        if kind == "Polygon":
            polygons = [ring(indexes) for indexes in geometry["arcs"]]
        else:
            polygons = [ring(indexes) for polygon in geometry["arcs"] for indexes in polygon]
        features.append((f"US-{code}", geometry["properties"]["name"], polygons))
    return features


def geo_polygons(geometry):
    if geometry["type"] == "Polygon":
        return geometry["coordinates"]
    return [ring for polygon in geometry["coordinates"] for ring in polygon]


def simplify_ring(points, epsilon):
    if len(points) < 4:
        return points

    def distance(point, start, end):
        (x, y), (x1, y1), (x2, y2) = point, start, end
        dx, dy = x2 - x1, y2 - y1
        if dx == dy == 0:
            return math.hypot(x - x1, y - y1)
        t = max(0, min(1, ((x - x1) * dx + (y - y1) * dy) / (dx * dx + dy * dy)))
        return math.hypot(x - (x1 + t * dx), y - (y1 + t * dy))

    def reduce(start, end, out):
        if end <= start + 1:
            return
        limit = -1
        index = -1
        for cursor in range(start + 1, end):
            span = distance(points[cursor], points[start], points[end])
            if span > limit:
                limit, index = span, cursor
        if limit > epsilon:
            reduce(start, index, out)
            out.append(points[index])
            reduce(index, end, out)

    kept = [points[0]]
    reduce(0, len(points) - 1, kept)
    kept.append(points[-1])
    return kept


def load_canada():
    raw = json.loads((GEO / "canada.json").read_text(encoding="utf-8"))
    names = {fold(name): code for name, code in {
        "quebec": "QC", "newfoundland and labrador": "NL", "british columbia": "BC",
        "nunavut": "NU", "northwest territories": "NT", "new brunswick": "NB",
        "nova scotia": "NS", "saskatchewan": "SK", "alberta": "AB",
        "prince edward island": "PE", "yukon territory": "YT", "yukon": "YT",
        "manitoba": "MB", "ontario": "ON",
    }.items()}
    features = []
    for feature in raw["features"]:
        code = names[fold(feature["properties"]["name"])]
        polygons = []
        for ring in geo_polygons(feature["geometry"]):
            epsilon = 0.12 if any(lat > 62 for _, lat in ring) else 0.035
            reduced = simplify_ring([(lon, lat) for lon, lat in ring], epsilon)
            if len(reduced) >= 4:
                polygons.append(reduced)
        features.append((f"CA-{code}", feature["properties"]["name"].replace(" Territory", ""), polygons))
    return features


def fit(polygons, projection, rect, adjust):
    xs, ys = [], []
    for ring in polygons:
        for lon, lat in ring:
            x, y = projection(*adjust(lon, lat))
            xs.append(x)
            ys.append(y)
    minx, maxx, miny, maxy = min(xs), max(xs), min(ys), max(ys)
    left, top, right, bottom = rect
    width, height = maxx - minx or 1, maxy - miny or 1
    scale = min((right - left) / width, (bottom - top) / height)
    # Center inside the rectangle. SVG y grows downward.
    tx = left + ((right - left) - width * scale) / 2 - minx * scale
    ty = top + ((bottom - top) - height * scale) / 2 + maxy * scale
    return {"sx": scale, "sy": -scale, "tx": tx, "ty": ty}


def path_for(polygons, frame, projection, adjust):
    commands = []
    for ring in polygons:
        first = True
        for lon, lat in ring:
            x, y = projection(*adjust(lon, lat))
            sx = frame["tx"] + frame["sx"] * x
            sy = frame["ty"] + frame["sy"] * y
            commands.append(("M" if first else "L") + f"{sx:.1f} {sy:.1f}")
            first = False
        commands.append("Z")
    return "".join(commands)


def centroid(polygons, frame, projection, adjust):
    best = max(polygons, key=lambda ring: abs(sum(
        (ring[i][0] * ring[(i + 1) % len(ring)][1] - ring[(i + 1) % len(ring)][0] * ring[i][1])
        for i in range(len(ring))
    )))
    lon = sum(point[0] for point in best) / len(best)
    lat = sum(point[1] for point in best) / len(best)
    x, y = projection(*adjust(lon, lat))
    return round(frame["tx"] + frame["sx"] * x, 1), round(frame["ty"] + frame["sy"] * y, 1)


def build_atlas():
    features = decode_topology(json.loads((GEO / "states-10m.json").read_text(encoding="utf-8")))
    features.extend(load_canada())
    unknown = [item[0] for item in features if item[0] not in KEEP]
    if unknown:
        raise SystemExit(f"Unexpected regions: {unknown}")
    main_polys = [ring for code, _, polygons in features if code not in INSETS for ring in polygons]
    frames = {}
    main_fit = fit(main_polys, lambda lon, lat: albers_params(MAIN, lon, lat), MAIN_RECT, lambda lon, lat: (lon, lat))
    frames["main"] = {**MAIN, **main_fit}
    for code, params in (("US-AK", ALASKA), ("US-HI", HAWAII), ("US-PR", PUERTO_RICO)):
        polys = [ring for item, _, polygons in features if item == code for ring in polygons]

        def adjust(lon, lat, center=params["lon0"]):
            return (lon - 360 if lon - center > 180 else lon + 360 if center - lon > 180 else lon, lat)

        frames[code] = {**params, **fit(polys, lambda lon, lat, p=params: albers_params(p, lon, lat), INSETS[code], adjust)}
    regions = []
    for code, name, polygons in features:
        frame_key = code if code in INSETS else "main"
        frame = frames[frame_key]
        params = {key: frame[key] for key in ("lon0", "lat0", "lat1", "lat2")}

        def adjust(lon, lat, center=params["lon0"], inset=code in INSETS):
            if not inset:
                return lon, lat
            return (lon - 360 if lon - center > 180 else lon + 360 if center - lon > 180 else lon, lat)

        regions.append({
            "id": code,
            "name": pretty_name(US_CODE_NAMES[code.split("-")[1]] if code.startswith("US-") else name.replace(" Territory", "")),
            "country": code.split("-")[0],
            "d": path_for(polygons, frame, lambda lon, lat, p=params: albers_params(p, lon, lat), adjust),
            "label": list(centroid(polygons, frame, lambda lon, lat, p=params: albers_params(p, lon, lat), adjust)),
        })
    regions.sort(key=lambda item: item["id"])
    atlas = {"viewBox": list(VIEWBOX), "frames": frames, "regions": regions}
    destination = ROOT / "static" / "territory-atlas.json"
    destination.write_text(json.dumps(atlas, separators=(",", ":")), encoding="utf-8")
    print(f"atlas {destination.stat().st_size} bytes, {len(regions)} regions")
    return atlas


def add_city(bucket, region, name, lon, lat, population):
    key = fold(name)
    if len(key) < 2 or not region:
        return
    current = bucket.get(region, {}).get(key)
    if current is None or population > current[2]:
        bucket.setdefault(region, {})[key] = (round(lon, 3), round(lat, 3), int(population))


def build_cities():
    bucket = {}
    archive = zipfile.ZipFile(GEO / "cities15000.zip")
    for line in archive.read("cities15000.txt").decode("utf-8").splitlines():
        parts = line.split("\t")
        country, admin = parts[8], parts[10]
        if country == "US" and admin in FIPS.values():
            region = "US-" + admin
        elif country == "CA":
            abbr = CA_ADMIN.get(admin)
            region = "CA-" + abbr if abbr else ""
        elif country == "PR":
            region = "US-PR"
        else:
            continue
        add_city(bucket, region, parts[1], float(parts[5]), float(parts[4]), int(parts[14] or 0))
        add_city(bucket, region, parts[2], float(parts[5]), float(parts[4]), int(parts[14] or 0))
    # Smaller US places the 15,000-person list misses. Population 0 loses to a GeoNames hit.
    import csv
    with (GEO / "us-cities.csv").open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            code = row["STATE_CODE"]
            if code not in FIPS.values():
                continue
            add_city(bucket, "US-" + code, row["CITY"], float(row["LONGITUDE"]), float(row["LATITUDE"]), 0)
    capitals = {
        "CA-NU": ("Iqaluit", -68.517, 63.747, 7420),
        "CA-NT": ("Yellowknife", -114.372, 62.454, 20340),
        "CA-YT": ("Whitehorse", -135.057, 60.721, 28201),
    }
    for region, (name, lon, lat, population) in capitals.items():
        add_city(bucket, region, name, lon, lat, population)
    payload = {
        region: [[name, lon, lat, pop] for name, (lon, lat, pop) in sorted(cities.items())]
        for region, cities in sorted(bucket.items())
    }
    destination = ROOT / "data" / "cities.json"
    destination.parent.mkdir(exist_ok=True)
    destination.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
    print(f"cities {destination.stat().st_size} bytes, {sum(len(v) for v in payload.values())} names")


if __name__ == "__main__":
    build_atlas()
    build_cities()
