"""Sample prospects for a fresh demo database.

Live mode never calls this. Rows are opted out, so they cannot be queued for
outreach. Revenue is not invented here: the mission reads payments or a figure
someone enters.
"""

import time

from contacts_csv import ContactRecord, write_contacts

# region, state or province name, city, niche, how many prospects
PLACES = [
    ("US", "California", "Los Angeles", "med spa", 8),
    ("US", "California", "San Francisco", "legal", 4),
    ("US", "California", "San Diego", "fitness", 3),
    ("US", "Texas", "Houston", "hvac", 6),
    ("US", "Texas", "Dallas", "roofing", 4),
    ("US", "Texas", "Austin", "med spa", 3),
    ("US", "Florida", "Miami", "med spa", 5),
    ("US", "Florida", "Orlando", "fitness", 3),
    ("US", "Florida", "Tampa", "hvac", 2),
    ("US", "New York", "New York", "legal", 6),
    ("US", "New York", "Buffalo", "hvac", 2),
    ("US", "Illinois", "Chicago", "legal", 4),
    ("US", "Georgia", "Atlanta", "roofing", 3),
    ("US", "Washington", "Seattle", "fitness", 3),
    ("US", "Arizona", "Phoenix", "hvac", 3),
    ("US", "Colorado", "Denver", "roofing", 2),
    ("US", "Massachusetts", "Boston", "legal", 3),
    ("US", "Pennsylvania", "Philadelphia", "dental", 2),
    ("US", "Ohio", "Columbus", "hvac", 2),
    ("US", "Michigan", "Detroit", "roofing", 2),
    ("US", "North Carolina", "Charlotte", "med spa", 2),
    ("US", "Tennessee", "Nashville", "fitness", 2),
    ("US", "Nevada", "Las Vegas", "med spa", 2),
    ("US", "Oregon", "Portland", "dental", 2),
    ("US", "Minnesota", "Minneapolis", "dental", 2),
    ("US", "Wisconsin", "Milwaukee", "hvac", 1),
    ("US", "Missouri", "Kansas City", "roofing", 2),
    ("US", "Maryland", "Baltimore", "legal", 1),
    ("US", "Indiana", "Indianapolis", "hvac", 1),
    ("US", "Virginia", "Virginia Beach", "fitness", 2),
    ("US", "New Jersey", "Newark", "legal", 2),
    ("US", "Alabama", "Birmingham", "roofing", 1),
    ("US", "Alaska", "Anchorage", "hvac", 1),
    ("US", "Arkansas", "Little Rock", "dental", 1),
    ("US", "Connecticut", "Hartford", "legal", 1),
    ("US", "Delaware", "Wilmington", "legal", 1),
    ("US", "District of Columbia", "Washington", "legal", 2),
    ("US", "Hawaii", "Honolulu", "fitness", 2),
    ("US", "Idaho", "Boise", "roofing", 1),
    ("US", "Iowa", "Des Moines", "hvac", 1),
    ("US", "Kansas", "Wichita", "roofing", 1),
    ("US", "Kentucky", "Louisville", "dental", 1),
    ("US", "Louisiana", "New Orleans", "med spa", 2),
    ("US", "Maine", "Portland", "roofing", 1),
    ("US", "Mississippi", "Jackson", "hvac", 1),
    ("US", "Montana", "Billings", "roofing", 1),
    ("US", "Nebraska", "Omaha", "dental", 1),
    ("US", "New Hampshire", "Manchester", "hvac", 1),
    ("US", "New Mexico", "Albuquerque", "roofing", 1),
    ("US", "North Dakota", "Fargo", "hvac", 1),
    ("US", "Oklahoma", "Oklahoma City", "roofing", 2),
    ("US", "Oklahoma", "Tulsa", "hvac", 1),
    ("US", "Rhode Island", "Providence", "legal", 1),
    ("US", "South Carolina", "Charleston", "med spa", 1),
    ("US", "South Dakota", "Sioux Falls", "dental", 1),
    ("US", "Utah", "Salt Lake City", "fitness", 2),
    ("US", "Vermont", "Burlington", "legal", 1),
    ("US", "West Virginia", "Charleston", "hvac", 1),
    ("US", "Wyoming", "Cheyenne", "roofing", 1),
    ("US", "Puerto Rico", "San Juan", "fitness", 1),
    ("CA", "Ontario", "Toronto", "legal", 6),
    ("CA", "Ontario", "Ottawa", "dental", 3),
    ("CA", "Quebec", "Montreal", "med spa", 5),
    ("CA", "Quebec", "Quebec City", "fitness", 2),
    ("CA", "British Columbia", "Vancouver", "roofing", 4),
    ("CA", "British Columbia", "Victoria", "dental", 2),
    ("CA", "Alberta", "Calgary", "hvac", 3),
    ("CA", "Alberta", "Edmonton", "roofing", 2),
    ("CA", "Manitoba", "Winnipeg", "hvac", 2),
    ("CA", "Saskatchewan", "Saskatoon", "roofing", 1),
    ("CA", "Saskatchewan", "Regina", "dental", 1),
    ("CA", "Nova Scotia", "Halifax", "legal", 2),
    ("CA", "New Brunswick", "Moncton", "hvac", 1),
    ("CA", "Newfoundland and Labrador", "St. John's", "fitness", 1),
    ("CA", "Prince Edward Island", "Charlottetown", "dental", 1),
    ("CA", "Yukon", "Whitehorse", "roofing", 1),
    ("CA", "Northwest Territories", "Yellowknife", "hvac", 1),
    ("CA", "Nunavut", "Iqaluit", "legal", 1),
]

