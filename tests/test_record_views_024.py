"""Spec 024 Story 3 (FR-007 to FR-009, issue #142): a record of which staff member opened which patient's record.

One wrapper writes every row, from one table that classifies every clinic route. So the proof has three parts: the
table covers exactly the routes the app registers; every one-patient entry can name its patient from what that
route carries; and a set of real requests, one of each kind, writes the rows it should."""

import json
from datetime import timedelta
from pathlib import Path

import pytest

from src.clinic import access_log, people, video
from src.portal import accounts, messages, plans
from src.ptlog.store import SessionStore
from tests.clinic_helpers import H, client, seed, sign_in

POSE = Path(__file__).resolve().parent / "fixtures" / "pose"


@pytest.fixture
def world(tmp_db, fake_clock):
    made = seed(tmp_db, fake_clock)
    with SessionStore(tmp_db, clock=fake_clock).open() as s:
        messages.set_enabled(s, "P-001", True)
        messages.send(s, "P-001", "patient", "Is some swelling normal?")
        sid = s.start_session("P-001", "video", "clip", {})
        s.end_session(sid)
    with client(tmp_db, fake_clock) as c:
        sign_in(c)
        yield c, tmp_db, fake_clock, made, sid


def rows(db, clock):
    with SessionStore(db, clock=clock).open() as s:
        return [(r["account_id"], r["patient_id"], r["area"], r["how"]) for r in reversed(s.record_views())]


# ---- the table ----------------------------------------------------------------------------------------------

def test_the_table_lists_exactly_the_routes_the_app_registers(tmp_db, fake_clock):
    with client(tmp_db, fake_clock) as c:
        registered = {f"{m} {r.path[len('/therapist'):] or '/'}" for r in c.app.state.registry for m in r.methods}
    assert registered - set(access_log.ROUTES) == set(), "a route nobody has classified"
    assert set(access_log.ROUTES) - registered == set(), "the table names a route that is gone"


def test_a_route_nobody_classified_stops_the_app(tmp_db, fake_clock, monkeypatch):
    without = {k: v for k, v in access_log.ROUTES.items() if k != "GET /dashboard"}
    monkeypatch.setattr(access_log, "ROUTES", without)
    with pytest.raises(KeyError, match="GET /dashboard"):
        with client(tmp_db, fake_clock):
            pass


def test_every_one_patient_entry_can_name_its_patient(tmp_db, fake_clock):
    """From what the route itself carries: its path's patient code, its path's session number, or its body."""
    seed(tmp_db, fake_clock)
    with SessionStore(tmp_db, clock=fake_clock).open() as s:
        sid = s.start_session("P-001", "video", "clip", {})
        s.end_session(sid)
        one_patient = {k: v for k, v in access_log.ROUTES.items() if v is not None and v.kind == access_log.PATIENT}
        assert len(one_patient) >= 60
        for key, opens in one_patient.items():
            method, path = key.split(" ", 1)
            if opens.who == "path":
                assert "{patient_id}" in path, key
                params, body = {"patient_id": "P-001"}, None
            elif opens.who == "session":
                assert "{session_id:int}" in path and "{patient_id}" not in path, key
                params, body = {"session_id": sid}, None
            else:
                assert "{patient_id}" not in path, key
                params, body = {}, {"patient_id": "P-001"}
            assert access_log.patient_of(s, opens, params, body) == "P-001", key
            assert access_log.how_of(opens, method) in access_log.HOWS, key
        every_path_with_a_patient = [k for k in access_log.ROUTES if "{patient_id}" in k or "{session_id:int}" in k]
        assert all(access_log.ROUTES[k] is not None for k in every_path_with_a_patient)     # none left as "neither"


def test_a_code_that_is_not_a_patient_code_is_never_written(tmp_db, fake_clock):
    with SessionStore(tmp_db, clock=fake_clock).open() as s:
        opens = access_log.P("Overview")
        for junk in ("", "  ", "x" * 80, "P-001; DROP", None, 7):
            assert access_log.patient_of(s, opens, {"patient_id": junk}, None) is None
            assert access_log.record(s, 1, opens, "GET", {"patient_id": junk}) is False
        assert s.record_views() == []


# ---- real requests, one of each kind ------------------------------------------------------------------------

def test_opening_changing_exporting_and_listing_each_write_their_row(world):
    c, db, clock, made, sid = world
    me = made["therapist"].id
    assert c.get("/therapist/dashboard").status_code == 200
    assert c.get("/therapist/patients/P-001").status_code == 200
    assert c.get("/therapist/patients/P-001/exercises").status_code == 200
    assert c.post("/therapist/api/patients/P-001/details", json={"label": "Knee", "notes": ""}, headers=H).status_code == 200
    assert c.get(f"/therapist/logs/{sid}").status_code == 200
    assert c.get(f"/therapist/logs/{sid}/reps.csv").status_code == 200
    assert c.get("/therapist/inbox/P-001").status_code == 200
    assert c.get("/therapist/review/P-001/export/csv").status_code in (200, 404)
    assert rows(db, clock)[:7] == [
        (me, None, "Dashboard", "view"),
        (me, "P-001", "Overview", "view"),
        (me, "P-001", "Exercises", "view"),
        (me, "P-001", "Details", "change"),
        (me, "P-001", "Session log", "view"),
        (me, "P-001", "Session log", "export"),
        (me, "P-001", "Conversation", "view"),
    ]


