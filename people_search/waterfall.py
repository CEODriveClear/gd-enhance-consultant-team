"""Persist ordered email providers, including disabled steps."""
import json

from .filters import TAXONOMY
from .providers import DEFAULT_FLOW


def steps_for(db):
    row = db.execute("SELECT steps FROM leadfinder_waterfall WHERE workspace=1").fetchone()
    if row:
        return json.loads(row[0])
    return [{"id": provider, "enabled": True} for provider in DEFAULT_FLOW]


def update_steps(db, data):
    steps = data.get("steps")
    identifiers = TAXONOMY["waterfall_provider_ids"]
    if not isinstance(steps, list) or len(steps) > len(identifiers):
        raise ValueError("Choose supported providers.")
    seen = set()
    clean = []
    for step in steps:
        if (not isinstance(step, dict) or not isinstance(step.get("id"), str) or
                step["id"] not in identifiers or step["id"] in seen or type(step.get("enabled")) is not bool):
            raise ValueError("Choose unique providers with a valid on/off setting.")
        seen.add(step["id"])
        clean.append({"id": step["id"], "enabled": step["enabled"]})
    db.execute("""INSERT INTO leadfinder_waterfall(workspace,steps) VALUES(1,?)
                  ON CONFLICT(workspace) DO UPDATE SET steps=excluded.steps""", (json.dumps(clean),))
    return clean
