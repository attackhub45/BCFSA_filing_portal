"""Business rules for the filing portal (pure functions, no storage or web code).

Ported from prototype/index.html so the Python app behaves the same way.
  * Hard checks block submission. Flags never do.
  * Flag rules raise flags for review: revenue move, complaint rate, expense ratio.
  * Fast-track: each figure within 15% of the last approved return, contact unchanged,
    no flags. Every 10th eligible return still goes to full review as a quality sample.
"""
from __future__ import annotations

import copy
from typing import Dict, List, Optional, Tuple

FT_BAND = 0.15
FT_SAMPLE_EVERY = 10
REVENUE_JUMP = 0.40
COMPLAINT_RATE_MAX = 0.02
EXPENSE_RATIO_MIN = 0.20
EXPENSE_RATIO_MAX = 0.98
NET_TOLERANCE = 0.5

# Field configuration. Visibility and required flags are per group, and can be edited
# by the super admin (SUP-01, SUP-02). Keys are the stable identifiers used in storage.
DEFAULT_FIELDS: List[dict] = [
    {"key": "entity", "label": "Licensee entity name", "type": "text", "req": True,
     "vis": {"licensee": True, "reviewer": True, "admin": False},
     "help": "Legal name of the licensed entity, as on the licensing register.", "pii": False},
    {"key": "period", "label": "Period end date", "type": "date", "req": True,
     "vis": {"licensee": True, "reviewer": True, "admin": False},
     "help": "Last day of the reporting quarter.", "pii": False},
    {"key": "revenue", "label": "Total revenue (CAD)", "type": "number", "req": True,
     "vis": {"licensee": True, "reviewer": True, "admin": False},
     "help": "All revenue earned in the period, before expenses.", "pii": False},
    {"key": "expenses", "label": "Total expenses (CAD)", "type": "number", "req": True,
     "vis": {"licensee": True, "reviewer": True, "admin": False},
     "help": "All operating expenses in the period.", "pii": False},
    {"key": "netReported", "label": "Net income reported (CAD)", "type": "number", "req": True,
     "vis": {"licensee": True, "reviewer": True, "admin": False},
     "help": "Revenue minus expenses. Must equal the two fields above.", "pii": False},
    {"key": "clients", "label": "Active client accounts", "type": "number", "req": True,
     "vis": {"licensee": True, "reviewer": True, "admin": False},
     "help": "Accounts open at period end.", "pii": False},
    {"key": "complaintsRec", "label": "Complaints received", "type": "number", "req": True,
     "vis": {"licensee": True, "reviewer": True, "admin": False},
     "help": "Complaints received during the period.", "pii": False},
    {"key": "complaintsRes", "label": "Complaints resolved", "type": "number", "req": True,
     "vis": {"licensee": True, "reviewer": True, "admin": False},
     "help": "Complaints closed during the period. Cannot exceed complaints received.", "pii": False},
    {"key": "contact", "label": "Compliance contact email", "type": "email", "req": True,
     "vis": {"licensee": True, "reviewer": True, "admin": False},
     "help": "Personal information. Kept in the filing record only; the help assistant never sees it.",
     "pii": True},
]

FIELD_KEYS = [f["key"] for f in DEFAULT_FIELDS]
FIELD_LABELS = {f["key"]: f["label"] for f in DEFAULT_FIELDS}


def default_config() -> dict:
    return {"version": 1, "reminders": [30, 14, 7, 1], "fields": copy.deepcopy(DEFAULT_FIELDS)}


def has(values: dict, key: str) -> bool:
    v = values.get(key)
    return v is not None and v != ""


def label(key: str, fields: Optional[List[dict]] = None) -> str:
    for f in fields or DEFAULT_FIELDS:
        if f["key"] == key:
            return f["label"]
    return key


def hard_errors(values: dict, fields: List[dict], full: bool = True) -> List[str]:
    """Errors that block submission. With full=False only the cross-field checks run,
    which is what the form shows while the user types."""
    errs: List[str] = []
    if full:
        for f in fields:
            if f["req"] and f["vis"]["licensee"] and not has(values, f["key"]):
                errs.append(f"{f['label']} is required.")
    if has(values, "revenue") and has(values, "expenses") and has(values, "netReported"):
        if abs((values["revenue"] - values["expenses"]) - values["netReported"]) > NET_TOLERANCE:
            errs.append("Net income reported must equal revenue minus expenses.")
    if has(values, "complaintsRes") and has(values, "complaintsRec"):
        if values["complaintsRes"] > values["complaintsRec"]:
            errs.append("Complaints resolved cannot exceed complaints received.")
    return errs