def test_a_video_analysis_names_its_patient_from_the_form(world):
    c, db, clock, made, _ = world
    d = json.loads((POSE / "Squats.demo.video.mp4.movenet.json").read_text())
    r = c.post("/therapist/api/video", json={"patient_id": "P-001", "exercise": "squat", "w": d["w"], "h": d["h"],
                                             "frames": d["frames"], "pose_model": d["model"]}, headers=H)
    assert r.status_code == 201
    assert (made["therapist"].id, "P-001", "Video analysis", "change") in rows(db, clock)


def test_nothing_is_written_for_what_was_not_opened(world):
    c, db, clock, made, _ = world
    assert c.get("/therapist/patients/P-002").status_code == 404                  # another therapist's patient
    assert c.get("/therapist/patients/P-999").status_code == 404
    assert c.post("/therapist/api/patients/P-001/details", json={"label": "Jane Doe", "notes": ""}, headers=H).status_code == 400
    assert c.get("/therapist/settings").status_code == 200
    assert c.get("/therapist/api/needs").status_code == 200
    assert c.get("/therapist/people").status_code == 200
    assert rows(db, clock) == []


def test_the_same_view_is_written_once_a_minute_and_changes_always(world):
    c, db, clock, made, _ = world
    for _ in range(3):
        c.get("/therapist/patients/P-001")
    assert len(rows(db, clock)) == 1
    clock.advance(61)
    c.get("/therapist/patients/P-001")
    assert len(rows(db, clock)) == 2
    for n in range(3):
        c.post("/therapist/api/patients/P-001/details", json={"label": f"Knee {n}", "notes": ""}, headers=H)
    assert [r[3] for r in rows(db, clock)] == ["view", "view", "change", "change", "change"]


def test_each_person_gets_their_own_rows(tmp_db, fake_clock):
    made = seed(tmp_db, fake_clock)
    with client(tmp_db, fake_clock) as c:
        sign_in(c, "rivera")
        assert c.get("/therapist/patients/P-002").status_code == 200
        assert c.get("/therapist/patients/P-001").status_code == 404
    assert rows(tmp_db, fake_clock) == [(made["rivera"].id, "P-002", "Overview", "view")]


# ---- the rows outlive everything (FR-007) -------------------------------------------------------------------

def test_the_rows_outlive_the_patient_and_the_account(world):
    c, db, clock, made, _ = world
    c.get("/therapist/patients/P-001")
    assert c.post("/therapist/api/patients/P-001/archive", json={"confirm": "P-001"}, headers=H).status_code == 200
    with SessionStore(db, clock=clock).open() as s:
        assert s.get_patient("P-001") is None
        s.erase_patient("P-001", made["sam"].id)                        # the clinical data is gone for good
        s.conn.execute("DELETE FROM accounts WHERE id = ?", (made["therapist"].id,))
        s.conn.commit()
        kept = [(r["patient_id"], r["area"], r["how"]) for r in reversed(s.record_views(patient_id="P-001"))]
        assert kept == [("P-001", "Overview", "view"), ("P-001", "Archive", "change")]
        assert access_log.lines_for_patient(s, "P-001")[0][1] == "a removed account"


def test_no_route_and_no_store_method_changes_or_removes_a_row():
    assert [n for n in dir(SessionStore) if n.startswith("record_view")] == [
        "record_view_add", "record_view_last", "record_views"]
    assert not any("record_views" in key or "access" in key.split(" ")[1].split("/")[1:2] for key in access_log.ROUTES
                   if key.startswith("POST") and "access/" not in key)


# ---- where it is shown (FR-009) -----------------------------------------------------------------------------

def test_the_details_tab_shows_who_opened_the_record(world):
    c, db, clock, made, _ = world
    page = c.get("/therapist/patients/P-001/details").text
    assert "Who has opened this record" in page and "Nobody has opened this record" in page
    c.get("/therapist/patients/P-001/exercises")
    clock.advance(120)
    page = c.get("/therapist/patients/P-001/details").text
    assert "Opened Exercises" in page and "Opened Details" in page and "<td>Therapist</td>" in page


def test_history_has_a_record_access_filter_for_admins_only(world):
    c, db, clock, made, _ = world
    c.get("/therapist/dashboard")
    c.get("/therapist/patients/P-001")
    page = c.get("/therapist/people/history?kind=access").text
    assert "Record access" in page and "Opened Overview" in page and "<td>P-001</td>" in page
    assert "Opened Dashboard" in page and "<td>the caseload</td>" in page
    assert "Opened Overview" not in c.get("/therapist/people/history").text        # not mixed into the default view
    with SessionStore(db, clock=clock).open() as s:
        with pytest.raises(accounts.NotAllowed):
            people.history(s, s.account_get(made["rivera"].id), "access")
    c.post("/therapist/api/logout", json={}, headers=H)
    sign_in(c, "rivera")
    assert c.get("/therapist/people/history?kind=access").status_code == 403


def test_an_admin_who_is_not_a_therapist_sees_the_rows_by_code_only(world):
    c, db, clock, made, _ = world
    c.get("/therapist/patients/P-001")
    c.post("/therapist/api/logout", json={}, headers=H)
    sign_in(c, "sam")                                                              # admin, no clinical pages
    page = c.get("/therapist/people/history?kind=access").text
    assert "Opened Overview" in page and "P-001" in page
    assert c.get("/therapist/patients/P-001").status_code == 403
