"""Portal operations. Each function takes the state dict and changes it in place.

Routes call these through Store.transact(). The functions return either a result
or an error message, and never raise for expected user mistakes.
"""
from __future__ import annotations

import random
import re
import time
from typing import List, Optional, Tuple

from . import rules
from .security import hash_password, temporary_password, verify_password

LICENSEE_NAME = "Alder Trust Co."
ALDER_CONTACT = "compliance@alder.example"
PEERS = ["Birch Ridge Credit", "Cedar Point Trust", "Delta Insurance Ltd", "Ember Lending Co",
         "Fjord Capital", "Granite Mutual"]
ROLES = ["licensee", "reviewer", "admin", "super"]
LOCK_AFTER = 5
DEMO_PASSWORDS = {
    "alder.lead": "Demo-Licensee-1",
    "priya.shah": "Demo-Reviewer-1",
    "marc.levesque": "Demo-Admin-1",
    "super.admin": "Demo-Super-1",
}
USERNAME_RE = re.compile(r"^[a-z][a-z.]{2,30}$")


# ---------------------------------------------------------------- state
def new_state() -> dict:
    cfg = rules.default_config()
    accounts = []
    names = {"alder.lead": ("Alder Finance Lead", "licensee", LICENSEE_NAME),
             "priya.shah": ("Priya Shah", "reviewer", "Trust and lending returns"),
             "marc.levesque": ("Marc Lévesque", "admin", "All accounts"),
             "super.admin": ("Platform owner", "super", "All fields and rules")}
    for username, (name, role, scope) in names.items():
        acc = {"username": username, "name": name, "role": role, "scope": scope, "active": True,
               "locked": False, "failed": 0, "created": time.time()}
        acc["salt"], acc["hash"] = hash_password(DEMO_PASSWORDS[username])
        accounts.append(acc)
    state = {"config": cfg, "draft": _copy(cfg), "accounts": accounts, "filings": [], "seq": 100,
             "feed": [], "access": [], "chat": {}, "buckets": {}}
    _seed_filings(state)
    return state


def _copy(obj):
    import copy
    return copy.deepcopy(obj)


def _seed_filings(state: dict) -> None:
    alder = [
        ("Q1 2026", "2026-03-31", {"revenue": 1_100_000, "expenses": 830_000, "clients": 4000, "rec": 36, "res": 35}, "approved"),
        ("Q2 2026", "2026-06-30", {"revenue": 1_200_000, "expenses": 900_000, "clients": 4200, "rec": 40, "res": 38}, "approved"),
    ]
    for label, period_end, v, status in alder:
        vals = _values(LICENSEE_NAME, period_end, v["revenue"], v["expenses"], v["clients"], v["rec"], v["res"], ALDER_CONTACT)
        f = _make_filing(state, LICENSEE_NAME, label, period_end, vals, by="alder.lead")
        f["status"] = status
        f["decision"] = {"by": "priya.shah", "at": time.time(), "decision": "approved"}
        _apply_lane(state, f)
    # Q3: complaint-rate flag, clarification already answered, licensee corrected two fields
    v1 = _values(LICENSEE_NAME, "2026-09-30", 1_350_000, 1_020_000, 2100, 61, 58, ALDER_CONTACT)
    f3 = _make_filing(state, LICENSEE_NAME, "Q3 2026", "2026-09-30", v1, by="alder.lead")
    v2 = dict(v1, clients=2400, complaintsRec=59)
    f3["versions"].append({"v": 2, "values": v2, "at": time.time(), "by": "alder.lead",
                           "changes": ["clients", "complaintsRec"]})
    f3["requests"].append({"id": "RQ-101", "fields": ["clients", "complaintsRec"], "status": "responded",
                           "changes": ["clients", "complaintsRec"], "at": time.time(), "by": "priya.shah",
                           "text": "Active clients fell from 4,200 to 2,100 and the complaint rate is 2.9%, above the 2.0% threshold. Please confirm both figures."})
    f3["status"] = "resubmitted_under_review"
    _apply_lane(state, f3)
    # Delta Q3: complaint spike with an open request
    peer = _values("Delta Insurance Ltd", "2026-09-30", 1_441_916, 1_023_000, 3546, 141, 120, "filings@deltainsurance.example")
    fd = _make_filing(state, "Delta Insurance Ltd", "Q3 2026", "2026-09-30", peer, by=None)
    fd["requests"].append({"id": "RQ-102", "fields": ["complaintsRec"], "status": "open", "changes": None,
                           "at": time.time(), "by": "jo.tanaka",
                           "text": "Complaints received are 4% of active clients, above the 2.0% threshold. Please confirm the complaints count for the quarter."})
    fd["status"] = "awaiting_licensee_response"
    _apply_lane(state, fd)
    for _ in range(3):
        peer_tick(state)
    state["feed"] = []


