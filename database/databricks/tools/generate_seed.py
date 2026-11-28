#!/usr/bin/env python3
"""Generate deterministic dummy seed data for the BCFSA filing portal.

Writes Databricks SQL (INSERT statements only) to stdout.

    python tools/generate_seed.py ../03_seed_dummy_data.sql    (run from database/databricks)

The business rules mirror prototype/index.html so the dummy data behaves the
same way the prototype does:
  * hard checks block submission (required fields, net income reconciles,
    complaints resolved <= complaints received);
  * flag rules raise flags but never block (revenue move > 40%, complaint
    rate > 2%, expense ratio outside 20-98%);
  * fast-track: each figure within 15% of the last approved return, contact
    unchanged, no flags; every 10th eligible return is a quality sample that
    still goes to full review.

Dummy data only. Every licensee except Alder Trust Co. is simulated, and every
user password hash is a placeholder that will not authenticate.
"""
import datetime as dt
import json
import random

random.seed(42)
CAT = "bcfsa_dev"
FT_BAND = 0.15
FT_SAMPLE_EVERY = 10
PLACEHOLDER_HASH = "DUMMY-NOT-A-HASH"


# ---------------------------------------------------------------- SQL helpers
def q(v):
    """Render a Python value as a Databricks SQL literal."""
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, dt.datetime):
        return f"TIMESTAMP '{v:%Y-%m-%d %H:%M:%S}'"
    if isinstance(v, dt.date):
        return f"DATE '{v:%Y-%m-%d}'"
    if isinstance(v, list):
        return "array(" + ", ".join(q(x) for x in v) + ")"
    return "'" + str(v).replace("'", "''") + "'"


def insert(table, cols, rows):
    if not rows:
        return ""
    head = f"INSERT INTO {CAT}.{table} ({', '.join(cols)}) VALUES"
    body = ",\n".join("  (" + ", ".join(q(x) for x in r) + ")" for r in rows)
    return f"{head}\n{body};\n\n"


def ts(s):
    return dt.datetime.fromisoformat(s)


# ---------------------------------------------------------------- reference data
LICENSEES = [  # id, legal name, licence number, is_simulated
    (1, "Alder Trust Co.", "LIC-1001", False),
    (2, "Birch Ridge Credit", "LIC-1002", True),
    (3, "Cedar Point Trust", "LIC-1003", True),
    (4, "Delta Insurance Ltd", "LIC-1004", True),
    (5, "Ember Lending Co", "LIC-1005", True),
    (6, "Fjord Capital", "LIC-1006", True),
    (7, "Granite Mutual", "LIC-1007", True),
]

USERS = [  # id, username, full name, role, scope, active, locked, failed, mfa, created
    (1, "alder.lead", "Alder Finance Lead", "licensee", "Alder Trust Co.", True, False, 0, True, "2026-01-10 09:00:00"),
    (2, "priya.shah", "Priya Shah", "reviewer", "Trust and lending returns", True, False, 0, True, "2026-01-10 09:05:00"),
    (3, "marc.levesque", "Marc Lévesque", "admin", "All accounts", True, False, 0, True, "2026-01-10 09:10:00"),
    (4, "super.admin", "Platform owner", "super_admin", "All fields and rules", True, False, 0, True, "2026-01-10 09:15:00"),
    (5, "jo.tanaka", "Jo Tanaka", "reviewer", "Insurance returns", True, False, 0, False, "2026-02-02 10:30:00"),
]

REPORT_TYPES = [  # id, code, name, frequency
    (1, "QFR", "Quarterly financial return", "quarterly"),
    (2, "ANR", "Annual compliance return", "annual"),
]

PERIODS = [  # id, report type, period end, label
    (1, 1, dt.date(2026, 3, 31), "Q1 2026"),
    (2, 1, dt.date(2026, 6, 30), "Q2 2026"),
    (3, 1, dt.date(2026, 9, 30), "Q3 2026"),
    (4, 1, dt.date(2026, 12, 31), "Q4 2026"),
    (5, 2, dt.date(2026, 12, 31), "Annual 2026"),
]

