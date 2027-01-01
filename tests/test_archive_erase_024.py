"""Spec 024 Story 4 (FR-010 to FR-014, issue #144): delete becomes archive; an admin restores, or erases the
clinical data and keeps the audit trail."""

from datetime import date

import pytest

from src.clinic import access_log
from src.portal import access, accounts, messages, plans
from src.ptlog.models import (BuiltinPatientError, DuplicatePatientError, ExerciseSetInfo, PatientNotFoundError,
                              PTLogError, RepEvent)
from src.ptlog.store import AUDIT_TABLES, SessionStore
from tests.clinic_helpers import H, PASSWORD, client, seed, sign_in

KEY = b"k" * 32


def _fill(s, pid="P-001"):
    """A patient with a bit of everything: a session with reps, a message, a check-in, a program, a visit, an
    access code, their own account, an AI call, and a row in the access record."""
    sid = s.start_session(pid, "video", "clip", {})
    set_id = s.open_set(sid, ExerciseSetInfo("squat", "Squat", "bilateral", 10, 170.0, 90.0))
    s.add_rep(set_id, RepEvent(1, 90.0, 170.0, 80.0, 2.0, 80.0, s._now(), 30))
    s.end_session(sid)
    messages.set_enabled(s, pid, True)
    messages.send(s, pid, "patient", "Is some swelling normal?")
    s.entry_add(pid, "checkin", {"pain": 3, "note": "ok"}, 3, s._now(), "c-1", "standalone", None, False, False)
    s.assign_program(pid, "custom", "Custom", ["squat"], 3, start_date=date(2026, 3, 1))
    plans.schedule(s, pid, "2026-04-06T10:00", 30, "Re-check")
    code, _ = access.issue_code(s, KEY, pid)
    token = access.sign_in(s, KEY, code, "phone", access.LoginLimiter(clock=s.clock), clock=s.clock)
    accounts.create_account(s, username="kim" if pid == "P-001" else "kim" + pid[-3:], display_name="Kim",
                            password=PASSWORD, role="patient", patient_id=pid)
    s.assist_call_add(pid, 1, "summary", "m", 10, 5, "ok")
    s.record_view_add(1, pid, "Overview", "view")
    return sid, code, token


def _counts(s):
    return {t: s.conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
            for (t,) in s.conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}


def _rows_about(s, pid):
    """{table: rows that name the patient}, found from the schema: a foreign key to patients, or a patient_id column."""
    found = {}
    for (t,) in s.conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
        if t == "patients":
            continue
        cols = {r[3] for r in s.conn.execute(f'PRAGMA foreign_key_list("{t}")') if r[2] == "patients"}
        if any(r[1] == "patient_id" for r in s.conn.execute(f'PRAGMA table_info("{t}")')):
            cols.add("patient_id")
        n = sum(s.conn.execute(f'SELECT COUNT(*) FROM "{t}" WHERE "{c}" = ?', (pid,)).fetchone()[0] for c in cols)
        if cols:
            found[t] = n
    return found


@pytest.fixture
def store(tmp_db, fake_clock):
    made = seed(tmp_db, fake_clock)
    with SessionStore(tmp_db, clock=fake_clock).open() as s:
        yield s, made


# ---- archive (FR-010) -------------------------------------------------------------------------------------------

