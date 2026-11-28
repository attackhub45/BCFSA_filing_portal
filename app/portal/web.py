"""FastAPI routes for the four portals. Server-rendered Jinja2 pages, HTMX for partial updates."""
from __future__ import annotations

import os
import random
import threading
import time
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

from . import rules, service
from .store import Store

HERE = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(HERE / "templates"))


class Redirect(Exception):
    def __init__(self, url: str):
        self.url = url


def money(v) -> str:
    if v is None or v == "":
        return "–"
    return f"${float(v):,.0f}"


def hms(ts: float) -> str:
    return time.strftime("%H:%M:%S", time.localtime(ts))


def pill_class(text: str) -> str:
    if "Awaiting" in text:
        return "warn"
    if "Approved" in text or "Fast-track" in text or "confirmed" in text:
        return "good"
    return ""


def pretty(status: str) -> str:
    return status.replace("_", " ").capitalize()


templates.env.filters.update({"money": money, "hms": hms, "pill_class": pill_class, "pretty": pretty})


def create_app(db_path: str = "bcfsa_prototype.db", start_peers: bool = True,
               secret: Optional[str] = None) -> FastAPI:
    app = FastAPI(title="BCFSA Filing Portal (Python prototype)")
    app.add_middleware(SessionMiddleware, secret_key=secret or os.environ.get("BCFSA_SECRET") or os.urandom(32).hex(),
                       same_site="lax", https_only=False)
    app.mount("/static", StaticFiles(directory=str(HERE / "static")), name="static")
    app.state.store = Store(db_path, service.new_state)

    @app.exception_handler(Redirect)
    async def _redirect(_req: Request, exc: Redirect):
        return RedirectResponse(exc.url, status_code=303)

    def current(request: Request) -> Optional[dict]:
        username = request.session.get("user")
        if not username:
            return None
        state = app.state.store.read()
        acc = next((a for a in state["accounts"] if a["username"] == username and a["active"] and not a["locked"]), None)
        return acc

    def guard(request: Request, *roles: str) -> dict:
        acc = current(request)
        if acc is None:
            raise Redirect("/login")
        if acc["role"] not in roles:
            raise Redirect(home_for(acc["role"]))
        return acc

    def home_for(role: str) -> str:
        return {"licensee": "/licensee", "reviewer": "/reviewer", "admin": "/admin", "super": "/super"}.get(role, "/login")

    def render(request: Request, name: str, ctx: dict, status: int = 200):
        base = {"me": current(request)}
        base.update(ctx)
        return templates.TemplateResponse(request, name, base, status_code=status)

    # ------------------------------------------------------------ auth
    @app.get("/", response_class=HTMLResponse)
    def index(request: Request):
        acc = current(request)
        return RedirectResponse(home_for(acc["role"]) if acc else "/login", status_code=303)

    @app.get("/login", response_class=HTMLResponse)
    def login_page(request: Request):
        if current(request):
            return RedirectResponse(home_for(current(request)["role"]), status_code=303)
        state = app.state.store.read()
        demo = [(a["username"], a["role"], service.DEMO_PASSWORDS.get(a["username"])) for a in state["accounts"]
                if a["username"] in service.DEMO_PASSWORDS]
        return render(request, "login.html", {"error": "", "demo": demo})

    @app.post("/login", response_class=HTMLResponse)
    def login(request: Request, username: str = Form(""), password: str = Form("")):
        holder = {}

        def go(state):
            acc, err = service.authenticate(state, username, password)
            holder["acc"], holder["err"] = acc, err
        app.state.store.transact(go)
        if holder["acc"] is None:
            state = app.state.store.read()
            demo = [(a["username"], a["role"], service.DEMO_PASSWORDS.get(a["username"])) for a in state["accounts"]
                    if a["username"] in service.DEMO_PASSWORDS]
            return render(request, "login.html", {"error": holder["err"], "demo": demo}, status=401)
        request.session["user"] = holder["acc"]["username"]
        return RedirectResponse(home_for(holder["acc"]["role"]), status_code=303)

    @app.post("/logout")
    def logout(request: Request):
        request.session.clear()
        return RedirectResponse("/login", status_code=303)

    # ------------------------------------------------------------ licensee
    def licensee_ctx(state: dict, acc: dict, errors=None, values=None, notice: str = "") -> dict:
        mine = [f for f in state["filings"] if f["licensee"] == service.LICENSEE_NAME]
        open_filing = next((f for f in mine if any(r["status"] == "open" for r in f["requests"])), None)
        cfg = state["config"]
        return {
            "filings": mine,
            "open_filing": open_filing,
            "open_request": next((r for r in open_filing["requests"] if r["status"] == "open"), None) if open_filing else None,
            "fields": [f for f in cfg["fields"] if f["vis"]["licensee"]],
            "values": values or {"entity": service.LICENSEE_NAME},
            "current_values": service.latest(open_filing) if open_filing else {},
            "errors": errors or [],
            "notice": notice,
            "reminders": cfg["reminders"],
            "chat": state["chat"].get(acc["username"], []),
            "days_left": max(0, int((time.mktime(time.strptime("2027-01-30", "%Y-%m-%d")) - time.time()) // 86400)),
        }

    @app.get("/licensee", response_class=HTMLResponse)
    def licensee_page(request: Request):
        acc = guard(request, "licensee")
        return render(request, "licensee.html", licensee_ctx(app.state.store.read(), acc))

    @app.post("/licensee/submit", response_class=HTMLResponse)
    async def licensee_submit(request: Request):
        acc = guard(request, "licensee")
        form = await request.form()
        state_fields = app.state.store.read()["config"]["fields"]
        values = form_values(form, state_fields, licensee_only=True)
        holder = {}

        def go(state):
            errs, f, notice = service.submit_new(state, values)
            holder.update(errs=errs, notice=notice)
        app.state.store.transact(go)
        state = app.state.store.read()
        return render(request, "licensee.html", licensee_ctx(state, acc, holder["errs"], values, holder["notice"]),
                      status=400 if holder["errs"] else 200)

    @app.post("/licensee/resubmit/{fid}", response_class=HTMLResponse)
    async def licensee_resubmit(request: Request, fid: str):
        acc = guard(request, "licensee")
        form = await request.form()
        state_fields = app.state.store.read()["config"]["fields"]
        holder = {}

        def go(state):
            base = service.latest(service.find(state, fid))
            values = {**base, **form_values(form, state_fields, licensee_only=True, present_only=True)}
            errs, notice = service.resubmit(state, fid, values)
            holder.update(errs=errs, notice=notice)
        app.state.store.transact(go)
        state = app.state.store.read()
        return render(request, "licensee.html", licensee_ctx(state, acc, holder["errs"], None, holder["notice"]),
                      status=400 if holder["errs"] else 200)

    @app.post("/licensee/ask", response_class=HTMLResponse)
    def licensee_ask(request: Request, q: str = Form("")):
        acc = guard(request, "licensee")
        if q.strip():
            app.state.store.transact(lambda s: service.ask(s, acc["username"], q.strip()))
        return render(request, "licensee.html", licensee_ctx(app.state.store.read(), acc))

    # ------------------------------------------------------------ reviewer
    def trend_bars(points: list) -> list:
        top = max([4] + [p["total"] for p in points])
        bars = []
        for i, p in enumerate(points):
            th, fh = p["total"] / top * 120, p["flagged"] / top * 120
            bars.append({"x": i * 50 + 10, "h_total": round(th, 1), "y_total": round(150 - th, 1),
                         "h_flag": round(fh, 1), "y_flag": round(150 - fh, 1), "label": hms(p["start"])})
        return bars

    def live_ctx(state: dict, lane: str) -> dict:
        points = service.trend_points(state)
        return {"k": service.kpis(state), "trend": points, "bars": trend_bars(points),
                "queue": [{"f": f, "lane": service.lane(state, f), "open": service.unresolved(f)}
                          for f in service.queue(state, lane)],
                "lane": lane, "feed": state["feed"][:10], "selected": state.get("selected")}

    def detail_ctx(state: dict, fid: str) -> Optional[dict]:
        f = service.find(state, fid)
        if f is None:
            return None
        v = service.latest(f)
        ft = f.get("ft", {})
        fields = state["config"]["fields"]
        return {"f": f, "v": v, "ft": ft, "lane": service.lane(state, f),
                "review_fields": [x for x in fields if x["vis"]["reviewer"] and rules.has(v, x["key"])],
                "all_fields": [x for x in fields if x["vis"]["reviewer"]],
                "blocked": any(r["status"] != "closed" for r in f["requests"]),
                "label": lambda k: rules.label(k, fields),
                "summary": f"Revenue {money(v['revenue'])}, expenses {money(v['expenses'])}, net {money(v['netReported'])}. "
                           f"{v['clients']} active clients; {v['complaintsRec']} complaints received, "
                           f"{v['complaintsRes']} resolved. Summary built from submitted values only.",
                "sample_every": rules.FT_SAMPLE_EVERY}

    @app.get("/reviewer", response_class=HTMLResponse)
    def reviewer_page(request: Request):
        guard(request, "reviewer")
        state = app.state.store.read()
        return render(request, "reviewer.html", {"live": live_ctx(state, "all"),
                                                 "detail": detail_ctx(state, state.get("selected") or "")})

    @app.get("/reviewer/live", response_class=HTMLResponse)
    def reviewer_live(request: Request, lane: str = "all"):
        guard(request, "reviewer")
        return render(request, "_live.html", {"live": live_ctx(app.state.store.read(), lane)})

    @app.get("/reviewer/filing/{fid}", response_class=HTMLResponse)
    def reviewer_filing(request: Request, fid: str):
        guard(request, "reviewer")
        state = app.state.store.read()
        app.state.store.transact(lambda s: s.__setitem__("selected", fid))
        return render(request, "_detail.html", {"detail": detail_ctx(state, fid)})

    @app.post("/reviewer/flag/{fid}/{flag_id}", response_class=HTMLResponse)
    def reviewer_flag(request: Request, fid: str, flag_id: str, outcome: str = Form(...)):
        guard(request, "reviewer")
        if outcome in ("confirmed", "dismissed"):
            app.state.store.transact(lambda s: service.decide_flag(s, fid, flag_id, outcome))
        return render(request, "_detail.html", {"detail": detail_ctx(app.state.store.read(), fid)})

    @app.post("/reviewer/request/{fid}", response_class=HTMLResponse)
    async def reviewer_request(request: Request, fid: str):
        acc = guard(request, "reviewer")
        form = await request.form()
        fields = [v for k, v in form.multi_items() if k == "rqf"]
        text = str(form.get("text", ""))
        holder = {}
        app.state.store.transact(lambda s: holder.update(err=service.send_request(s, fid, fields, text, acc["username"])))
        state = app.state.store.read()
        d = detail_ctx(state, fid)
        return render(request, "_detail.html", {"detail": d, "error": holder.get("err")})

    @app.post("/reviewer/request/{fid}/{rid}/close", response_class=HTMLResponse)
    def reviewer_close(request: Request, fid: str, rid: str):
        guard(request, "reviewer")
        app.state.store.transact(lambda s: service.close_request(s, fid, rid))
        return render(request, "_detail.html", {"detail": detail_ctx(app.state.store.read(), fid)})

    @app.post("/reviewer/approve/{fid}", response_class=HTMLResponse)
    def reviewer_approve(request: Request, fid: str):
        acc = guard(request, "reviewer")
        holder = {}
        app.state.store.transact(lambda s: holder.update(err=service.approve(s, fid, acc["username"])))
        return render(request, "_detail.html", {"detail": detail_ctx(app.state.store.read(), fid), "error": holder.get("err")})

    # ------------------------------------------------------------ admin
    @app.get("/admin", response_class=HTMLResponse)
    def admin_page(request: Request):
        guard(request, "admin")
        state = app.state.store.read()
        flash = request.session.pop("flash", "")
        return render(request, "admin.html", {"accounts": state["accounts"], "access": state["access"][:20],
                                              "roles": service.ROLES, "flash": flash, "error": ""})

    @app.post("/admin/accounts")
    def admin_create(request: Request, name: str = Form(""), username: str = Form(""), role: str = Form("reviewer"),
                     scope: str = Form("")):
        guard(request, "admin")
        holder = {}
        app.state.store.transact(lambda s: holder.update(res=service.create_account(s, name, username, role, scope)))
        err, pw = holder["res"]
        if err:
            request.session["flash"] = ""
            return render(request, "admin.html", {"accounts": app.state.store.read()["accounts"],
                                                  "access": app.state.store.read()["access"][:20],
                                                  "roles": service.ROLES, "flash": "", "error": err}, status=400)
        request.session["flash"] = f"Created {username.strip().lower()}. Temporary password, shown once: {pw}"
        return RedirectResponse("/admin", status_code=303)

    @app.post("/admin/accounts/{username}/role")
    def admin_role(request: Request, username: str, role: str = Form(...)):
        guard(request, "admin")
        if role in service.ROLES:
            app.state.store.transact(lambda s: service.set_role(s, username, role))
        return RedirectResponse("/admin", status_code=303)

    @app.post("/admin/accounts/{username}/toggle")
    def admin_toggle(request: Request, username: str):
        guard(request, "admin")
        app.state.store.transact(lambda s: service.toggle_active(s, username))
        return RedirectResponse("/admin", status_code=303)

    @app.post("/admin/accounts/{username}/unlock")
    def admin_unlock(request: Request, username: str):
        guard(request, "admin")
        app.state.store.transact(lambda s: service.unlock(s, username))
        return RedirectResponse("/admin", status_code=303)

    @app.post("/admin/accounts/{username}/reset")
    def admin_reset(request: Request, username: str):
        guard(request, "admin")
        pw = app.state.store.transact(lambda s: service.reset_password(s, username))
        request.session["flash"] = f"New temporary password for {username}, shown once: {pw}"
        return RedirectResponse("/admin", status_code=303)

    # ------------------------------------------------------------ super admin
    @app.get("/super", response_class=HTMLResponse)
    def super_page(request: Request):
        guard(request, "super")
        state = app.state.store.read()
        return render(request, "super.html", {"draft": state["draft"], "live_version": state["config"]["version"],
                                              "groups": ["licensee", "reviewer", "admin"], "message": ""})

    @app.post("/super/draft")
    async def super_draft(request: Request):
        guard(request, "super")
        form = await request.form()

        def go(state):
            for f in state["draft"]["fields"]:
                service.set_draft(state, f["key"], "req", f"req_{f['key']}" in form)
                for g in ("licensee", "reviewer", "admin"):
                    service.set_draft(state, f["key"], "vis", f"vis_{f['key']}_{g}" in form, g)
        app.state.store.transact(go)
        return RedirectResponse("/super", status_code=303)

    @app.post("/super/publish")
    def super_publish(request: Request, reminders: str = Form("30, 14, 7, 1")):
        guard(request, "super")
        app.state.store.transact(lambda s: service.publish(s, reminders))
        return RedirectResponse("/super", status_code=303)

    # ------------------------------------------------------------ background simulator
    if start_peers:
        def simulate():
            while True:
                time.sleep(2)
                if random.random() < 0.5:
                    app.state.store.transact(service.peer_tick)
        threading.Thread(target=simulate, daemon=True).start()

    return app


def form_values(form, fields: list, licensee_only: bool = False, present_only: bool = False) -> dict:
    """Read the submitted field values. Numbers become floats; blanks stay empty strings.

    present_only: skip fields missing from the form. Browsers do not send disabled inputs,
    so a correction form must not blank the fields the reviewer did not open up.
    """
    out = {}
    for f in fields:
        if licensee_only and not f["vis"]["licensee"]:
            continue
        if present_only and f["key"] not in form:
            continue
        raw = str(form.get(f["key"], "")).strip()
        if f["type"] == "number" or f["type"] == "integer":
            out[f["key"]] = float(raw) if raw else ""
        else:
            out[f["key"]] = raw
    return out