# key, label, data type, help text, pii, required, value column
FIELDS = [
    ("entity", "Licensee entity name", "text", "Legal name of the licensed entity, as on the licensing register.", False, True),
    ("period", "Period end date", "date", "Last day of the reporting quarter.", False, True),
    ("revenue", "Total revenue (CAD)", "decimal", "All revenue earned in the period, before expenses.", False, True),
    ("expenses", "Total expenses (CAD)", "decimal", "All operating expenses in the period.", False, True),
    ("netReported", "Net income reported (CAD)", "decimal", "Revenue minus expenses. Must equal the two fields above.", False, True),
    ("clients", "Active client accounts", "integer", "Accounts open at period end.", False, True),
    ("complaintsRec", "Complaints received", "integer", "Complaints received during the period.", False, True),
    ("complaintsRes", "Complaints resolved", "integer", "Complaints closed during the period. Cannot exceed complaints received.", False, True),
    ("contact", "Compliance contact email", "email", "Personal information. Kept in the filing record only; the help assistant never sees it.", True, True),
]
LABEL = {k: lab for k, lab, _, _, _, _ in FIELDS}
FIELD_HELP_V2 = {k: h for k, _, _, h, _, _ in FIELDS}
FIELD_HELP_V2["expenses"] = "All operating expenses in the period, excluding amounts recovered from clients."

CONFIG = [  # version, published_at, published_by, note
    (1, ts("2026-01-15 10:00:00"), 4, "Initial configuration"),
    (2, ts("2026-08-01 09:30:00"), 4, "Reminder schedule changed to add 21 days; expenses help text updated"),
]
REMINDERS = {1: [30, 14, 7, 1], 2: [30, 21, 14, 7, 1]}


def config_for(sub_time):
    return 2 if sub_time >= ts("2026-08-01 09:30:00") else 1


def slug(name):
    return "".join(ch for ch in name.lower() if ch.isalpha())


# ---------------------------------------------------------------- filings
def peer_values(lic_id, name, period_no):
    base_rev = random.Random(lic_id * 97).randint(600_000, 1_900_000)
    growth = {1: 1.0, 2: 1.03, 3: 1.06}[period_no]
    rev = round(base_rev * growth * random.uniform(0.96, 1.04))
    exp = round(rev * random.uniform(0.62, 0.90))
    clients = round(random.Random(lic_id * 131).randint(1500, 8000) * growth)
    rec = int(clients * random.uniform(0.004, 0.015))
    if lic_id == 4 and period_no == 3:  # Delta: complaint spike, the open clarification in the sample
        rec = int(clients * 0.04)
    res = random.randint(max(0, int(rec * 0.8)), rec)
    return {"entity": name, "period": PERIODS[period_no - 1][2], "revenue": rev, "expenses": exp,
            "netReported": rev - exp, "clients": clients, "complaintsRec": rec, "complaintsRes": res,
            "contact": f"filings@{slug(name)}.example"}


ALDER = "Alder Trust Co."
ALDER_CONTACT = "compliance@alder.example"
FILINGS = []  # dicts: fid, lic, period_no, versions[{values, submitted_at, submitted_by}], status, decided


def add(fid, lic, period_no, versions, status, decided=None):
    FILINGS.append({"fid": fid, "lic": lic, "period_no": period_no, "versions": versions,
                    "status": status, "decided": decided})


def alder_vals(period_no, rev, exp, clients, rec, res):
    return {"entity": ALDER, "period": PERIODS[period_no - 1][2], "revenue": rev, "expenses": exp,
            "netReported": rev - exp, "clients": clients, "complaintsRec": rec, "complaintsRes": res,
            "contact": ALDER_CONTACT}


add(101, 1, 1, [{"values": alder_vals(1, 1_100_000, 830_000, 4000, 36, 35), "submitted_at": ts("2026-04-20 10:12:00"), "submitted_by": 1}],
    "approved", {"at": ts("2026-04-29 14:00:00"), "by": 2, "decision": "approved"})
add(102, 1, 2, [{"values": alder_vals(2, 1_200_000, 900_000, 4200, 40, 38), "submitted_at": ts("2026-07-21 09:40:00"), "submitted_by": 1}],
    "approved", {"at": ts("2026-07-30 15:20:00"), "by": 2, "decision": "approved"})
v1_q3 = alder_vals(3, 1_350_000, 1_020_000, 2100, 61, 58)
v2_q3 = dict(v1_q3, clients=2400, complaintsRec=59)
add(103, 1, 3, [
    {"values": v1_q3, "submitted_at": ts("2026-10-08 16:05:00"), "submitted_by": 1},
    {"values": v2_q3, "submitted_at": ts("2026-10-14 16:40:00"), "submitted_by": 1},
], "resubmitted_under_review")