def test_an_archived_patient_is_gone_from_every_read_and_nothing_is_removed(store):
    s, made = store
    sid, code, token = _fill(s)
    before = _counts(s)
    s.archive_patient("P-001", made["therapist"].id)
    assert s.get_patient("P-001") is None and "P-001" not in [p.id for p in s.list_patients()]
    assert all(r.patient_id != "P-001" for r in s.list_sessions())
    with pytest.raises(PTLogError):
        s.load_session(sid)
    assert "P-001" not in s.messages_unread("patient")
    assert "P-001" not in s.caseload_patients(made["therapist"].id) and "P-001" not in s.unassigned_patients()
    assert "P-001" not in accounts.visible_patient_ids(s, made["therapist"])
    after = _counts(s)
    changed = {t: (before[t], after[t]) for t in before if before[t] != after[t]}
    assert changed == {"portal_sessions": (1, 0), "account_audit": (before["account_audit"], before["account_audit"] + 1),
                       "portal_audit": (before["portal_audit"], before["portal_audit"] + 1)}       # the code was revoked
    assert s.account_audit_list(1)[0] == {"at": s._now(), "event": "patient_archived",
                                          "actor": made["therapist"].id, "subject": "P-001"}
    assert s.get_patient("P-002") is not None                           # nobody else is touched


def test_archiving_ends_the_patients_own_access(store):
    s, made = store
    _, code, token = _fill(s)
    limiter = access.LoginLimiter(clock=s.clock)
    s.archive_patient("P-001", made["therapist"].id)
    assert access.current_patient(s, token, clock=s.clock) is None
    with pytest.raises(access.AccessDenied):
        access.sign_in(s, KEY, code, "phone", limiter, clock=s.clock)
    with pytest.raises(access.AccessDenied):
        accounts.patient_sign_in(s, "kim", PASSWORD, "phone", limiter, clock=s.clock)


def test_the_built_in_patient_and_unknown_codes_cannot_be_archived(store):
    s, made = store
    with pytest.raises(BuiltinPatientError):
        s.archive_patient("unassigned", 1)
    with pytest.raises(PatientNotFoundError):
        s.archive_patient("P-999", 1)
    s.archive_patient("P-001", 1)
    with pytest.raises(PatientNotFoundError):
        s.archive_patient("P-001", 1)                                   # already archived: not there to archive


def test_a_therapist_limited_to_their_caseload_cannot_archive_someone_elses(store):
    s, made = store
    accounts.restrict(s, made["rivera"])
    with pytest.raises(PatientNotFoundError):
        s.archive_patient("P-001", made["rivera"].id)


# ---- restore (FR-011) -------------------------------------------------------------------------------------------

def test_restore_brings_everything_back_except_the_access_code(store):
    s, made = store
    sid, code, token = _fill(s)
    s.archive_patient("P-001", made["therapist"].id)
    assert [(a["id"], a["archived_by"], a["therapist_id"]) for a in s.archived_patients()] == [
        ("P-001", made["therapist"].id, made["therapist"].id)]
    s.restore_patient("P-001", made["sam"].id)
    assert s.get_patient("P-001").session_count == 1 and s.load_session(sid).patient_id == "P-001"
    assert "P-001" in s.caseload_patients(made["therapist"].id) and s.archived_patients() == []
    assert s.portal_status("P-001").state != "active"                   # the old code stays revoked
    assert s.account_audit_list(1)[0]["event"] == "patient_restored"
    with pytest.raises(PatientNotFoundError):
        s.restore_patient("P-001", made["sam"].id)                      # nothing archived under that code now


# ---- erase (FR-012) ---------------------------------------------------------------------------------------------

def test_erase_needs_an_archived_patient(store):
    s, made = store
    _fill(s)
    with pytest.raises(PTLogError, match="Archive"):
        s.erase_patient("P-001", made["sam"].id)
    assert s.get_patient("P-001") is not None