def _values(entity: str, period_end: str, revenue: float, expenses: float, clients: int, rec: int, res: int, contact: str) -> dict:
    return {"entity": entity, "period": period_end, "revenue": revenue, "expenses": expenses,
            "netReported": revenue - expenses, "clients": clients, "complaintsRec": rec,
            "complaintsRes": res, "contact": contact}


# ---------------------------------------------------------------- helpers
def find(state: dict, fid: str) -> Optional[dict]:
    return next((f for f in state["filings"] if f["id"] == fid), None)


def latest(f: dict) -> dict:
    return f["versions"][-1]["values"]


def feed(state: dict, msg: str) -> None:
    state["feed"].insert(0, f"{time.strftime('%H:%M:%S')} {msg}")
    del state["feed"][30:]


def log(state: dict, what: str) -> None:
    state.setdefault("access", []).insert(0, {"at": time.time(), "what": what})
    del state["access"][50:]


def _bucket(state: dict, flagged: bool) -> None:
    k = str(int(time.time() // 5))
    b = state["buckets"].setdefault(k, {"total": 0, "flagged": 0})
    b["total"] += 1
    if flagged:
        b["flagged"] += 1


def _prev_any(state: dict, licensee: str, before: dict) -> Optional[dict]:
    earlier = state["filings"][: state["filings"].index(before)] if before in state["filings"] else state["filings"]
    return next((x for x in reversed(earlier) if x["licensee"] == licensee), None)


def _prev_approved(state: dict, licensee: str, before: dict) -> Optional[dict]:
    earlier = state["filings"][: state["filings"].index(before)] if before in state["filings"] else state["filings"]
    return next((x for x in reversed(earlier) if x["licensee"] == licensee and x["status"] == "approved"), None)


def _apply_lane(state: dict, f: dict) -> None:
    prev = _prev_approved(state, f["licensee"], f)
    ft = rules.fast_track(latest(f), f["flags"], latest(prev) if prev else None, _seq(f["id"]), state["config"]["fields"])
    f["ft"] = ft
    f["lane"] = rules.lane_of(ft)


def _seq(fid: str) -> int:
    m = re.search(r"(\d+)$", fid)
    return int(m.group(1)) if m else 0


def lane(state: dict, f: dict) -> str:
    return f.get("lane", "full")


def unresolved(f: dict) -> int:
    return sum(1 for x in f["flags"] if not x.get("outcome"))


def _make_filing(state: dict, licensee: str, period_label: str, period_end: str, values: dict, by: Optional[str]) -> dict:
    prev = next((x for x in reversed(state["filings"]) if x["licensee"] == licensee), None)
    prev_vals = latest(prev) if prev else None
    flags = rules.run_flags(values, prev_vals, prev["period"] if prev else "")
    state["seq"] += 1
    f = {"id": f"FIL-{state['seq']}", "licensee": licensee, "period": period_label, "period_end": period_end,
         "status": "under_review", "lane": "full", "at": time.time(),
         "versions": [{"v": 1, "values": values, "at": time.time(), "by": by, "changes": []}],
         "requests": [], "flags": flags, "decision": None}
    state["filings"].append(f)
    _apply_lane(state, f)
    _bucket(state, bool(flags))
    feed(state, f"{f['id']} filed by {licensee}: {len(flags)} flag(s)" if flags else f"{f['id']} filed by {licensee}: no flags")
    return f


def peer_tick(state: dict) -> None:
    """Simulate another licensee filing, so the reviewer queue moves."""
    name = random.choice(PEERS)
    rev = 500_000 + random.randrange(1_500_000)
    exp = round(rev * (0.55 + random.random() * 0.5))
    clients = 1000 + random.randrange(8000)
    rec = round(clients * 0.04) if random.random() < 0.15 else random.randrange(int(clients * 0.03) + 20)
    res = random.randrange(rec + 1)
    slug = "".join(ch for ch in name.lower() if ch.isalpha())
    vals = _values(name, "2026-09-30", rev, exp, clients, rec, res, f"filings@{slug}.example")
    _make_filing(state, name, "Q3 2026", "2026-09-30", vals, by=None)


# ---------------------------------------------------------------- licensee
def submit_new(state: dict, values: dict) -> Tuple[List[str], Optional[dict], str]:
    """Returns (errors, filing, notice)."""
    errs = rules.hard_errors(values, state["config"]["fields"], full=True)
    if errs:
        return errs, None, ""
    f = _make_filing(state, LICENSEE_NAME, "Q4 2026", "2026-12-31", values, by="alder.lead")
    ft = f["ft"]
    if ft["eligible"] and not ft["sample"]:
        notice = "Return submitted. It matches your last approved return and goes to the fast-track review lane."
    elif ft["no_history"]:
        notice = "Return submitted. It goes to full review because there is no approved return to compare with yet."
    elif ft["changes"]:
        notice = ("Return submitted. It goes to full review because "
                  + ", ".join(c["label"].lower() for c in ft["changes"]) + " differ from your last approved return by more than 15%.")
    else:
        notice = "Return submitted. It goes to full review."
    return [], f, notice


def resubmit(state: dict, fid: str, values: dict) -> Tuple[List[str], str]:
    f = find(state, fid)
    if f is None:
        return ["Return not found."], ""
    base = latest(f)
    req = next((r for r in f["requests"] if r["status"] == "open"), None)
    if req is None:
        return ["Editing is closed. The reviewer has not asked for a change."], ""
    illegal = [k for k in rules.diff_keys(base, values, state["config"]["fields"]) if k not in req["fields"]]
    if illegal:
        return ["You can change only: " + ", ".join(rules.label(k, state["config"]["fields"]) for k in req["fields"])], ""
    errs = rules.hard_errors(values, state["config"]["fields"], full=True)
    if errs:
        return errs, ""
    changes = rules.diff_keys(base, values, state["config"]["fields"])
    f["versions"].append({"v": len(f["versions"]) + 1, "values": dict(values), "at": time.time(),
                          "by": "alder.lead", "changes": changes})
    req["status"] = "responded"
    req["changes"] = changes
    prev = _prev_any(state, f["licensee"], f)
    fresh = rules.run_flags(values, latest(prev) if prev else None, prev["period"] if prev else "")
    old = {x["id"]: x.get("outcome") for x in f["flags"]}
    f["flags"] = [dict(x, outcome=old.get(x["id"])) for x in fresh]
    f["status"] = "resubmitted_under_review"
    _apply_lane(state, f)
    feed(state, f"{fid} corrected by licensee: {', '.join(rules.label(k, state['config']['fields']) for k in changes) or 'no changes'}")
    return [], "Correction submitted. The reviewer will see what changed."


def ask(state: dict, username: str, question: str) -> str:
    chat = state["chat"].setdefault(username, [])
    chat.append({"who": "You", "text": question})
    answer = assistant_answer(state, question)
    chat.append({"who": "Assistant", "text": answer})
    del chat[:-12]
    return answer


PII_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+|\b\d{3}[ .-]?\d{3}[ .-]?\d{3,4}\b")
LEGAL_RE = re.compile(r"legal|law|penalt|fine|must i|required by|regulat|obligat|enforce|liab", re.I)


def assistant_answer(state: dict, q: str) -> str:
    if PII_RE.search(q):
        return ("Please do not type personal details such as email addresses, phone numbers or ID numbers here. "
                "I cannot read or store them. Enter them in the filing form.")
    if LEGAL_RE.search(q):
        return ("I can only explain what a field asks for. I cannot give legal or regulatory advice. "
                "Contact the BCFSA filing team listed on your licensing record.")
    ql = q.lower()
    for f in state["config"]["fields"]:
        words = [w for w in re.split(r"\W+", f["label"].lower()) if len(w) > 4]
        if any(w in ql for w in words) or f["key"].lower() in ql:
            return f"{f['label']}: {f['help']}"
    return 'I can explain what a field asks for. Try asking about a field, for example "What are complaints resolved?"'


# ---------------------------------------------------------------- reviewer
def queue(state: dict, lane_filter: str = "all") -> List[dict]:
    items = [f for f in state["filings"] if f["status"] != "approved"]
    if lane_filter in ("fast", "full"):
        items = [f for f in items if lane(state, f) == lane_filter]
    return sorted(items, key=lambda f: (-unresolved(f), -f["at"]))


def kpis(state: dict) -> dict:
    total = len(state["filings"])
    flagged = sum(1 for f in state["filings"] if f["flags"])
    cutoff = time.time() - 60
    return {
        "total": total,
        "flag_rate": round(flagged / total * 100) if total else 0,
        "last_minute": sum(1 for f in state["filings"] if f["at"] >= cutoff),
        "open_requests": sum(1 for f in state["filings"] for r in f["requests"] if r["status"] == "open"),
        "fast_waiting": sum(1 for f in state["filings"] if f["status"] != "approved" and lane(state, f) == "fast"),
    }


def trend_points(state: dict, n: int = 12) -> List[dict]:
    cur = int(time.time() // 5)
    out = []
    for i in range(n):
        k = cur - (n - 1) + i
        b = state["buckets"].get(str(k), {"total": 0, "flagged": 0})
        out.append({"start": k * 5, "total": b["total"], "flagged": b["flagged"]})
    return out


def send_request(state: dict, fid: str, fields: List[str], text: str, by: str) -> Optional[str]:
    f = find(state, fid)
    if not fields or not text.strip():
        return "Pick at least one field and write the question."
    state["seq"] += 1
    f["requests"].append({"id": f"RQ-{state['seq']}", "fields": fields, "text": text.strip(), "status": "open",
                          "changes": None, "at": time.time(), "by": by})
    f["status"] = "awaiting_licensee_response"
    feed(state, f"{fid}: clarification requested on {len(fields)} field(s)")
    return None


def close_request(state: dict, fid: str, rid: str) -> None:
    f = find(state, fid)
    for r in f["requests"]:
        if r["id"] == rid:
            r["status"] = "closed"
    if not any(r["status"] != "closed" for r in f["requests"]):
        f["status"] = "under_review"
    feed(state, f"{fid}: {rid} closed by reviewer")


def approve(state: dict, fid: str, by: str) -> Optional[str]:
    f = find(state, fid)
    if any(r["status"] != "closed" for r in f["requests"]):
        return "Close open requests before approving."
    f["status"] = "approved"
    f["decision"] = {"by": by, "at": time.time(), "decision": "approved"}
    feed(state, f"{fid} approved ({'fast-track' if lane(state, f) == 'fast' else 'full review'}) by {by}")
    return None


def decide_flag(state: dict, fid: str, flag_id: str, outcome: str) -> None:
    f = find(state, fid)
    for fl in f["flags"]:
        if fl["id"] == flag_id:
            fl["outcome"] = outcome
    feed(state, f"{fid} flag {flag_id} {outcome} by reviewer")


# ---------------------------------------------------------------- accounts
def authenticate(state: dict, username: str, password: str) -> Tuple[Optional[dict], str]:
    acc = next((a for a in state["accounts"] if a["username"] == username.strip().lower()), None)
    if acc is None:
        return None, "Username or password is incorrect."
    if not acc["active"]:
        return None, "This account is suspended. Ask an administrator."
    if acc["locked"]:
        return None, "This account is locked after too many failed attempts. Ask an administrator to unlock it."
    if not verify_password(password, acc["salt"], acc["hash"]):
        acc["failed"] += 1
        if acc["failed"] >= LOCK_AFTER:
            acc["locked"] = True
            log(state, f"{acc['username']} locked after {LOCK_AFTER} failed sign-ins")
            return None, "Too many failed attempts. The account is now locked."
        return None, "Username or password is incorrect."
    acc["failed"] = 0
    log(state, f"{acc['username']} signed in")
    return acc, ""


def create_account(state: dict, name: str, username: str, role: str, scope: str) -> Tuple[str, str]:
    username = username.strip().lower()
    if not name.strip():
        return "Enter a full name.", ""
    if not USERNAME_RE.match(username):
        return "Username must be 3–31 lowercase letters or dots, starting with a letter.", ""
    if any(a["username"] == username for a in state["accounts"]):
        return "That username already exists.", ""
    if role not in ROLES:
        return "Choose a valid role.", ""
    pw = temporary_password()
    salt, digest = hash_password(pw)
    state["accounts"].append({"username": username, "name": name.strip(), "role": role,
                              "scope": scope.strip() or "Unspecified", "active": True, "locked": False,
                              "failed": 0, "salt": salt, "hash": digest, "created": time.time()})
    log(state, f"Created account {username} ({role})")
    return "", pw


def reset_password(state: dict, username: str) -> str:
    acc = next(a for a in state["accounts"] if a["username"] == username)
    pw = temporary_password()
    acc["salt"], acc["hash"] = hash_password(pw)
    acc["failed"], acc["locked"] = 0, False
    log(state, f"Password reset for {username}")
    return pw


def set_role(state: dict, username: str, role: str) -> None:
    acc = next(a for a in state["accounts"] if a["username"] == username)
    old, acc["role"] = acc["role"], role
    log(state, f"{username}: role {old} to {role}")


def toggle_active(state: dict, username: str) -> None:
    acc = next(a for a in state["accounts"] if a["username"] == username)
    acc["active"] = not acc["active"]
    log(state, f"{username} {'activated' if acc['active'] else 'suspended'}")


def unlock(state: dict, username: str) -> None:
    acc = next(a for a in state["accounts"] if a["username"] == username)
    acc["locked"], acc["failed"] = False, 0
    log(state, f"{username} unlocked")


# ---------------------------------------------------------------- configuration
def set_draft(state: dict, key: str, prop: str, value, group: Optional[str] = None) -> None:
    fd = next(f for f in state["draft"]["fields"] if f["key"] == key)
    if prop == "req":
        fd["req"] = bool(value)
    elif prop == "vis" and group:
        fd["vis"][group] = bool(value)


def publish(state: dict, reminders_text: str) -> None:
    days = sorted({int(x) for x in re.findall(r"\d+", reminders_text) if int(x) > 0}, reverse=True)
    state["draft"]["reminders"] = days or state["draft"]["reminders"]
    state["config"] = _copy(state["draft"])
    state["config"]["version"] = state["draft"]["version"] + 1
    state["draft"] = _copy(state["config"])
    log(state, f"Published field configuration v{state['config']['version']}")
