# EMC Clinical Research Data Studio

Streamlit research workspace evolved from Data-streamlit-airtable. The original AMR registry schema and entry point (`airtable_streamlit_app.py`) remain supported; the original implementation is available in Git history.

**Release status: synthetic research prototype, NOT approved for real patients, real clinical research records, or clinical decision-making.** No clinical validation, production security certification or regulatory compliance is claimed. Demo data and custom studies live in each Streamlit session only; refreshing may start a new session. No real database is needed in demo mode.

## Run locally

Python 3.11 recommended.

```bash
python -m venv .venv
# macOS/Linux:
source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
streamlit run airtable_streamlit_app.py
```

The default Heart failure registry initializes the uploaded fictional cohort (200 records, 28 variables, all drafts) from the bundled synthetic snapshot. This static snapshot is independent of the persistent Supabase study: local demo edits and review actions never synchronize. The AMR demo still initializes 125 synthetic records (100 marked reviewed in demo); the hypertension template remains available. Use **Overview → Generate 125 synthetic records** on an empty study. For own studies, use Study builder, define variables before data entry, and choose the study in the sidebar.

## Modules

- Study builder: required/optional integer, number, category, binary, date and text variables; numeric bounds, sections, unique keys. Schemas are fixed after creation in this prototype.
- Data collection: subject/visit codes, deliberate values, Unknown/Not tested states, CSV template and atomic imports; synthetic-only confirmation. The import format is a separate format from the export format.
- Dataset manager: subject/visit and review-status filters, revision checks, edits, review resets after edits.
- Quality & review: per-variable completeness/invalid values, draft queue and session audit events.
- Research analytics: cohort filters, binary denominators based on known values, category distributions and numeric summaries.
- ML laboratory: simple logistic regression and majority-class comparator on reviewed synthetic binary outcomes, grouped subject-level holdout, train-only preprocessing, fixed seed. No prediction endpoint, no model export, no clinical performance assertion.
- Export centre: reviewed-only default, CSV/JSON downloads and data dictionary/manifest with SHA-256 content hash. JSON preserves values; CSV neutralizes spreadsheet formula-like values. Free text excluded by default. Manifest timestamps are generated on render; hash is over canonical exported data rows (not CSV file bytes).

Built-in age and measurement bounds are illustrative protocol checks, not clinical treatment thresholds. The demo review and audit trail are **not authenticated or tamper-evident**. Subject codes must be fictional, not hashed or actual patient IDs.

## Optional Airtable staging integration

Airtable mode is disabled by default. Only use a dedicated synthetic test base, never a production base. First configure Streamlit deployment access restrictions, then place the following in deployment secrets (or a **local, ignored** `.streamlit/secrets.toml`, copied from `.streamlit/secrets.example.toml`):

```toml
ENABLE_AIRTABLE_STAGING = true
ENABLE_AIRTABLE_STAGING_WRITES = false
STAGING_ACCESS_PASSWORD = "replace-with-strong-unique-password"
AIRTABLE_BASE_ID = "app..."
AIRTABLE_TABLE_NAME = "Patient_Records"
AIRTABLE_PAT = "pat..."
```

Use Airtable Personal Access Tokens with only necessary scopes on the dedicated staging base. For read-only mode use record-read permissions; add record-write scope only if authorized and enable the writes flag. The shared staging access password is an extra demo gate, **not a production identity provider**. Do not expose a publicly reachable staging instance.

The original AMR field names are preserved: `Age`, `Gender`, `Species`, `Rectal_CPE_Pos`, `Setting`, `Acquisition`, `BSI_Source`, `CHF`, `CKD`, `Tumor`, `Diabetes`, `Immunosuppressed`, `CR`, `BLBLI_R`, `FQR`, `GC3_R`, `Notes`, `Created_At`. Legacy binary single-select options are string "0" and "1". Unknown/not-tested values are omitted rather than incorrectly written as "0". Do not repurpose the staging table for actual research; unknown and not-tested are distinct in demo but represented as absent in this legacy adapter.

Test connection/refresh is explicit, follows all pagination offsets, has request timeouts and bounded GET retries; an unsuccessful page blocks the entire result. Credentials and raw server errors are not shown. Writes are opt-in and never automatically retried, and the same submission is guarded within a session. Legacy staging mode has no persistent unique subject/visit key; exactly-once writes cannot be assured. If a result is ambiguous, inspect the staging base before a manual retry. Existing staging fields are not automatically migrated or deleted. App-level staging edit/delete is intentionally not exposed.

## Automated verification

```bash
python -m compileall -q research_core.py airtable_backend.py ml_lab.py airtable_streamlit_app.py
python -m unittest discover -s tests -v
```

CI installs pinned dependencies and runs pure-core tests, injected Airtable transport tests, and Streamlit AppTest smoke checks. No test uses actual credentials or a live database.