def test_after_an_erase_only_the_audit_tables_name_the_patient(store, tmp_path):
    """SC-004, checked against the schema itself, so a table added later is caught."""
    s, made = store
    _fill(s)
    _fill(s, "P-002")
    export = tmp_path / "P-001_review.csv"
    export.write_text("x")
    s.record_review_export("P-001", "review_csv", "all", export)
    (s.media_dir / "P-001").mkdir(parents=True)
    (s.media_dir / "P-001" / "clip.mp4").write_bytes(b"x")
    other_before = _rows_about(s, "P-002")
    s.archive_patient("P-001", made["therapist"].id)
    report = s.erase_patient("P-001", made["sam"].id)
    assert (report.patient_id, report.sessions, report.export_files) == ("P-001", 1, 1)
    left = {t: n for t, n in _rows_about(s, "P-001").items() if n}
    assert set(left) <= set(AUDIT_TABLES) and left["portal_audit"] >= 3 and left["record_views"] == 1
    assert left["assist_calls"] == 1
    assert not export.exists() and not (s.media_dir / "P-001" / "clip.mp4").exists()
    # no orphan is left behind in a grandchild table
    assert s.conn.execute("SELECT COUNT(*) FROM exercise_sets WHERE session_id NOT IN (SELECT id FROM sessions)").fetchone()[0] == 0
    assert s.conn.execute("SELECT COUNT(*) FROM reps WHERE set_id NOT IN (SELECT id FROM exercise_sets)").fetchone()[0] == 0
    assert s.conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert _rows_about(s, "P-002") == other_before                      # the other patient keeps every row
    events = [(e["event"], e["actor"], e["subject"]) for e in s.account_audit_list(2)]
    assert events == [("patient_erased", made["sam"].id, "P-001"), ("patient_archived", made["therapist"].id, "P-001")]


def test_the_code_stays_as_a_marker_and_is_never_reused(store):
    s, made = store
    _fill(s)
    s.archive_patient("P-001", 1)
    s.erase_patient("P-001", made["sam"].id)
    row = dict(s.conn.execute("SELECT * FROM patients WHERE id = 'P-001'").fetchone())
    assert (row["label"], row["notes"], row["erased_by"]) == (None, None, made["sam"].id) and row["erased_at"]
    assert s.get_patient("P-001") is None and s.archived_patients() == []
    with pytest.raises(DuplicatePatientError):
        s.add_patient("P-001")
    with pytest.raises(PatientNotFoundError):
        s.restore_patient("P-001", made["sam"].id)
    with pytest.raises(PatientNotFoundError):
        s.erase_patient("P-001", made["sam"].id)


def test_a_table_added_later_is_emptied_too(store):
    s, made = store
    s.conn.executescript("""
        CREATE TABLE future_notes (id INTEGER PRIMARY KEY, who TEXT REFERENCES patients(id) ON DELETE CASCADE, body TEXT);
        CREATE TABLE future_tags (id INTEGER PRIMARY KEY, patient_id TEXT, tag TEXT);
        INSERT INTO future_notes (who, body) VALUES ('P-001', 'a'), ('P-002', 'b');
        INSERT INTO future_tags (patient_id, tag) VALUES ('P-001', 'a'), ('P-002', 'b');
    """)
    s.archive_patient("P-001", 1)
    s.erase_patient("P-001", made["sam"].id)
    assert [r[0] for r in s.conn.execute("SELECT who FROM future_notes")] == ["P-002"]
    assert [r[0] for r in s.conn.execute("SELECT patient_id FROM future_tags")] == ["P-002"]


# ---- through the clinic app (FR-010 to FR-013) ------------------------------------------------------------------

def test_delete_in_the_app_is_now_archive_and_an_admin_restores(tmp_db, fake_clock):
    made = seed(tmp_db, fake_clock)
    with SessionStore(tmp_db, clock=fake_clock).open() as s:
        _fill(s)
    with client(tmp_db, fake_clock) as c:
        sign_in(c)
        page = c.get("/therapist/patients/P-001/details").text
        assert "Archive P-001" in page and "Nothing is removed" in page and "Delete P-001" not in page
        assert c.post("/therapist/api/patients/P-001/archive", json={"confirm": "p-001"}, headers=H).status_code == 400
        r = c.post("/therapist/api/patients/P-001/archive", json={"confirm": "P-001"}, headers=H)
        assert r.status_code == 200 and r.json()["redirect"] == "/therapist/patients"
        assert c.get("/therapist/patients/P-001").status_code == 404
        assert "P-001" not in c.get("/therapist/patients").text and "P-001" not in c.get("/therapist/dashboard").text
        people = c.get("/therapist/people").text
        assert "Archived patients" in people and "P-001" in people and "Restore" in people and "Erase" in people
        assert c.post("/therapist/api/people/patients/P-001/restore", json={}, headers=H).status_code == 200
        assert c.get("/therapist/patients/P-001").status_code == 200
        assert "Archived patients" not in c.get("/therapist/people").text
        history = c.get("/therapist/people/history").text
        assert "Patient archived" in history and "Patient restored" in history
    with SessionStore(tmp_db, clock=fake_clock).open() as s:
        areas = [(r["patient_id"], r["area"], r["how"]) for r in s.record_views(patient_id="P-001")]
        assert ("P-001", "Archive", "change") in areas and ("P-001", "Restore", "change") in areas