fid = 104
for lic_id, name, _, _ in LICENSEES[1:]:
    for period_no in (1, 2, 3):
        sub_at = PERIODS[period_no - 1][2] + dt.timedelta(days=random.randint(18, 28))
        sub_at = dt.datetime.combine(sub_at, dt.time(10 + random.randint(0, 6), random.randint(0, 59)))
        vals = peer_values(lic_id, name, period_no)
        if period_no < 3:
            status, decided = "approved", {"at": sub_at + dt.timedelta(days=9), "by": 2 if lic_id % 2 == 0 else 5, "decision": "approved"}
        elif lic_id == 4:
            status, decided = "awaiting_licensee_response", None
        else:
            status, decided = "under_review", None
        add(fid, lic_id, period_no, [{"values": vals, "submitted_at": sub_at, "submitted_by": None}], status, decided)
        fid += 1

# Alder Q4, consistent with its last approved return (Q2), so it is fast-track eligible.
add(fid, 1, 4, [{"values": alder_vals(4, 1_250_000, 930_000, 4000, 45, 44),
                 "submitted_at": ts("2027-01-05 11:20:00"), "submitted_by": 1}], "under_review")
ALDER_Q4_FID = fid

# ---------------------------------------------------------------- rule engine (mirrors the prototype)
RULE_META = {
    "HC-REQ": ("hard", "All required fields are present"),
    "HC-NET": ("hard", "Net income reported equals revenue minus expenses"),
    "HC-COMPL": ("hard", "Complaints resolved do not exceed complaints received"),
    "FL-REV": ("flag", ""),
    "FL-CMP": ("flag", ""),
    "FL-EXP": ("flag", ""),
}


def evaluate(values, prev_values, prev_period_label):
    """Return {rule_code: (outcome, message)} for one version."""
    v = values
    out = {"HC-REQ": ("pass", RULE_META["HC-REQ"][1])}
    out["HC-NET"] = ("pass", RULE_META["HC-NET"][1]) if abs(v["revenue"] - v["expenses"] - v["netReported"]) <= 0.5 \
        else ("fail", "Net income reported must equal revenue minus expenses.")
    out["HC-COMPL"] = ("pass", RULE_META["HC-COMPL"][1]) if v["complaintsRes"] <= v["complaintsRec"] \
        else ("fail", "Complaints resolved cannot exceed complaints received.")
    if prev_values and prev_values["revenue"] > 0:
        ch = (v["revenue"] - prev_values["revenue"]) / prev_values["revenue"]
        out["FL-REV"] = ("raised", f"Revenue moved {round(ch * 100)}% from the last return ({prev_period_label})") \
            if abs(ch) > 0.4 else ("pass", "Revenue within 40% of the last return")
    else:
        out["FL-REV"] = ("pass", "No earlier return to compare")
    rate = v["complaintsRec"] / v["clients"] if v["clients"] else 0
    out["FL-CMP"] = ("raised", f"Complaint rate {rate * 100:.1f}% is above the 2.0% threshold") if rate > 0.02 \
        else ("pass", "Complaint rate within threshold")
    ratio = v["expenses"] / v["revenue"] if v["revenue"] else 0
    out["FL-EXP"] = ("raised", f"Expense ratio {round(ratio * 100)}% is outside 20–98%") if (ratio < 0.2 or ratio > 0.98) \
        else ("pass", "Expense ratio within range")
    return out


# Evaluate in submission order so each version sees the previous return.
CHECK_ROWS, FLAG_ROWS, FT_ROWS, VALUE_ROWS, VERSION_ROWS, FILING_ROWS = [], [], [], [], [], []
check_id = 1
flag_id = 1
CHECK_IDS = {}  # (fid, vno, rule) -> check_id
APPROVED_BY_LIC = {}  # lic -> (fid, values)
LATEST_BY_LIC = {}    # lic -> (fid, values, period_label)