## Production roadmap / release gates

1. Validate UI and staging deployment with synthetic records and separate authorized credentials.
2. Define study protocols, governed data dictionary, consent/de-identification approach, data retention, ethics and institutional approvals. Verify relevant requirements with responsible privacy/compliance personnel.
3. Provision a separate database only after approval (e.g. Supabase PostgreSQL with row-level security). Implement institutional SSO, per-study permissions, secure persistent study/record storage, unique constraints, immutable audit history, backups, disaster recovery and controlled migration.
4. Add authenticated investigator/reviewer roles, validation rules, versioned exports, protocol approval, deduplication review, access/export logs and monitoring. Until these are verified, use synthetic data only.
5. Expand analytics and ML validation with study-appropriate statistical plans, a locked external validation set, independent clinical review and approved dataset sharing.

No production Airtable base or Supabase project is created or changed by this release.

## Central Supabase research workspace (persistent synthetic test environment)

A dedicated Supabase PostgreSQL project in Mumbai was authorized for synthetic
research testing. The SQL migration files in `database/` create the protected
schema; `verify_permissions.sql` contains rollback-only SQL permission tests.
The project is separate from EMC Rx Templates and all existing projects.

Set deployment secrets (the project URL and publishable key are obtained from
Supabase Settings → API Keys; do not use a secret or service-role key):

```toml
ENABLE_SUPABASE_WORKSPACE = true
SUPABASE_URL = "https://uefzdzagsryuflramqcq.supabase.co"
SUPABASE_PUBLISHABLE_KEY = "sb_publishable_..."
```

Choose **Supabase research workspace** in Streamlit. The demo workspace remains
independent and is not automatically migrated.

### Initial administrator and investigator onboarding

1. In the dedicated project's Authentication → Users page, invite the intended
   administrator. The user must confirm their account and configure a password
   using the authorized Auth workflow; never share a password in chat.
2. With exactly one intended, confirmed user, run `database/bootstrap_admin.sql`
   as the database owner after substituting the administrator's email. This is a
   one-time bootstrap that refuses to run if an active administrator exists.
3. The administrator signs into Streamlit, approves additional confirmed user
   UUIDs in Administration, and assigns their study-specific roles. Clinician
   verification is an administrator-attested flag, not automated credential
   verification. Admin accounts cannot modify their own authorization; appoint
   a second administrator for separation of duties and recovery.

| Role | Permissions |
|---|---|
| Administrator | Approve/disable accounts, attest clinician status, assign/revoke study roles, view study metadata/audit. No automatic record access. |
| Investigator | Create a study when enabled, collect/edit/submit drafts, reopen approved records with reason, inspect history, publish reviewed releases. |
| Data-entry operator | View assigned study records, add/edit drafts and submit for review; no approval, protected history or dataset publication. |
| Clinician reviewer | Independently approve/return submitted records; review history and export assigned releases. Must have administrator-verified clinician flag; cannot review own created/edited/submitted records. |

### Durable workflow

Each change runs through a checked database transaction and appends a record
revision plus audit event. Server-side schema checks, unique study/subject/visit
identity and expected-revision checks prevent common invalid or conflicting
writes. Reviewer decisions record Auth UUID, time, revision and note. A dataset
release references immutable approved record revisions, stores a SHA-256
content digest and re-verifies it on export. Reopening/correcting a record does
not change an older release. The cloud UI reads fresh data each interaction and
has a refresh action; synchronization is not realtime/offline. The DB role
has SELECT grants only, with mutation functions restricted to authenticated
users and independently authorized inside a private schema. RLS covers all
nine data tables. Session expiry/revocation checks and approved accounts are
database-enforced; no user-editable Auth metadata authorizes a role.

### Current release gates

This is **synthetic staging**, not production clearance. No real data import
is authorized. The prototype uses an explicit SYN- subject code and forbids
common identifying field names, which is not comprehensive de-identification.
Schema version 1 is immutable; new schema evolution UI, central bulk CSV
migration and cloud ML training are future features. The existing synthetic
demo retains its builder, CSV import, and ML lab. Audit history is append-only
for application users, not cryptographically tamper-proof against database
owners. The export event records preparation, not physical download; arbitrary
authorized SELECTs do not generate custom export events. Institutional SSO/MFA,
credential verification, independent security testing, backup/PITR drills,
retention policies and ethics/privacy approvals are remaining production gates.

The cloud adapter uses the Auth REST endpoint and Supabase Data API directly
with HTTPS and per-session short-lived access tokens; no service-role secret
or shared client cache, no extra package dependency. Login uses email/password
and a confirmed approved account. The UI is not publicly deployed by this
upgrade; configure a private Streamlit deployment after administrator onboarding.