def test_only_an_admin_erases_and_only_with_the_code_typed(tmp_db, fake_clock):
    made = seed(tmp_db, fake_clock)
    with SessionStore(tmp_db, clock=fake_clock).open() as s:
        _fill(s, "P-002")
    with client(tmp_db, fake_clock) as c:
        sign_in(c, "rivera")                                            # a therapist who is not an admin
        assert c.post("/therapist/api/patients/P-002/archive", json={"confirm": "P-002"}, headers=H).status_code == 200
        assert c.post("/therapist/api/people/patients/P-002/erase", json={"confirm": "P-002"}, headers=H).status_code == 403
        assert c.post("/therapist/api/people/patients/P-002/restore", json={}, headers=H).status_code == 403
        c.post("/therapist/api/logout", json={}, headers=H)
        sign_in(c, "sam")                                               # an admin who is not a therapist
        assert c.post("/therapist/api/people/patients/P-002/erase", json={"confirm": "P-2"}, headers=H).status_code == 400
        live = c.post("/therapist/api/people/patients/P-001/erase", json={"confirm": "P-001"}, headers=H)
        assert live.status_code == 400 and "Archive P-001 first" in live.json()["error"]      # never straight to erase
        assert c.post("/therapist/api/people/patients/P-404/erase", json={"confirm": "P-404"}, headers=H).status_code == 404
        assert c.post("/therapist/api/people/patients/P-001/restore", json={}, headers=H).status_code == 404
        r = c.post("/therapist/api/people/patients/P-002/erase", json={"confirm": "P-002"}, headers=H)
        assert r.status_code == 200 and "erased" in r.json()["notice"]
        assert "Archived patients" not in c.get("/therapist/people").text
        history = c.get("/therapist/people/history").text
        assert "Patient erased" in history and "P-002" in history
    with SessionStore(tmp_db, clock=fake_clock).open() as s:
        assert s.conn.execute("SELECT COUNT(*) FROM sessions WHERE patient_id = 'P-002'").fetchone()[0] == 0
        assert [r["area"] for r in s.record_views(patient_id="P-002")][0] == "Erase"


def test_the_route_table_names_the_three_actions():
    assert access_log.ROUTES["POST /api/patients/{patient_id}/archive"].area == "Archive"
    assert access_log.ROUTES["POST /api/people/patients/{patient_id}/restore"].area == "Restore"
    assert access_log.ROUTES["POST /api/people/patients/{patient_id}/erase"].area == "Erase"
    assert "POST /api/patients/{patient_id}/delete" not in access_log.ROUTES


def test_the_access_record_says_these_actions_in_plain_words():
    said = lambda how, area: access_log.what({"how": how, "area": area})          # noqa: E731
    assert said("change", "Archive") == "Archived the patient"
    assert said("change", "Restore") == "Restored the patient"
    assert said("change", "Erase") == "Erased the patient's records"
    assert said("live", "Live session") == "Ran a live session"
    assert said("view", "Overview") == "Opened Overview" and said("export", "Session log") == "Exported Session log"