FIRST = ["Avery", "Jordan", "Riley", "Quinn", "Morgan", "Casey", "Skyler", "Reese", "Parker", "Rowan",
         "Harper", "Elliot", "Sage", "Finley", "Emerson", "Dakota", "Shawn", "Alex", "Taylor", "Cameron"]
LAST = ["Nguyen", "Patel", "Garcia", "Brooks", "Kim", "Singh", "Cohen", "Diaz", "Walsh", "Okeke",
        "Chen", "Rossi", "Ali", "Berg", "Silva", "Murphy", "Khan", "Sato", "Novak", "Ibrahim"]
LISTS = {"med spa": "Clinics", "dental": "Clinics", "fitness": "Clinics",
         "roofing": "Home services", "hvac": "Home services", "legal": "Professional firms"}
STAGES = ["new", "new", "new", "attempted", "attempted", "engaged", "qualified", "booked", "won", "lost"]


BOOK_URL = "https://example.test/book"
PRICING_URL = "https://example.test/pricing"


def seed_engagement(desk, stamp=None):
    """One sequence campaign and one Studio run with realistic opens, clicks, Apple-proxy opens and bot hits.

    Idempotent: does nothing when any campaign or bulk run already exists.
    """
    stamp = int(stamp or time.time())
    with desk.db() as db:
        if db.execute("SELECT (SELECT COUNT(*) FROM campaigns)+(SELECT COUNT(*) FROM bulk_runs)").fetchone()[0]:
            return 0
    sent = stamp - 30 * 3600
    with desk.db(True) as db:
        contacts = []
        for n in range(1, 21):
            cur = db.execute(
                "INSERT INTO contacts(channel,address,name,opted_in,consent_source,consent_at) "
                "VALUES ('email',?,?,1,'demo','2026-01-01')",
                (f"engage.{n}@example.test", f"{FIRST[n % len(FIRST)]} {LAST[n % len(LAST)]}"))
            contacts.append(cur.lastrowid)
        campaign = db.execute(
            """INSERT INTO campaigns(request_id,name,channel,subject,body,followup,delay_hours,auto_reply,
                                     auto_payment,created)
               VALUES ('demo-engagement','Spring outreach (demo)','email','A quick idea for {company}',
                       'Hi {first_name}, book a call: ' || ?,'',72,0,0,?)""", (BOOK_URL, sent)).lastrowid
        run = db.execute(
            """INSERT INTO bulk_runs(request_id,name,audience,messages,starts,created,eligible,status,finished,
                                     accepted,delivered)
               VALUES ('demo-engagement-run','Studio newsletter (demo)','{}','[{"subject":"Hi","body":"x"}]',
                       ?,?,10,'done',?,10,10)""", (sent, sent, sent)).lastrowid

        def event(ref, contact, kind, offset, *, idx=None, agent="human", reason="", variant="A",
                  campaign_id=None, run_id=None):
            db.execute(
                """INSERT INTO email_events(ref,contact_id,campaign_id,bulk_run_id,step,variant,kind,link_idx,at,
                                            agent,agent_reason)
                   VALUES (?,?,?,?,0,?,?,?,?,?,?)""",
                (ref, contact, campaign_id, run_id, variant, kind, idx, sent + offset, agent, reason))

        # Sequence: 10 sent (A/B). Behaviour per index: 0-4 opened, 0-1 clicked, 5-6 Apple proxy, 7 scanner, 8-9 silent.
        for i, contact in enumerate(contacts[:10]):
            variant = "A" if i % 2 == 0 else "B"
            mid = db.execute(
                """INSERT INTO messages(contact_id,campaign_id,kind,body,status,due,created,updated,send_attempted,
                                        step,variant,delivery,track_ref)
                   VALUES (?,?,'initial','Hi','accepted',?,?,?,?,0,?,'delivered','')""",
                (contact, campaign, sent, sent, sent, sent, variant)).lastrowid
            ref = f"m{mid}"
            db.execute("UPDATE messages SET track_ref=? WHERE id=?", (ref, mid))
            db.execute("INSERT INTO email_links(ref,idx,url,label) VALUES (?,0,?,'Book a call')", (ref, BOOK_URL))
            db.execute("INSERT INTO email_links(ref,idx,url,label) VALUES (?,1,?,'See pricing')", (ref, PRICING_URL))
            db.execute("INSERT INTO email_links(ref,idx,url,label) VALUES (?,999,?,'')", (ref, "https://example.test/"))
            kw = {"campaign_id": campaign, "variant": variant}
            if i < 5:
                event(ref, contact, "open", 600 + i * 1800, **kw)
                if i % 3 == 0:
                    event(ref, contact, "open", 9000 + i * 600, **kw)
            if i < 2:
                event(ref, contact, "click", 900 + i * 1800, idx=i, **kw)
            if i in (5, 6):
                event(ref, contact, "open", 5, agent="proxy", reason="apple_mpp", **kw)
            if i == 7:
                event(ref, contact, "click", 3, idx=0, agent="bot", reason="too_fast", **kw)
                event(ref, contact, "click", 3, idx=999, agent="bot", reason="honeypot", **kw)
        # Studio run: 10 sent, 4 opened, 2 clicked, 1 scanner.
        for i, contact in enumerate(contacts[10:]):
            attempt = db.execute(
                """INSERT INTO bulk_attempts(run_id,contact_id,step,tried,status,delivery,variant)
                   VALUES (?,?,0,?,'accepted','delivered','A')""", (run, contact, sent)).lastrowid
            ref = f"b{attempt}"
            db.execute("""INSERT INTO messages(contact_id,bulk_run_id,kind,body,status,due,created,updated,source_id,
                                               track_ref,step,variant,delivery,send_attempted)
                          VALUES (?,?,'initial','Hi','accepted',?,?,?,?,?,0,'A','delivered',?)""",
                       (contact, run, sent, sent, sent, f"bulk-attempt:{attempt}", ref, sent))
            db.execute("INSERT INTO email_links(ref,idx,url,label) VALUES (?,0,?,'Read the newsletter')",
                       (ref, "https://example.test/news"))
            kw = {"run_id": run}
            if i < 4:
                event(ref, contact, "open", 1200 + i * 2400, **kw)
            if i < 2:
                event(ref, contact, "click", 1500 + i * 2400, idx=0, **kw)
            if i == 4:
                event(ref, contact, "open", 8, agent="bot", reason="scanner_ua", **kw)
    return 2