def run_flags(values: dict, prev_values: Optional[dict], prev_period: str) -> List[dict]:
    """Flag rules. Returns flags with outcome None (not yet decided by a reviewer)."""
    out: List[dict] = []
    if prev_values and prev_values.get("revenue", 0) > 0 and has(values, "revenue"):
        ch = (values["revenue"] - prev_values["revenue"]) / prev_values["revenue"]
        if abs(ch) > REVENUE_JUMP:
            out.append({"id": "rev-jump", "text": f"Revenue moved {round(ch * 100)}% from the last return ({prev_period})",
                        "outcome": None})
    if has(values, "clients") and values["clients"] > 0 and has(values, "complaintsRec"):
        rate = values["complaintsRec"] / values["clients"]
        if rate > COMPLAINT_RATE_MAX:
            out.append({"id": "complaint-rate",
                        "text": f"Complaint rate {rate * 100:.1f}% is above the 2.0% threshold", "outcome": None})
    if has(values, "revenue") and values["revenue"] > 0 and has(values, "expenses"):
        ratio = values["expenses"] / values["revenue"]
        if ratio < EXPENSE_RATIO_MIN or ratio > EXPENSE_RATIO_MAX:
            out.append({"id": "expense-ratio",
                        "text": f"Expense ratio {round(ratio * 100)}% is outside 20–98%", "outcome": None})
    return out


def fast_track(values: dict, flags: List[dict], prev_approved: Optional[dict], filing_seq: int,
               fields: Optional[List[dict]] = None) -> dict:
    """Fast-track decision for one version, against the last approved return.

    prev_approved: the values of the last approved return for this licensee, or None.
    filing_seq: the numeric part of the filing id, used for the quality sample.
    """
    fields = fields or DEFAULT_FIELDS
    if prev_approved is None:
        return {"eligible": False, "sample": False, "no_history": True, "changes": [],
                "contact_changed": False, "has_flags": bool(flags), "reasons": ["No approved return to compare with"]}
    changes = []
    for key in ("revenue", "expenses", "clients", "complaintsRec"):
        base = abs(prev_approved.get(key, 0)) or 1
        pct = abs(values.get(key, 0) - prev_approved.get(key, 0)) / max(base, 1)
        if pct > FT_BAND:
            changes.append({"key": key, "label": label(key, fields), "pct": pct})
    contact_changed = values.get("contact") != prev_approved.get("contact")
    eligible = not changes and not contact_changed and not flags
    sample = eligible and filing_seq % FT_SAMPLE_EVERY == 0
    reasons = [f"{c['label']} differs by more than 15%" for c in changes]
    if contact_changed:
        reasons.append("Contact changed")
    reasons += [f"Flag raised: {f['id']}" for f in flags]
    return {"eligible": eligible, "sample": sample, "no_history": False, "changes": changes,
            "contact_changed": contact_changed, "has_flags": bool(flags), "reasons": reasons}


def lane_of(ft: dict) -> str:
    return "fast" if ft["eligible"] and not ft["sample"] else "full"


def diff_keys(a: dict, b: dict, fields: Optional[List[dict]] = None) -> List[str]:
    keys = [f["key"] for f in (fields or DEFAULT_FIELDS)]
    return [k for k in keys if str(a.get(k, "")) != str(b.get(k, ""))]


def evaluate_hard_and_flags(values: dict, prev_values: Optional[dict], prev_period: str) -> Dict[str, Tuple[str, str]]:
    """Every rule on one version, as {rule: (outcome, message)}. Used for the check log."""
    out = {}
    out["HC-REQ"] = ("pass", "All required fields are present")
    ok_net = abs(values["revenue"] - values["expenses"] - values["netReported"]) <= NET_TOLERANCE
    out["HC-NET"] = ("pass", "Net income reported equals revenue minus expenses") if ok_net \
        else ("fail", "Net income reported must equal revenue minus expenses.")
    ok_comp = values["complaintsRes"] <= values["complaintsRec"]
    out["HC-COMPL"] = ("pass", "Complaints resolved do not exceed complaints received") if ok_comp \
        else ("fail", "Complaints resolved cannot exceed complaints received.")
    flags = {f["id"]: f["text"] for f in run_flags(values, prev_values, prev_period)}
    out["FL-REV"] = ("raised", flags["rev-jump"]) if "rev-jump" in flags else ("pass", "Revenue within 40% of the last return")
    out["FL-CMP"] = ("raised", flags["complaint-rate"]) if "complaint-rate" in flags else ("pass", "Complaint rate within threshold")
    out["FL-EXP"] = ("raised", flags["expense-ratio"]) if "expense-ratio" in flags else ("pass", "Expense ratio within range")
    return out