for f in sorted(FILINGS, key=lambda x: x["versions"][0]["submitted_at"]):
    fid_, lic = f["fid"], f["lic"]
    prev_any = LATEST_BY_LIC.get(lic)
    first_sub = f["versions"][0]["submitted_at"]
    prev_appr = APPROVED_BY_LIC.get(lic)
    for vno, ver in enumerate(f["versions"], start=1):
        vals = ver["values"]
        cfg = config_for(ver["submitted_at"])
        if vno == 1:
            prev = prev_any
        else:
            prev = LATEST_BY_LIC.get(lic)
        res = evaluate(vals, prev[1] if prev else None, prev[2] if prev else "")
        VERSION_ROWS.append((fid_, vno, ver["submitted_by"], ver["submitted_at"],
                             ["clients", "complaintsRec"] if vno == 2 else []))
        for key, _, dtype, _, _, _ in FIELDS:
            x = vals[key]
            if dtype in ("text", "email"):
                VALUE_ROWS.append((fid_, vno, key, x, None, None))
            elif dtype == "date":
                VALUE_ROWS.append((fid_, vno, key, None, None, x))
            else:
                VALUE_ROWS.append((fid_, vno, key, None, x, None))
        for rule, (outcome, msg) in res.items():
            sev = RULE_META[rule][0]
            CHECK_ROWS.append((check_id, fid_, vno, rule, sev, outcome, msg, cfg, ver["submitted_at"] + dt.timedelta(seconds=5)))
            CHECK_IDS[(fid_, vno, rule)] = check_id
            check_id += 1
        LATEST_BY_LIC[lic] = (fid_, vals, PERIODS[f["period_no"] - 1][3])
        if vno == 1:
            flags_raised = [r for r, (o, _) in res.items() if o == "raised"]
            changes = [k for k in ("revenue", "expenses", "clients", "complaintsRec")
                       if prev_appr and abs(vals[k] - prev_appr[1][k]) / max(abs(prev_appr[1][k]), 1) > FT_BAND]
            contact_changed = bool(prev_appr) and vals["contact"] != prev_appr[1]["contact"]
            eligible = bool(prev_appr) and not changes and not contact_changed and not flags_raised
            sampled = eligible and fid_ % FT_SAMPLE_EVERY == 0
            reasons = []
            if not prev_appr:
                reasons.append("No approved return to compare with")
            reasons += [f"{LABEL[k]} differs by more than 15%" for k in changes]
            if contact_changed:
                reasons.append("Contact changed")
            reasons += [f"Flag raised: {r}" for r in flags_raised]
            FT_ROWS.append((fid_, vno, eligible, sampled, prev_appr[0] if prev_appr else None,
                            reasons, ver["submitted_at"] + dt.timedelta(minutes=1)))
            f["lane"] = "fast" if eligible and not sampled else "full"
            f["flags_raised"] = flags_raised
        else:
            # Later versions: reassess against the last approved return.
            flags_raised = [r for r, (o, _) in res.items() if o == "raised"]
            changes = [k for k in ("revenue", "expenses", "clients", "complaintsRec")
                       if prev_appr and abs(vals[k] - prev_appr[1][k]) / max(abs(prev_appr[1][k]), 1) > FT_BAND]
            eligible = bool(prev_appr) and not changes and not flags_raised and vals["contact"] == prev_appr[1]["contact"]
            sampled = eligible and fid_ % FT_SAMPLE_EVERY == 0
            reasons = [f"{LABEL[k]} differs by more than 15%" for k in changes]
            reasons += [f"Flag raised: {r}" for r in flags_raised]
            FT_ROWS.append((fid_, vno, eligible, sampled, prev_appr[0] if prev_appr else None,
                            reasons, ver["submitted_at"] + dt.timedelta(minutes=1)))
            f["lane"] = "fast" if eligible and not sampled else "full"
            f["flags_raised"] = flags_raised
    if f["decided"] and f["decided"]["decision"] == "approved":
        APPROVED_BY_LIC[lic] = (fid_, f["versions"][-1]["values"])

# Flag rows: one per raised rule on each version (the decision applies to the approved version only).
FLAG_ROWS = []
DECISION_BY_FID = {f["fid"]: f for f in FILINGS}
for (cid, fid_, vno, rule, sev, outcome, msg, cfg, at) in CHECK_ROWS:
    if outcome != "raised":
        continue
    f = DECISION_BY_FID[fid_]
    if vno == len(f["versions"]) and f["decided"] and f["decided"]["decision"] == "approved":
        d = f["decided"]
        outcome_flag = "confirmed" if rule == "FL-CMP" else "dismissed"
        FLAG_ROWS.append((flag_id, fid_, vno, cid, rule, msg, outcome_flag, d["by"], d["at"]))
    else:
        FLAG_ROWS.append((flag_id, fid_, vno, cid, rule, msg, "open", None, None))
    flag_id += 1

