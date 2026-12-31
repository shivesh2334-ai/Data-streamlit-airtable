"""Load the fictional HF study snapshot into a session-local demo store."""
import json
from pathlib import Path

from research_core import Field, Study, Store, ValidationError

FIXTURE = Path(__file__).with_name("heart_failure_synthetic.json")


def load_heart_failure_registry(store):
    """Import the 200 synthetic source rows, never a live database connection."""
    key = "heart_failure"
    if store.records[key]:
        return len(store.records[key])
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    if data.get("synthetic_only") is not True or data.get("schema_version") != 1:
        raise ValidationError("Invalid synthetic heart failure snapshot.")
    fields = tuple(Field(**{**field, "options": tuple(field.get("options", []))})
                   for field in data["fields"])
    rows = data["rows"]
    if len(fields) != 28 or len(rows) != 200:
        raise ValidationError("Unexpected synthetic heart failure snapshot dimensions.")
    study = Study(key, "Heart failure registry",
                  "200 fictional patients from the uploaded synthetic cohort. "
                  "This is a session-local snapshot, not the live Supabase study; "
                  "edits and demo reviews never synchronize to the central database.",
                  fields)
    # Stage the whole import first, so partial validation cannot change the session.
    staged = Store()
    staged.studies[key] = study
    for row in rows:
        if not row["subject_code"].startswith("SYN-HF-"):
            raise ValidationError("Non-synthetic subject code in snapshot.")
        staged.add(key, row["subject_code"], row["visit_code"], row["values"])
    store.studies[key] = study
    store.records[key] = staged.records[key]
    store.audit.extend(staged.audit)
    return len(rows)
