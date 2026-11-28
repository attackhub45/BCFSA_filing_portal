# BCFSA Filing Portal: Databricks database

SQL database for the licensee filing portal, the reviewer portal, the admin portal and the super admin portal. It targets Databricks Unity Catalog with Delta tables, and includes dummy data that behaves the way the prototype does.

## Files

| File | What it does | Checked here |
| --- | --- | --- |
| `01_schema_and_tables.sql` | Catalog, schemas, 27 tables with keys and checks | Yes, locally |
| `03_seed_dummy_data.sql` | Dummy data for every table (generated, do not edit) | Yes, locally |
| `04_gold_analytics.sql` | Analytics tables and views for trends and dashboards | Yes, locally |
| `05_security.sql` | Column masks, row filters and grants for Unity Catalog | No. Test in a dev workspace |
| `06_streaming_live_metrics.sql` | Real-time layer for live trends (Declarative Pipelines) | No. Test in a dev workspace |
| `tools/generate_seed.py` | Regenerates `03` with the same rules as the prototype | Runs |
| `tools/validate_local.py` | Parses all SQL and loads it into a local DuckDB copy | Runs |

## Run order on Databricks

1. Run `01_schema_and_tables.sql`, then `03_seed_dummy_data.sql`, then `04_gold_analytics.sql`, in a SQL warehouse or a notebook attached to Unity Catalog.
2. Run `05_security.sql` only in a dev workspace, after creating the groups it names.
3. Run `06_streaming_live_metrics.sql` as a Declarative Pipeline once the portal writes events to `bronze.filing_event`.

The catalog is `bcfsa_dev`. To use another name, replace it throughout the files.

## Local check (what has been verified)

```powershell
cd "C:\Users\frank\BCFSA - app\database\databricks"
python tools\generate_seed.py 03_seed_dummy_data.sql
python tools\validate_local.py
```

The check parses all 62 statements with the Databricks dialect and runs 54 of them in DuckDB, with no failures. Foreign keys, primary keys, checks and the dummy data all load together. This is a smoke test, not a Databricks run. Delta-only clauses (`USING DELTA`, `CLUSTER BY`, identity options) are stripped for DuckDB only. The files themselves are unchanged.

## Schemas and tables

| Schema | Table | Purpose | Requirements |
| --- | --- | --- | --- |
| admin | `app_user` | Accounts, roles, lock state, password hash | ADM-01, ADM-02, FIL-01 |
| admin | `user_licensee_link` | Which entities a licensee user may file for | FIL-01 |
| filing | `licensee` | Licensed entities (simulated flag for peers) | FIL-01 |
| filing | `report_type`, `reporting_period` | QFR and ANR, with period ends and due dates | REM-01 |
| filing | `config_version`, `field_definition`, `field_visibility`, `reminder_rule` | Versioned field configuration | SUP-01 to SUP-05, REM-03 |
| filing | `return_filing` | One row per return, with current status and lane | FIL-02, FIL-03 |
| filing | `return_version` | Append-only versions, with changed fields | FIL-09, RT-07, NFR-16 |
| filing | `return_value` | Long-form field values per version | FIL-03, SUP-05 |
| filing | `attachment` | Uploads with size limit and scan status | FIL-07 |
| filing | `reminder_sent` | Reminders sent and delivery status | REM-01, REM-04 |
| review | `check_result` | Every rule evaluated on every version | FIL-05, FIL-06, RT-02 |
| review | `flag` | Raised flags and reviewer outcomes | REV-06, RT-08, RT-10 |
| review | `clarification_request`, `clarification_field`, `clarification_change` | Questions, the fields they allow, and what changed | RT-05, RT-06, RT-07, RT-11 |
| review | `decision` | Approve or return decisions | REV-03 |
| review | `fast_track_assessment` | Fast-track eligibility and sampling per version | Prototype fast-track rule |
| assist | `message` | Assistant questions, redacted, with answer codes | BOT-01 to BOT-05 |
| audit | `event` | Append-only audit trail (`delta.appendOnly`) | NFR-09 |
| bronze | `filing_event` | Raw submission events for streaming | RT-01, RT-03 |
| analytics | `filing_fact`, `trend_by_period`, `flag_outcomes_by_rule` | Gold tables for trends and dashboards | ANA-01, ANA-02, RT-10 |
| analytics | `v_peer_benchmark`, `v_clarification_hotspots`, `v_fast_track_sample` | Aggregated views | ANA-03, ANA-05 |

## Dummy data

- **Licensees:** Alder Trust Co. (the licensee used in the prototype) and six simulated peers.
- **Users:** five accounts across the licensee, reviewer, admin and super admin roles. Password hashes are the placeholder `DUMMY-NOT-A-HASH` and will not sign in.
- **Filings:** 22 returns across Q1 to Q4 2026, with 23 versions. Each has nine field values, six rule checks, and a fast-track assessment.

Scenarios the data covers:

| Filing | Scenario |
| --- | --- |
| FIL-102 | Alder Q2, fast-track approved against Q1 |
| FIL-103 | Alder Q3: complaint-rate flag, clarification sent, licensee corrected clients and complaints (version 2) |
| FIL-112 | Delta Q3: complaint spike, flagged, clarification still open |
| FIL-122 | Alder Q4, consistent with Q2, fast-track eligible |
| FIL-110 | Delta Q1 (`filing_id` divisible by 10): would be sampled if it were eligible |

Six reminders (four for Alder, two for Delta) and four assistant messages are also included. One is PII-redacted and refused.

## Decisions to confirm

1. **Long-form values.** Field values are stored one row per field per version. This lets the super admin add or retire fields without changing the schema (SUP-01). The cost is that analytics pivot the values back out, which `04_gold_analytics.sql` does. A wide table would be faster but would need a migration for every configuration change.
2. **Flags are computed by the portal, not the database.** The portal's rule service evaluates each submission and writes the results to `check_result` and `flag`. Streaming does not recalculate them, so the rules live in one place (RT-02, RT-03). This is a design choice; confirm it.
3. **Fast-track sampling.** The 1-in-10 quality sample uses `filing_id` modulo 10. The prototype uses its own display number, so the two will sample different returns. Replace it with a random seeded sample if BCFSA wants that.
4. **Role names.** The database uses `super_admin`. The prototype uses `super`. The app should map between them.
5. **Identity.** Passwords are stored as salted hashes for the prototype only. In production, identity should come from the provider with multi-factor sign-in (NFR-02). Remove the password columns then.
6. **Personal information.** The compliance contact is marked `is_pii`. In `05_security.sql` it is masked for anyone outside `portal_pii_readers`. Gold tables exclude it entirely.
7. **Constraints.** Primary and foreign keys are informational in Databricks, so the portal must enforce them. Checks are enforced. The "complaints resolved cannot exceed received" rule is a hard check in the portal, not a database constraint, because the values are long-form.

## Not verified

- No Databricks workspace was used. Syntax was checked with the Databricks dialect, and the data was loaded into DuckDB.
- `05_security.sql` is unverified. The row-filter subqueries depend on how your workspace evaluates them and on the group names you choose.
- `06_streaming_live_metrics.sql` is unverified. The watermark syntax depends on your runtime version.
- Performance and clustering have not been tested at volume. The peak-deadline target (60 seconds, BRD RT-01) still needs a load test on Databricks.