# ---------------------------------------------------------------- filings, decisions, requests
for f in FILINGS:
    lat = f["versions"][-1]
    FILING_ROWS.append((f["fid"], f"FIL-{f['fid']}", f["lic"], 1, f["period_no"],
                        config_for(f["versions"][0]["submitted_at"]), f["status"], f.get("lane", "full"),
                        len(f["versions"]), f["versions"][0]["submitted_by"], f["versions"][0]["submitted_at"],
                        f["versions"][0]["submitted_at"], lat["submitted_at"]))

DECISION_ROWS = []
d_id = 1
for f in FILINGS:
    if f["decided"] and f["decided"]["decision"] == "approved":
        d = f["decided"]
        lane = f["lane"]
        DECISION_ROWS.append((d_id, f["fid"], len(f["versions"]), "approved", lane, d["by"], d["at"],
                              "Consistent with last approved return" if lane == "fast" else "Reviewed in full"))
        d_id += 1

REQUESTS = [  # id, fid, version at request, question, status, created_by, created_at, responded_at, fields
    (1, 103, 1, "Active clients fell from 4,200 to 2,100 and the complaint rate is 2.9%, above the 2.0% threshold. Please confirm both figures.",
     "responded", 2, ts("2026-10-12 09:15:00"), ts("2026-10-14 16:40:00"), ["clients", "complaintsRec"]),
    (2, next(f["fid"] for f in FILINGS if f["lic"] == 4 and f["period_no"] == 3), 1,
     "Complaints received are 4% of active clients, above the 2.0% threshold. Please confirm the complaints count for the quarter.",
     "open", 5, ts("2026-10-20 11:05:00"), None, ["complaintsRec"]),
]
CHANGE_ROWS = [
    (1, "clients", 2, "2100", "2400"),
    (1, "complaintsRec", 2, "61", "59"),
]

# ---------------------------------------------------------------- reminders, messages, audit, bronze
REMINDER_ROWS = []
r_id = 1
for days, channel, status in [(30, "email", "delivered"), (14, "email", "delivered"), (7, "portal", "delivered"), (1, "portal", "delivered")]:
    REMINDER_ROWS.append((r_id, 1, 4, days, channel, dt.datetime.combine(dt.date(2027, 1, 30) - dt.timedelta(days=days), dt.time(8, 0)), status))
    r_id += 1
for days in (30, 14):
    REMINDER_ROWS.append((r_id, 4, 3, days, "email", dt.datetime.combine(dt.date(2026, 10, 30) - dt.timedelta(days=days), dt.time(8, 0)), "delivered"))
    r_id += 1

MESSAGE_ROWS = [
    (1, 1, ts("2026-11-20 10:02:00"), "What does complaints resolved mean?", False, False, "complaintsRes",
     "field_help"),
    (2, 1, ts("2026-11-20 10:05:00"), "Am I legally required to file within 30 days?", False, True, None, "legal_redirect"),
    (3, 1, ts("2026-11-21 14:30:00"), "[redacted email address] is my contact", True, True, None, "pii_redirect"),
    (4, None, ts("2026-11-22 09:12:00"), "How is the expense ratio calculated?", False, False, "expenses", "field_help"),
]

AUDIT_ROWS = []
a_id = 1


def audit(at, actor, action, otype, oid, before, after, source="portal"):
    global a_id
    AUDIT_ROWS.append((a_id, at, actor, action, otype, str(oid) if oid is not None else None,
                       json.dumps(before) if before is not None else None,
                       json.dumps(after) if after is not None else None, source))
    a_id += 1


