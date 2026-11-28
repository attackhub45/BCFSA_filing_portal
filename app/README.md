# BCFSA Filing Portal: Python app

A Python version of the HTML prototype in `../prototype/index.html`. It covers the same four portals: licensee filing, reviewer review, admin accounts, and super admin field configuration. The business rules are the same, now in Python and tested.

## Front end recommendation

Use **server-rendered HTML with FastAPI, Jinja2 and HTMX**, with plain CSS (the BCFSA palette, already in `portal/static/app.css`).

Why this fits the portal:

- **Rules stay on the server.** The prototype repeated its validation and fast-track rules in JavaScript. Here they exist once, in `portal/rules.py`, and every page uses them. The licensee form, the reviewer queue and the approval gate cannot disagree.
- **Accessible by default.** Real forms, labels and buttons meet WCAG 2.1 AA (NFR-13) more easily than a client-side app, and the pages work without JavaScript.
- **Live updates without a heavy client.** The reviewer queue refreshes every two seconds through HTMX, which needs about 50 KB of JavaScript (pinned, vendored, no CDN at run time).
- **One small team, one language.** The data, rules and UI are all Python. Databricks SQL is reached from the same code.
- **Easy to host.** It deploys as a single Python web service, which Databricks Apps can run. Check the current Databricks Apps documentation for the exact configuration.

Alternatives considered:

| Option | Good for | Why not first |
| --- | --- | --- |
| **Streamlit** | Quick internal demos and dashboards | Weak control of layout, sessions and roles. Hard to meet WCAG and to keep multi-step forms clean. |
| **Dash** | Interactive analytics dashboards | Strong for charts, heavier for form-based workflows. Use it, or Databricks SQL dashboards, for the analytics pages later. |
| **NiceGUI** | Python-only UI with live updates | Quick to build, but less mature for accessibility and for a long-lived government UI. |
| **React or Vue SPA on FastAPI** | Rich, app-like UX at scale | Two codebases, a build pipeline, and the rules again in JavaScript unless shared through an API. Revisit if the UX outgrows server rendering. |

## Run it

From the `app` folder:

```powershell
cd "C:\Users\frank\BCFSA - app\app"
python -m pip install -r requirements.txt
python -m pytest -q
python -m uvicorn main:app --reload
```

Then open <http://127.0.0.1:8000/login>. Demo accounts are listed on the sign-in page.

The data is kept in `bcfsa_prototype.db`, created in the working folder. Delete the file to reset the demo.

## Layout

```
app/
  main.py                  entry point (uvicorn main:app)
  requirements.txt
  portal/
    rules.py               business rules: hard checks, flags, fast-track (pure functions)
    security.py            PBKDF2 password hashing, temporary passwords
    store.py               storage: one JSON document in SQLite, changed under a lock
    service.py             portal operations on the state (submit, resubmit, clarify, approve, accounts, config)
    web.py                 FastAPI routes for the four roles, sessions, HTMX partials
    templates/             Jinja2 pages and partials
    static/                app.css, htmx.min.js (1.9.12, vendored)
  tests/
    test_rules.py          unit tests for the rules and password hashing
    test_flows.py          end-to-end tests through the web layer
```

## What the tests cover

- Hard checks block a return; flags never do.
- Fast-track: the 15% band, the contact check, the flag check and the 1-in-10 quality sample.
- Sign-in: wrong password, lockout after five failures, and each role only sees its own portal.
- Clarification: approval is blocked while a request is open, the licensee can edit only the fields the request names, and a correction creates a new version and closes editing.
- Admin: creating an account shows the temporary password once, and the new user can sign in with it.
- Super admin: publishing a draft creates a new configuration version.
- Assistant: refuses legal questions and personal details.

## What changed from the HTML prototype

- **Passwords.** PBKDF2-HMAC-SHA256 with 310,000 iterations, instead of single-round SHA-256.
- **Storage.** A single SQLite document, instead of browser storage. Routes call `Store.transact()` only, so the production store can replace it in one file.
- **Live simulation.** A background thread files simulated licensee returns every few seconds. Tests turn it off.
- **Session.** A signed session cookie, instead of `sessionStorage`.

## Not for production yet

- The demo passwords are printed on the sign-in page. Remove that for any shared environment.
- Sessions and the data store are for one process. Production needs a database (the Databricks schema in `../database/databricks`) and a shared session store.
- There is no multi-factor sign-in, no forced password change at first sign-in, and no CSRF token on forms. Add them before real use (NFR-02, and standard form protection).
- The assistant matches keywords. It is not a language model, and it does not send anything to a model provider.
- The app has been tested with pytest and by viewing the pages in a browser. It has not been load tested or security tested.
