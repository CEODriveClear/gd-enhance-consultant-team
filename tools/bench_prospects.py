"""Measure the real HTTP CSV import and dashboard APIs in an isolated CRM.

Run from any checkout. Use --app-dir to benchmark a different checkout.
"""
import argparse
import base64
from contextlib import contextmanager
import csv
import http.client
import json
import math
import os
from pathlib import Path
import secrets
import socket
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time


ROOT = Path(__file__).resolve().parents[1]
AREAS = (
    ("TX", "Dallas"), ("CA", "Los Angeles"), ("NY", "New York"), ("FL", "Miami"),
    ("IL", "Chicago"), ("PA", "Philadelphia"), ("OH", "Columbus"), ("GA", "Atlanta"),
    ("NC", "Charlotte"), ("WA", "Seattle"), ("AZ", "Phoenix"), ("CO", "Denver"),
    ("MA", "Boston"), ("NJ", "Newark"), ("UT", "Salt Lake City"), ("MO", "Kansas City"),
    ("NV", "Las Vegas"), ("VA", "Richmond"), ("MI", "Detroit"), ("IN", "Indianapolis"),
)
NICHES = ("Dental", "Law", "Roofing", "Accounting", "Manufacturing", "Software", "Retail")
COLUMNS = ("full_name", "company", "niche", "email", "city", "state", "country",
           "notes", "email_opt_in", "sms_opt_in")
INSTRUMENT = r"""
import contextlib, json, os, threading
import app
from desk import Settings

current = threading.local()
original_handle = app.Handler.handle_api
original_db = app.Desk.db

def handle_api(self, post):
    current.route = self.headers.get("X-Bench-Trace")
    try:
        return original_handle(self, post)
    finally:
        current.route = None

@contextlib.contextmanager
def db(self, write=False):
    with original_db(self, write) as connection:
        if route := getattr(current, "route", None):
            with open(os.environ["BENCH_TRACE"], "a", encoding="utf-8") as output:
                def record(sql):
                    output.write(json.dumps({"route": route, "sql": sql}) + chr(10))
                connection.set_trace_callback(record)
                try:
                    yield connection
                finally:
                    connection.set_trace_callback(None)
        else:
            yield connection

app.Handler.handle_api = handle_api
app.Desk.db = db
app.load_settings = lambda: Settings(os.environ)
app.main()
"""


def cases():
    segment = {"filters": {"region": ["US-TX"]}}
    campaign = {"channel": "email", "subject": "Benchmark", "body": "A benchmark message."}
    return {
        "state + mission": ("/api/state", None),
        "map": ("/api/prospects", {}),
        "directory": ("/api/prospects", {"directory": True}),
        "search": ("/api/prospects", {"q": "Business 12345"}),
        "territory": ("/api/territory", {"list_id": 0, "options": True}),
        "territory region": ("/api/territory/prospects", {"region": "US-TX", "list_id": 0, "after": 0}),
        "graph page": ("/api/prospect-graph", {"after": 0, "through": 0}),
        "graph search": ("/api/prospect-graph", {"q": "Business 12345"}),
        "segment preview": ("/api/segments/preview", {**segment, "options": False}),
        "segment facets": ("/api/segments/preview", {**segment, "facet": "sub_niche"}),
        "campaign list roster": ("/api/campaigns/contacts", {"channel": "email", "list_id": 1}),
        "campaign audience preview": ("/api/campaigns/preview", {**campaign, **segment}),
    }


class Bench:
    def __init__(self, port, secret):
        self.port = port
        self.headers = {"Authorization": "Basic " + base64.b64encode(("admin:" + secret).encode()).decode(),
                        "X-GD-Request": "1"}

    def request(self, path, data=None, *, upload=None, list_name=None, trace=None):
        headers = dict(self.headers)
        if trace:
            headers["X-Bench-Trace"] = trace
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=180)
        try:
            if upload:
                size = upload.stat().st_size
                if size >= 250_000_000:
                    raise ValueError("Benchmark part exceeds 250 MB")
                headers.update({"Content-Type": "text/csv", "Content-Length": str(size),
                                "X-GD-List": list_name, "X-GD-Consent": "1"})
                with upload.open("rb") as stream:
                    conn.request("POST", path, body=stream, headers=headers)
            elif data is not None:
                headers["Content-Type"] = "application/json"
                conn.request("POST", path, body=json.dumps(data), headers=headers)
            else:
                conn.request("GET", path, headers=headers)
            response = conn.getresponse()
            result = json.loads(response.read())
            if response.status >= 400:
                raise RuntimeError(f"{path} returned HTTP {response.status}: {result.get('error')}")
            return result
        finally:
            conn.close()

    def ready(self, process):
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline and process.poll() is None:
            try:
                if self.request("/health")["service"] == "ok":
                    return
            except OSError:
                time.sleep(.1)
        raise RuntimeError("The benchmark server did not start")

    def import_file(self, file, label, count):
        started = time.perf_counter()
        job = self.request("/api/import-upload", upload=file, list_name=label)["job_id"]
        while True:
            record = next(row for row in self.request("/api/import-jobs")["jobs"] if row["id"] == job)
            if record["status"] == "done":
                if record["records"] != count or record["contact_channels"] != count or record["error_count"]:
                    raise RuntimeError(f"Import did not accept all {count} rows: {record}")
                return time.perf_counter() - started
            if record["status"] == "failed":
                raise RuntimeError(f"Benchmark import failed: {record}")
            time.sleep(.12)


