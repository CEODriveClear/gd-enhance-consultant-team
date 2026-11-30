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


def seed_if_empty(desk):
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
