"""Spec 024 Story 2 (FR-005, FR-006) and the v20 upgrade (FR-020): a staff sign-in ends after 30 minutes without
activity; the page's own background check is not activity; and one upgrade carries the whole feature's schema."""

import sqlite3
from datetime import datetime, timedelta

import pytest

from src.clinic import signin
from src.portal import access, admin
from src.ptlog.store import MIGRATIONS, SCHEMA_VERSION, SessionStore
from tests.clinic_helpers import H, PASSWORD, client, seed
from tests.fixtures.golden.sequence import FixedClock

T0 = datetime(2026, 12, 31, 9, 0, 0)


# ---- v20 --------------------------------------------------------------------------------------------------------

def _v19(path):
    conn = sqlite3.connect(str(path))
    conn.execute("CREATE TABLE schema_version (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
    for version, sql in MIGRATIONS:
        if version > 19:
            break
        conn.executescript(sql)
        conn.execute("INSERT INTO schema_version VALUES (?, '2026-12-01T00:00:00')", (version,))
    conn.execute("INSERT INTO patients (id, label, notes, created_at, is_builtin) VALUES ('unassigned', NULL, NULL, '2026-12-01', 1)")
    conn.execute("INSERT INTO patients (id, label, notes, created_at, is_builtin) VALUES ('P-017', 'Knee', 'n', '2026-12-01', 0)")
    conn.execute("INSERT INTO plans_of_care (patient_id, title, start_date, created_at) VALUES ('P-017', 'Plan of care', '2026-12-01', '2026-12-01')")
    conn.execute("INSERT INTO accounts (username, display_name, role, is_admin, salt, password_hash, created_at) "
                 "VALUES ('boss', 'Boss', 'therapist', 1, 's', 'h', '2026-12-01')")
    conn.execute("INSERT INTO admin_signins (token_hash, kind, account_id, created_at, expires_at) "
                 "VALUES ('t', 'signin', 1, '2026-12-01T09:00:00', '2026-12-01T17:00:00')")
    for n, event in enumerate(("account_created", "invite_created", "patient_reassigned"), 1):
        conn.execute("INSERT INTO account_audit (at, event, actor, subject) VALUES (?, ?, 1, ?)",
                     (f"2026-12-0{n}T10:00:00", event, f"subject-{n}"))
    for n, event in enumerate(("login_ok", "login_failed", "logout", "locked_out"), 1):
        conn.execute("INSERT INTO admin_audit (at, event, client, account_id) VALUES (?, ?, 'c', 1)",
                     (f"2026-12-0{n}T11:00:00", event))
    conn.commit()
    tables = [t for (t,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
    counts = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in tables}
    conn.close()
    return counts


def test_the_v20_upgrade_keeps_every_row_and_ends_the_staff_sign_ins(tmp_db):
    before = _v19(tmp_db)
    with SessionStore(tmp_db).open() as s:
        after = {t: s.conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                 for (t,) in s.conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
        assert SCHEMA_VERSION >= 20 and [v for v, _ in MIGRATIONS][-1] == SCHEMA_VERSION
        for table, n in before.items():
            expected = {"schema_version": n + SCHEMA_VERSION - 19, "admin_signins": 0}.get(table, n)
            assert after[table] == expected, table
        assert {"record_views", "recovery_codes"} <= set(after)
        columns = lambda t: {r[1] for r in s.conn.execute(f"PRAGMA table_info({t})")}        # noqa: E731
        assert {"archived_at", "archived_by", "erased_at", "erased_by"} <= columns("patients")
        assert {"totp_secret", "totp_confirmed_at", "totp_last_step"} <= columns("accounts")
        assert {"last_seen_at", "kind"} <= columns("admin_signins")
        # the history rows are the same rows, in the same order, with the same numbers
        assert [tuple(r) for r in s.conn.execute("SELECT id, at, event, actor, subject FROM account_audit ORDER BY id")] == [
            (1, "2026-12-01T10:00:00", "account_created", 1, "subject-1"),
            (2, "2026-12-02T10:00:00", "invite_created", 1, "subject-2"),
            (3, "2026-12-03T10:00:00", "patient_reassigned", 1, "subject-3")]
        assert [r[0] for r in s.conn.execute("SELECT event FROM admin_audit ORDER BY id")] == [
            "login_ok", "login_failed", "logout", "locked_out"]
        s.account_audit_add("patient_archived", 1, "P-017")                # a v20 event; the old list refused it
        s.admin_audit_add("idle_signout", None, 1)
        assert s.conn.execute("SELECT MAX(id) FROM account_audit").fetchone()[0] == 4      # numbering carries on
        assert s.get_patient("P-017").label == "Knee"


def test_event_names_are_checked_in_the_code_now(tmp_db):
    with SessionStore(tmp_db).open() as s:
        with pytest.raises(ValueError, match="Unknown account event"):
            s.account_audit_add("made_up", None, None)
        with pytest.raises(ValueError, match="Unknown sign-in event"):
            s.admin_audit_add("made_up")
        assert s.conn.execute("SELECT COUNT(*) FROM account_audit").fetchone()[0] == 0


def test_a_fresh_record_and_an_upgraded_one_have_the_same_schema(tmp_path):
    def shape(path):
        with SessionStore(path).open() as s:
            return {t: [tuple(r)[1:] for r in s.conn.execute(f"PRAGMA table_info({t})")]
                    for (t,) in s.conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
    _v19(tmp_path / "old.db")
    assert shape(tmp_path / "old.db") == shape(tmp_path / "new.db")


# ---- the rule (FR-005) ------------------------------------------------------------------------------------------

@pytest.fixture
def signed(tmp_db):
    clock = FixedClock(T0)
    with SessionStore(tmp_db, clock=clock).open() as s:
        account = admin.set_password(s, PASSWORD)
        token = admin.sign_in(s, PASSWORD, "c", access.LoginLimiter(clock=clock), clock=clock, username="therapist")
        yield s, token, clock, account


def test_valid_at_29_minutes_and_ended_at_31(signed):
    """SC-002."""
    s, token, clock, account = signed
    clock.set(T0 + timedelta(minutes=29))
    assert admin.sign_in_state(s, token, clock) == (account, None)               # this check is itself activity
    clock.set(T0 + timedelta(minutes=29 + 31))
    assert admin.sign_in_state(s, token, clock) == (None, "idle")
    assert admin.sign_in_state(s, token, clock) == (None, None)                  # gone: said once, not again
    assert admin.signed_in(s, token, clock) is None
    events = [(e["event"], e["account_id"]) for e in s.admin_audit_list()]
    assert events.count(("idle_signout", account.id)) == 1


def test_exactly_thirty_minutes_is_still_in(signed):
    s, token, clock, account = signed
    clock.set(T0 + timedelta(minutes=30))
    assert admin.signed_in(s, token, clock) == account
    clock.set(T0 + timedelta(minutes=60, seconds=1))
    assert admin.signed_in(s, token, clock) is None


def test_the_background_check_is_not_activity(signed):
    s, token, clock, account = signed
    for minute in range(1, 31):                                   # the page asks every minute; nobody is there
        clock.set(T0 + timedelta(minutes=minute))
        assert admin.sign_in_state(s, token, clock, active=False) == (account, None)
    clock.set(T0 + timedelta(minutes=31))
    assert admin.sign_in_state(s, token, clock, active=False) == (None, "idle")


def test_activity_keeps_it_open_until_eight_hours(signed):
    s, token, clock, account = signed
    for step in range(1, 24):                                     # a click every 20 minutes
        clock.set(T0 + timedelta(minutes=20 * step))
        assert admin.signed_in(s, token, clock) == account, step
    clock.set(T0 + timedelta(hours=8, seconds=1))
    assert admin.sign_in_state(s, token, clock) == (None, None)   # the 8 hours, not idleness: no idle note


def test_the_time_of_last_activity_is_saved_at_most_once_a_minute(signed):
    s, token, clock, _ = signed
    seen = lambda: s.conn.execute("SELECT last_seen_at FROM admin_signins").fetchone()[0]      # noqa: E731
    first = seen()
    for seconds in (5, 20, 59):
        clock.set(T0 + timedelta(seconds=seconds))
        admin.signed_in(s, token, clock)
        assert seen() == first
    clock.set(T0 + timedelta(seconds=61))
    admin.signed_in(s, token, clock)
    assert seen() == (T0 + timedelta(seconds=61)).isoformat()


def test_a_pass_from_the_front_door_starts_the_clock_too(signed):
    s, _, clock, account = signed
    token = admin.redeem_pass(s, admin.issue_pass(s, account.id, clock=clock), clock=clock)
    clock.set(T0 + timedelta(minutes=31))
    assert admin.sign_in_state(s, token, clock) == (None, "idle")


# ---- through the clinic app (FR-006) ----------------------------------------------------------------------------

def test_the_next_click_goes_to_sign_in_and_says_why(tmp_db, fake_clock):
    seed(tmp_db, fake_clock)
    with client(tmp_db, fake_clock) as c:
        assert c.post("/therapist/api/login", json={"username": "therapist", "password": PASSWORD}, headers=H).status_code == 200
        fake_clock.advance(29 * 60)
        assert c.get("/therapist/patients/P-001", follow_redirects=False).status_code == 200
        fake_clock.advance(31 * 60)
        r = c.get("/therapist/patients/P-001", follow_redirects=False)
        assert r.status_code == 303
        assert r.headers["location"] == "/therapist/signin?next=/therapist/patients/P-001&idle=1"
        page = c.get(r.headers["location"]).text
        assert "You were signed out after 30 minutes without activity" in page
        assert "You were signed out" not in c.get("/therapist/signin").text
        again = c.post("/therapist/api/login", json={"username": "therapist", "password": PASSWORD,
                                                     "next": "/therapist/patients/P-001"}, headers=H)
        assert again.json()["redirect"] == "/therapist/patients/P-001"              # back where they were
        history = c.get("/therapist/people/history").text
        assert "Signed out after 30 minutes without activity" in history


def test_an_action_after_the_limit_is_refused_with_the_reason(tmp_db, fake_clock):
    seed(tmp_db, fake_clock)
    with client(tmp_db, fake_clock) as c:
        c.post("/therapist/api/login", json={"username": "therapist", "password": PASSWORD}, headers=H)
        fake_clock.advance(31 * 60)
        r = c.post("/therapist/api/patients/P-001/details", json={"label": "Changed", "notes": ""}, headers=H)
        assert r.status_code == 401
        assert r.json() == {"error": "You were signed out after 30 minutes without activity. Sign in again to carry on.",
                            "signed_out": True, "idle": True}
        js = c.get("/therapist/static/clinic.js").text
        assert 'data.idle ? "&idle=1" : ""' in js                                   # the page passes the reason on


def test_the_needs_you_check_does_not_keep_an_empty_chair_signed_in(tmp_db, fake_clock):
    seed(tmp_db, fake_clock)
    with client(tmp_db, fake_clock) as c:
        c.post("/therapist/api/login", json={"username": "therapist", "password": PASSWORD}, headers=H)
        for _ in range(30):
            fake_clock.advance(60)
            assert c.get("/therapist/api/needs").status_code == 200
        fake_clock.advance(60)
        r = c.get("/therapist/api/needs")
        assert r.status_code == 401 and r.json()["idle"] is True
        assert c.get("/therapist/dashboard", follow_redirects=False).status_code == 303


def test_a_live_sessions_own_check_counts_as_activity(tmp_db, fake_clock):
    """The live-session socket asks who is signed in every 15 frames (019); that asking is activity."""
    seed(tmp_db, fake_clock)
    with client(tmp_db, fake_clock) as c:
        c.post("/therapist/api/login", json={"username": "therapist", "password": PASSWORD}, headers=H)
        token = c.cookies.get(signin.COOKIE)
        for _ in range(45):                                       # a 45-minute session, no page opened
            fake_clock.advance(60)
            with SessionStore(tmp_db, clock=fake_clock).open() as s:
                assert signin.account_for(s, token, fake_clock) is not None
        assert c.get("/therapist/dashboard", follow_redirects=False).status_code == 200