def seed_if_empty(desk):
    seed_engagement(desk)
    with desk.db() as db:
        if db.execute("SELECT COUNT(*) FROM prospects").fetchone()[0]:
            return 0
    people = []
    serial = 1
    for country, state, city, niche, count in PLACES:
        for _ in range(count):
            name = f"{FIRST[serial % len(FIRST)]} {LAST[(serial // len(FIRST)) % len(LAST)]}"
            people.append({
                "name": name, "city": city, "state": state, "country": "Canada" if country == "CA" else "United States",
                "niche": niche, "list": LISTS[niche],
                "company": f"{city} {niche.title()}",
                "email": f"sample.{serial}@example.test",
            })
            serial += 1
    # One record with no usable place, so the map can explain unlocated prospects.
    people.append({
        "name": "Remote Sample", "city": "", "state": "", "country": "", "niche": "legal",
        "list": "Professional firms", "company": "Unlocated Sample Co",
        "email": f"sample.{serial}@example.test",
    })
    grouped = {}
    for person in people:
        grouped.setdefault(person["list"], []).append(person)
    with desk.db(True) as db:
        for list_name, members in grouped.items():
            records = []
            for person in members:
                location = ", ".join(part for part in (person["city"], person["state"], person["country"]) if part)
                records.append(ContactRecord(
                    person["name"], person["company"],
                    (("email", person["email"], person["name"].split()[0], False, "", ""),),
                    person["niche"], location, person["city"], person["state"], person["country"],
                ))
            write_contacts(db, list_name, records)
        stamp = int(time.time())
        ids = [row["id"] for row in db.execute("SELECT id FROM prospects ORDER BY id")]
        for index, prospect_id in enumerate(ids):
            stage = STAGES[index % len(STAGES)]
            if stage != "new":
                db.execute("UPDATE prospects SET stage=? WHERE id=?", (stage, prospect_id))
            if index % len(STAGES) in {3, 4, 5, 6, 7, 8}:
                outcome = "voicemail" if stage == "attempted" else "connected"
                db.execute(
                    """INSERT INTO prospect_events(prospect_id,kind,value,note,created)
                       VALUES (?,'call',?,?,?)""",
                    (prospect_id, outcome, "Sample call for the territory demo.", stamp),
                )
    return len(people)