audit(ts("2026-01-15 10:00:00"), 4, "config.published", "config_version", 1, None, {"version": 1})
audit(ts("2026-02-02 10:30:00"), 3, "account.created", "app_user", 5, None, {"username": "jo.tanaka", "role": "reviewer"})
audit(ts("2026-08-01 09:30:00"), 4, "config.published", "config_version", 2, {"version": 1}, {"version": 2})
audit(ts("2026-06-10 08:55:00"), 3, "account.role_changed", "app_user", 5, {"role": "admin"}, {"role": "reviewer"})
for f in FILINGS:
    v1 = f["versions"][0]
    audit(v1["submitted_at"], v1["submitted_by"], "filing.submitted", "return_filing", f["fid"], None,
          {"display_ref": f"FIL-{f['fid']}", "version": 1}, source="portal")
for f in FILINGS:
    if f["decided"] and f["decided"]["decision"] == "approved":
        audit(f["decided"]["at"], f["decided"]["by"], "review.approved", "return_filing", f["fid"],
              {"status": "under_review"}, {"status": "approved", "lane": f["lane"]}, source="portal")
audit(ts("2026-10-12 09:15:00"), 2, "review.clarification_sent", "clarification_request", 1, None,
      {"fields": ["clients", "complaintsRec"]})
audit(ts("2026-10-14 16:40:00"), 1, "filing.corrected", "return_filing", 103, {"version": 1}, {"version": 2})
audit(ts("2026-10-20 11:05:00"), 5, "review.clarification_sent", "clarification_request", 2, None, {"fields": ["complaintsRec"]})
audit(ts("2026-11-20 10:00:00"), 1, "auth.signed_in", "app_user", 1, None, {"result": "success"})
audit(ts("2026-11-21 13:58:00"), 1, "auth.failed_sign_in", "app_user", 1, None, {"result": "failure", "count": 1})

BRONZE_ROWS = []
for f in FILINGS:
    for vno, ver in enumerate(f["versions"], start=1):
        payload = {"filing": f"FIL-{f['fid']}", "version": vno, "licensee_id": f["lic"],
                   "period_end": PERIODS[f["period_no"] - 1][2].isoformat(), "event": "filing.submitted"}
        BRONZE_ROWS.append((f"evt-FIL-{f['fid']}-v{vno}", "filing.submitted", ver["submitted_at"],
                            json.dumps(payload, separators=(",", ":")), ver["submitted_at"] + dt.timedelta(seconds=2)))

ATTACH_ROWS = [
    (1, 101, 1, "trial_balance_q1_2026.pdf", "application/pdf", 412344,
     "/Volumes/bcfsa_dev/landing/attachments/FIL-101/trial_balance_q1_2026.pdf", "clean", 1, ts("2026-04-20 10:11:00")),
    (2, 122, 1, "trial_balance_q4_2026.xlsx",
     "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", 98214,
     "/Volumes/bcfsa_dev/landing/attachments/FIL-122/trial_balance_q4_2026.xlsx", "clean", 1, ts("2027-01-05 11:18:00")),
]

# ---------------------------------------------------------------- emit
out = []
w = out.append
w("-- =====================================================================\n")
w("-- 03_seed_dummy_data.sql. Dummy data only. Do not load into production.\n")
w("-- Generated by tools/generate_seed.py (deterministic, seed 42). Do not edit by hand.\n")
w("-- Re-run 01 before this file. Safe to re-run on an empty schema only.\n")
w("-- =====================================================================\n\n")

w(insert("admin.app_user",
         ["user_id", "username", "full_name", "role", "scope", "is_active", "is_locked", "failed_sign_ins",
          "password_salt", "password_hash", "mfa_enrolled", "created_at", "updated_at"],
         [(u[0], u[1], u[2], u[3], u[4], u[5], u[6], u[7], None, PLACEHOLDER_HASH, u[8], ts(u[9]), ts(u[9]))
          for u in USERS]))
w(insert("admin.user_licensee_link", ["user_id", "licensee_id", "granted_by", "granted_at"],
         [(1, 1, 3, ts("2026-01-12 09:00:00"))]))
w(insert("filing.config_version", ["config_version", "published_at", "published_by", "change_note"],
         [(c[0], c[1], c[2], c[3]) for c in CONFIG]))
fd_rows, vis_rows = [], []
for ver, _, _, _ in CONFIG:
    for order, (key, label, dtype, help_text, pii, req) in enumerate(FIELDS, start=1):
        help_text = FIELD_HELP_V2[key] if ver == 2 else help_text
        fd_rows.append((ver, key, label, dtype, help_text, pii, order))
        for role, visible in (("licensee", True), ("reviewer", True), ("admin", False)):
            vis_rows.append((ver, key, role, visible, req if role == "licensee" else False))
