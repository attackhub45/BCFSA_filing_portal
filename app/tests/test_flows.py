"""End-to-end flows through the web layer, against a fresh database per test."""
import pytest
from fastapi.testclient import TestClient

from portal.web import create_app


@pytest.fixture()
def app(tmp_path):
    return create_app(str(tmp_path / "test.db"), start_peers=False, secret="test-secret")


def login(app, username, password):
    client = TestClient(app)
    r = client.post("/login", data={"username": username, "password": password}, follow_redirects=False)
    assert r.status_code == 303, r.text
    return client


def licensee_form(**over):
    data = {"entity": "Alder Trust Co.", "period": "2026-12-31", "revenue": "1250000", "expenses": "930000",
            "netReported": "320000", "clients": "4000", "complaintsRec": "45", "complaintsRes": "44",
            "contact": "compliance@alder.example"}
    data.update({k: str(v) for k, v in over.items()})
    return data


def test_login_page_and_wrong_password(app):
    client = TestClient(app)
    assert client.get("/login").status_code == 200
    r = client.post("/login", data={"username": "alder.lead", "password": "nope"})
    assert r.status_code == 401
    assert "Username or password is incorrect." in r.text


def test_account_locks_after_five_failures(app):
    client = TestClient(app)
    for _ in range(5):
        client.post("/login", data={"username": "alder.lead", "password": "bad"})
    r = client.post("/login", data={"username": "alder.lead", "password": "Demo-Licensee-1"})
    assert r.status_code == 401
    assert "locked" in r.text.lower()


def test_each_role_sees_only_its_own_portal(app):
    licensee = login(app, "alder.lead", "Demo-Licensee-1")
    assert licensee.get("/reviewer", follow_redirects=False).headers["location"] == "/licensee"
    assert licensee.get("/admin", follow_redirects=False).headers["location"] == "/licensee"
    reviewer = login(app, "priya.shah", "Demo-Reviewer-1")
    assert reviewer.get("/licensee", follow_redirects=False).headers["location"] == "/reviewer"
    assert reviewer.get("/super", follow_redirects=False).headers["location"] == "/reviewer"


def test_anonymous_is_sent_to_login(app):
    client = TestClient(app)
    assert client.get("/licensee", follow_redirects=False).headers["location"] == "/login"


def test_hard_check_blocks_submission_and_shows_message(app):
    client = login(app, "alder.lead", "Demo-Licensee-1")
    r = client.post("/licensee/submit", data=licensee_form(netReported="1"))
    assert r.status_code == 400
    assert "Net income reported must equal revenue minus expenses." in r.text


def test_consistent_return_goes_to_fast_track(app):
    client = login(app, "alder.lead", "Demo-Licensee-1")
    r = client.post("/licensee/submit", data=licensee_form())
    assert r.status_code == 200
    assert "fast-track review lane" in r.text


def test_reviewer_sees_live_queue_and_flagged_return(app):
    reviewer = login(app, "priya.shah", "Demo-Reviewer-1")
    r = reviewer.get("/reviewer/live?lane=all")
    assert r.status_code == 200
    assert "FIL-103" in r.text and "Review queue" in r.text


def test_clarification_scopes_editing_and_blocks_approval(app):
    reviewer = login(app, "priya.shah", "Demo-Reviewer-1")
    licensee = login(app, "alder.lead", "Demo-Licensee-1")

    # Approval is refused while a clarification request is responded but not closed.
    r = reviewer.post("/reviewer/approve/FIL-103")
    assert "Close open requests before approving." in r.text

    # New request on the complaints fields.
    reviewer.post("/reviewer/request/FIL-103", data={"rqf": ["complaintsRec"], "text": "Please confirm complaints."})
    page = licensee.get("/licensee").text
    assert "Clarification requested on FIL-103" in page

    # The licensee tries to change a locked field: refused.
    bad = licensee_form(period="2026-09-30", revenue="1350000", expenses="1020000", netReported="330000",
                        clients="2400", complaintsRec="59", complaintsRes="58", contact="compliance@alder.example")
    r = licensee.post("/licensee/resubmit/FIL-103", data=bad)
    assert "You can change only" in r.text


def test_correction_creates_a_new_version_and_closes_editing(app):
    reviewer = login(app, "priya.shah", "Demo-Reviewer-1")
    licensee = login(app, "alder.lead", "Demo-Licensee-1")
    reviewer.post("/reviewer/request/FIL-103", data={"rqf": ["complaintsRec"], "text": "Please confirm."})
    fix = {"complaintsRec": "60"}  # must stay at or above the 58 complaints already resolved
    r = licensee.post("/licensee/resubmit/FIL-103", data=fix)
    assert "Correction submitted" in r.text
    # Editing is now closed until the reviewer asks again.
    r = licensee.post("/licensee/resubmit/FIL-103", data=fix)
    assert "Editing is closed" in r.text


def test_closing_the_request_allows_approval(app):
    reviewer = login(app, "priya.shah", "Demo-Reviewer-1")
    reviewer.post("/reviewer/request/FIL-103", data={"rqf": ["complaintsRec"], "text": "Please confirm."})
    filing = next(f for f in app.state.store.read()["filings"] if f["id"] == "FIL-103")
    # The seeded request RQ-101 is already answered and still needs closing before approval.
    for req in filing["requests"]:
        if req["status"] != "closed":
            reviewer.post(f"/reviewer/request/FIL-103/{req['id']}/close")
    r = reviewer.post("/reviewer/approve/FIL-103")
    assert "Close open requests before approving." not in r.text
    assert app.state.store.read()["filings"][2]["status"] == "approved"


def test_admin_creates_account_and_new_user_can_sign_in(app):
    admin = login(app, "marc.levesque", "Demo-Admin-1")
    assert admin.get("/reviewer", follow_redirects=False).headers["location"] == "/admin"
    r = admin.post("/admin/accounts", data={"name": "Jo Tanaka", "username": "jo.tanaka", "role": "reviewer",
                                            "scope": "Insurance returns"}, follow_redirects=False)
    assert r.status_code == 303
    page = admin.get("/admin").text
    assert "Temporary password, shown once:" in page
    temp = page.split("Temporary password, shown once:")[1].split("<")[0].strip()
    jo = login(app, "jo.tanaka", temp)
    assert jo.get("/reviewer").status_code == 200


def test_super_admin_publishes_a_new_configuration_version(app):
    sup = login(app, "super.admin", "Demo-Super-1")
    page = sup.get("/super").text
    assert "live version 1" in page
    sup.post("/super/publish", data={"reminders": "30, 21, 7"})
    assert "live version 2" in sup.get("/super").text


def test_assistant_refuses_legal_questions_and_personal_details(app):
    licensee = login(app, "alder.lead", "Demo-Licensee-1")
    r = licensee.post("/licensee/ask", data={"q": "Am I legally required to file within 30 days?"})
    assert "cannot give legal or regulatory advice" in r.text
    r = licensee.post("/licensee/ask", data={"q": "My email is jane@alder.example"})
    assert "do not type personal details" in r.text.lower()
    r = licensee.post("/licensee/ask", data={"q": "What does complaints resolved mean?"})
    assert "Complaints resolved" in r.text