def fixture(path, first, count, state, city):
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(COLUMNS)
        for i in range(first, first + count):
            niche = NICHES[i % len(NICHES)]
            writer.writerow(("", f"Business {i:07}", niche, f"office-{i}@benchmark.example",
                             city, state, "US", f"Sub-industry: {niche} services; Office phone: 555-0100", "no", "no"))


def measure(bench, rounds, trace, rows):
    results = {}
    for name, (path, payload) in cases().items():
        if trace:
            bench.request(path, payload, trace=name)
        timings = []
        for _ in range(rounds):
            start = time.perf_counter()
            result = bench.request(path, payload)
            timings.append(time.perf_counter() - start)
            if name in ("map", "directory", "territory") and result["total"] != rows:
                raise RuntimeError(f"{name} reports {result['total']} prospects. Expected {rows}.")
            if name == "state + mission" and sum(x["email_total"] for x in result["lists"]) != rows:
                raise RuntimeError("Customer list counts do not match the imported email population.")
        results[name] = {"median_seconds": statistics.median(timings),
                         "p95_seconds": sorted(timings)[math.ceil(.95 * len(timings)) - 1]}
    return results


def explain(database, trace, app_dir):
    sys.path.insert(0, str(app_dir.resolve()))
    from geography import region_name
    from segments import COUNTRIES, DEFAULT_VALUES

    bands = {value: index for index, value in enumerate(DEFAULT_VALUES["headcount"])}
    statements = set()
    results = []
    with sqlite3.connect(database.as_uri() + "?mode=ro", uri=True) as db:
        db.create_function("region_label", 1, lambda code: region_name(code) or "No state", deterministic=True)
        db.create_function("country_label", 1, lambda code: COUNTRIES.get(code, "Unassigned"), deterministic=True)
        db.create_function("headcount_rank", 1, lambda value: bands.get(value, len(bands)), deterministic=True)
        for line in trace.read_text().splitlines():
            entry = json.loads(line)
            sql = entry["sql"]
            key = (entry["route"], sql)
            if key in statements or not sql.lstrip().upper().startswith(("SELECT ", "WITH ")):
                continue
            statements.add(key)
            plan = [row[3] for row in db.execute("EXPLAIN QUERY PLAN " + sql)]
            started = time.perf_counter()
            db.execute(sql).fetchall()
            results.append({**entry, "seconds": time.perf_counter() - started, "plan": plan})
    return results


def run(opts):
    with tempfile.TemporaryDirectory(prefix="gd-prospects-bench-", dir=opts.work_dir) as folder:
        work = Path(folder)
        database, trace = work / "benchmark.sqlite3", work / "trace.jsonl"
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            port = reservation.getsockname()[1]
        secret = secrets.token_urlsafe(32)
        # The subprocess loads Settings from this isolated environment. The
        # benchmark uses its own temporary database and reserved .example data.
        env = {"APP_DB": str(database), "APP_HOST": "127.0.0.1", "APP_PORT": str(port),
               "APP_MODE": "live", "PUBLIC_URL": "https://benchmark.example",
               "ADMIN_PASSWORD": secret, "LEADFINDER_PROVIDER": "mock", "BENCH_TRACE": str(trace),
               "PYTHONPATH": str(opts.app_dir.resolve())}
        bench = Bench(port, secret)
        # Override the dotenv loader even if the tested checkout has a .env.
        with (work / "server.log").open("w+") as log:
            server = subprocess.Popen([sys.executable, "-c", INSTRUMENT], cwd=work, env=env, stdout=log, stderr=log)
            try:
                bench.ready(server)
                rows = 0
                import_seconds = 0
                results = []
                for target in opts.rows:
                    while rows < target:
                        state, city = AREAS[(rows // opts.part_rows) % len(AREAS)]
                        count = min(opts.part_rows - rows % opts.part_rows, target - rows)
                        chunk = work / "part.csv"
                        fixture(chunk, rows + 1, count, state, city)
                        import_seconds += bench.import_file(chunk, f"Benchmark {state}", count)
                        chunk.unlink()
                        rows += count
                        print(f"Imported {rows:,} rows", flush=True)
                    with sqlite3.connect(database) as db:
                        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                    info = {"prospects": rows, "import_seconds": import_seconds, "records_per_second": rows / import_seconds,
                            "database_bytes": database.stat().st_size, "bytes_per_record": database.stat().st_size / rows}
                    info["requests"] = measure(bench, opts.runs, opts.explain, rows)
                    if opts.explain:
                        info["query_plans"] = explain(database, trace, opts.app_dir)
                        trace.unlink()
                    results.append(info)
                    print(json.dumps({k: v for k, v in info.items() if k != "query_plans"}, indent=2), flush=True)
                    if opts.output:
                        opts.output.write_text(json.dumps(results, indent=2) + "\n")
            except Exception:
                log.seek(0)
                print(log.read(), file=sys.stderr)
                raise
            finally:
                server.terminate()
                server.wait(timeout=20)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, nargs="+", default=[1_000_000, 5_000_000])
    parser.add_argument("--part-rows", type=int, default=250_000)
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--app-dir", type=Path, default=ROOT)
    parser.add_argument("--work-dir", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--explain", action="store_true")
    opts = parser.parse_args()
    if (min(opts.rows) < 1 or sorted(set(opts.rows)) != opts.rows or opts.runs < 1
            or not 1 <= opts.part_rows <= 500_000):
        parser.error("Choose ascending positive checkpoints, at least one run, and parts of 1–500,000 rows.")
    if hasattr(os, "sched_getaffinity"):
        os.sched_setaffinity(0, sorted(os.sched_getaffinity(0))[:2])
    run(opts)


if __name__ == "__main__":
    main()