w(insert("filing.field_definition", ["config_version", "field_key", "label", "data_type", "help_text", "is_pii", "sort_order"], fd_rows))
w(insert("filing.field_visibility", ["config_version", "field_key", "role", "is_visible", "is_required"], vis_rows))
w(insert("filing.reminder_rule", ["config_version", "days_before"],
         [(v, d) for v, days in REMINDERS.items() for d in days]))
w(insert("filing.licensee", ["licensee_id", "legal_name", "licence_number", "licence_status", "is_simulated", "created_at"],
         [(l[0], l[1], l[2], "active", l[3], ts("2025-11-03 09:00:00")) for l in LICENSEES]))
w(insert("filing.report_type", ["report_type_id", "code", "name", "frequency", "is_active"],
         [(r[0], r[1], r[2], r[3], True) for r in REPORT_TYPES]))
w(insert("filing.reporting_period", ["period_id", "report_type_id", "period_end", "due_date", "label"],
         [(p[0], p[1], p[2], p[2] + dt.timedelta(days=30) if p[1] == 1 else dt.date(p[2].year + 1, 3, 31), p[3]) for p in PERIODS]))
w(insert("filing.return_filing",
         ["filing_id", "display_ref", "licensee_id", "report_type_id", "period_id", "config_version", "status", "lane",
          "current_version_no", "created_by", "created_at", "submitted_at", "updated_at"],
         [(r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7], r[8], r[9], r[10], r[11], r[12]) for r in FILING_ROWS]))
w(insert("filing.return_version", ["filing_id", "version_no", "submitted_by", "submitted_at", "changed_fields"],
         VERSION_ROWS))
w(insert("filing.return_value", ["filing_id", "version_no", "field_key", "value_text", "value_number", "value_date"],
         VALUE_ROWS))
w(insert("filing.attachment", ["attachment_id", "filing_id", "version_no", "file_name", "content_type", "size_bytes",
                               "storage_path", "scan_status", "uploaded_by", "uploaded_at"],
         ATTACH_ROWS))
w(insert("filing.reminder_sent", ["reminder_id", "licensee_id", "period_id", "days_before", "channel", "sent_at", "delivery_status"],
         REMINDER_ROWS))
w(insert("review.check_result", ["check_id", "filing_id", "version_no", "rule_code", "severity", "outcome", "message",
                                 "rule_version", "evaluated_at"], CHECK_ROWS))
w(insert("review.flag", ["flag_id", "filing_id", "version_no", "check_id", "rule_code", "message", "outcome",
                         "decided_by", "decided_at"], FLAG_ROWS))
w(insert("review.clarification_request", ["request_id", "filing_id", "version_no_at_request", "question", "status",
                                          "created_by", "created_at", "responded_at", "closed_by", "closed_at"],
         [(r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7], None, None) for r in REQUESTS]))
w(insert("review.clarification_field", ["request_id", "field_key"],
         [(r[0], k) for r in REQUESTS for k in r[8]]))
w(insert("review.clarification_change", ["request_id", "field_key", "new_version_no", "old_value", "new_value"], CHANGE_ROWS))
w(insert("review.decision", ["decision_id", "filing_id", "version_no", "decision", "lane", "decided_by", "decided_at", "rationale"],
         DECISION_ROWS))
w(insert("review.fast_track_assessment", ["filing_id", "version_no", "is_eligible", "is_sampled", "reference_filing_id",
                                          "reasons", "assessed_at"], FT_ROWS))
w(insert("assist.message", ["message_id", "user_id", "asked_at", "question_redacted", "pii_detected", "refused",
                            "field_key_matched", "answer_code"], MESSAGE_ROWS))
w(insert("audit.event", ["event_id", "occurred_at", "actor_user_id", "action", "object_type", "object_id", "before_json",
                         "after_json", "source"], AUDIT_ROWS))
w(insert("bronze.filing_event", ["event_id", "event_type", "event_ts", "payload", "ingested_at"], BRONZE_ROWS))

def main(argv):
    text = "".join(s for s in out if s)
    if len(argv) > 1:  # write UTF-8 without a byte-order mark
        with open(argv[1], "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
    else:
        import sys
        sys.stdout.write(text)


if __name__ == "__main__":
    import sys
    main(sys.argv)
