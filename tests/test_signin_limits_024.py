"""Spec 024 Story 1 (FR-001 to FR-004, issue #139): sign-in limits that cannot pause or lock out anyone else.

Run against both limiters: the in-memory one and the one kept in the record (the hosted demo's)."""

from datetime import datetime, timedelta

import pytest

from src.portal import access, accounts, admin, devices
from src.ptlog.store import SessionStore
from tests.fixtures.golden.sequence import FixedClock

KEY = b"k" * 32
PASSWORD = "correct horse battery"
WRONG = "not the password at all"
T0 = datetime(2026, 12, 31, 9, 0, 0)


@pytest.fixture(params=["memory", "record"])
def world(request, tmp_db):
    clock = FixedClock(T0)
    with SessionStore(tmp_db, clock=clock).open() as store:
        boss = accounts.create_account(store, username="boss", display_name="Boss", password=PASSWORD, role="admin")
        accounts.create_account(store, username="theo", display_name="Theo", password=PASSWORD, role="therapist")
        store.add_patient("P-021")
        limiter = (access.LoginLimiter if request.param == "memory" else access.RecordLoginLimiter)(clock=clock)
        yield store, limiter, clock, boss


def fail(store, limiter, username, address, times=1):
    """Failed password sign-ins; returns how many were refused as a wrong password (not as a wait)."""
    counted = 0
    for _ in range(times):
        try:
            accounts.authenticate(store, username, WRONG, address, limiter)
        except access.AccessDenied:
            counted += 1
        except access.LockedOut:
            pass
    return counted


def test_100_failures_from_one_address_hold_back_nobody_else(world):
    """SC-001. The address is held for that username after five; the other 95 are not even counted."""
    store, limiter, clock, _ = world
    assert fail(store, limiter, "boss", "attacker", times=100) == 5
    with pytest.raises(access.LockedOut):
        accounts.authenticate(store, "boss", PASSWORD, "attacker", limiter)
    assert accounts.authenticate(store, "boss", PASSWORD, "clinic-laptop", limiter).username == "boss"
    assert accounts.authenticate(store, "theo", PASSWORD, "attacker", limiter).username == "theo"   # a colleague there


def test_an_attacker_who_keeps_going_for_fifteen_minutes_still_locks_nobody_out(world):
    store, limiter, clock, _ = world
    for _ in range(15):                                   # one burst a minute
        fail(store, limiter, "boss", "attacker", times=20)
        clock.set(clock() + timedelta(seconds=60))
    assert accounts.authenticate(store, "boss", PASSWORD, "a-new-device", limiter).username == "boss"


def test_the_wait_for_one_address_and_username_grows_as_before(world):
    store, limiter, clock, _ = world
    assert fail(store, limiter, "boss", "c1", times=5) == 5
    with pytest.raises(access.LockedOut) as first:
        accounts.authenticate(store, "boss", PASSWORD, "c1", limiter)
    assert 0 < first.value.retry_after <= 60
    clock.set(clock() + timedelta(seconds=61))
    assert fail(store, limiter, "boss", "c1") == 1        # a sixth wrong password: held again, for longer
    with pytest.raises(access.LockedOut) as second:
        accounts.authenticate(store, "boss", PASSWORD, "c1", limiter)
    assert 60 < second.value.retry_after <= 120
    clock.set(clock() + timedelta(minutes=16))
    assert accounts.authenticate(store, "boss", PASSWORD, "c1", limiter).username == "boss"


def test_one_address_trying_many_usernames_is_held_at_thirty(world):
    store, limiter, clock, _ = world
    counted = sum(fail(store, limiter, f"user{n}", "sprayer") for n in range(40))
    assert counted == accounts.PER_ADDRESS == 30
    with pytest.raises(access.LockedOut):
        accounts.authenticate(store, "theo", PASSWORD, "sprayer", limiter)
    assert accounts.authenticate(store, "theo", PASSWORD, "somewhere-else", limiter).username == "theo"


def test_many_addresses_on_one_username_hold_back_only_unknown_devices(world):
    """FR-002: twenty failures from five addresses. A device the account has signed in from is not held."""
    store, limiter, clock, boss = world
    for n in range(3):
        assert fail(store, limiter, "boss", f"bot-{n}", times=5) == 5
    assert accounts.authenticate(store, "boss", PASSWORD, "new-phone", limiter).username == "boss"   # 15: not yet
    assert fail(store, limiter, "boss", "bot-3", times=5) == 5                      # twenty, from four addresses
    with pytest.raises(access.LockedOut):
        accounts.authenticate(store, "boss", PASSWORD, "another-new-device", limiter)
    known = accounts.authenticate(store, "boss", PASSWORD, "clinic-laptop", limiter, known={boss.id})
    assert known.username == "boss"
    with pytest.raises(access.LockedOut):                                           # known for someone else: no help
        accounts.authenticate(store, "boss", PASSWORD, "clinic-laptop-2", limiter, known={boss.id + 50})


def test_a_known_device_still_has_its_own_limit(world):
    store, limiter, clock, boss = world
    for _ in range(5):
        with pytest.raises(access.AccessDenied):
            accounts.authenticate(store, "boss", WRONG, "clinic-laptop", limiter, known={boss.id})
    with pytest.raises(access.LockedOut):
        accounts.authenticate(store, "boss", PASSWORD, "clinic-laptop", limiter, known={boss.id})


def test_no_password_failure_pauses_anyone(world):
    """FR-003: today 15 failed passwords pause every sign-in. Sixty, spread out, now pause nobody."""
    store, limiter, clock, _ = world
    for n in range(12):
        assert fail(store, limiter, f"user{n}", f"bot-{n}", times=5) == 5
    code, _ = access.issue_code(store, KEY, "P-021")
    assert access.sign_in(store, KEY, code, "a-patient", limiter, clock=clock)
    assert accounts.authenticate(store, "theo", PASSWORD, "the-clinic", limiter).username == "theo"
    assert admin.check_password(store, PASSWORD, "front-desk", limiter, username="boss").username == "boss"


def test_the_pause_for_everyone_is_for_access_codes_only(world):
    store, limiter, clock, _ = world
    code, _ = access.issue_code(store, KEY, "P-021")
    for n in range(30):
        with pytest.raises(access.AccessDenied):
            access.sign_in(store, KEY, "AAAA-BBBB-CCCC", f"guesser-{n}", limiter, clock=clock)
    with pytest.raises(access.LockedOut):                                           # access codes: everyone waits
        access.sign_in(store, KEY, code, "a-patient", limiter, clock=clock)
    assert accounts.authenticate(store, "theo", PASSWORD, "the-clinic", limiter).username == "theo"   # passwords: no
    clock.set(clock() + timedelta(seconds=61))
    assert access.sign_in(store, KEY, code, "a-patient", limiter, clock=clock)


def test_wrong_password_and_unknown_username_still_read_the_same(world):
    store, limiter, clock, _ = world
    with pytest.raises(access.AccessDenied) as wrong:
        accounts.authenticate(store, "boss", WRONG, "c1", limiter)
    with pytest.raises(access.AccessDenied) as unknown:
        accounts.authenticate(store, "nobody", PASSWORD, "c2", limiter)
    assert str(wrong.value) == str(unknown.value)


# ---- the known-device cookie (FR-002) -----------------------------------------------------------------------

def test_the_cookie_names_accounts_and_nothing_else():
    value = devices.remember(KEY, None, 7, T0)
    assert devices.known(KEY, value, T0) == {7}
    both = devices.remember(KEY, value, 9, T0 + timedelta(days=1))
    assert devices.known(KEY, both, T0 + timedelta(days=2)) == {7, 9}
    assert "boss" not in both and len(both) < 400


def test_a_forged_changed_or_expired_cookie_counts_as_none():
    value = devices.remember(KEY, None, 7, T0)
    payload, signature = value.rsplit(".", 1)
    assert devices.known(KEY, payload + "." + "0" * len(signature), T0) == set()
    assert devices.known(b"x" * 32, value, T0) == set()                         # another installation's key
    assert devices.known(KEY, value, T0 + devices.LIFETIME + timedelta(seconds=1)) == set()
    assert devices.known(KEY, value, T0 + devices.LIFETIME - timedelta(seconds=1)) == {7}
    for junk in (None, "", "abc", "a.b.c", "!!!.???", 5, value[:-3]):
        assert devices.known(KEY, junk, T0) == set()


def test_the_cookie_keeps_the_eight_newest_accounts_and_drops_expired_ones():
    value = None
    for n in range(12):
        value = devices.remember(KEY, value, n, T0 + timedelta(days=n))
    assert devices.known(KEY, value, T0 + timedelta(days=12)) == set(range(4, 12))
    late = devices.remember(KEY, value, 99, T0 + timedelta(days=95))            # the ones from days 4 and 5 are over
    assert devices.known(KEY, late, T0 + timedelta(days=95)) == {6, 7, 8, 9, 10, 11, 99}


# ---- through the apps: the cookie is set at each password door, and it is what keeps a usual device working ----

def _attack(store_path, clock, username, addresses):
    """Twenty failures for one username from many addresses, straight into the record's counts."""
    limiter = access.RecordLoginLimiter(clock=clock)
    with SessionStore(store_path, clock=clock).open() as s:
        for address in addresses:
            for _ in range(5):
                with pytest.raises(access.AccessDenied):
                    accounts.authenticate(s, username, WRONG, address, limiter)
    return limiter


def test_the_clinic_sign_in_remembers_the_device_and_reads_it_back(tmp_db, fake_clock, monkeypatch):
    from interfaces import clinic as clinic_app
    from tests.clinic_helpers import H, client, seed
    seed(tmp_db, fake_clock)
    shared = access.RecordLoginLimiter(clock=fake_clock)                # one set of counts, as on the hosted demo
    monkeypatch.setattr(clinic_app.access, "LoginLimiter", lambda clock=None: shared)
    with client(tmp_db, fake_clock) as c:
        r = c.post("/therapist/api/login", json={"username": "therapist", "password": PASSWORD}, headers=H)
        assert r.status_code == 200
        cookie = next(h for h in r.headers.get_list("set-cookie") if h.startswith("limber_known="))
        assert "HttpOnly" in cookie and "Path=/;" in cookie + ";" and "SameSite=strict" in cookie
        assert f"Max-Age={90 * 24 * 3600}" in cookie
        c.post("/therapist/api/logout", json={}, headers=H)
        _attack(tmp_db, fake_clock, "therapist", [f"bot-{n}" for n in range(4)])         # twenty, from four addresses
        known = c.post("/therapist/api/login", json={"username": "therapist", "password": PASSWORD}, headers=H)
        assert known.status_code == 200                                     # this browser has signed in before
        c.cookies.delete("limber_known")
        c.post("/therapist/api/logout", json={}, headers=H)
        fresh = c.post("/therapist/api/login", json={"username": "therapist", "password": PASSWORD}, headers=H)
        assert fresh.status_code == 429 and fresh.json()["retry_after_seconds"] > 0      # a device it has never used


def test_the_front_page_doors_remember_the_device_too(tmp_db):
    from starlette.testclient import TestClient
    from interfaces.patient_portal import create_app
    origin = "http://testserver"
    with SessionStore(tmp_db).open() as s:
        admin.set_password(s, PASSWORD)
        s.add_patient("P-021")
        accounts.create_account(s, username="kim21", display_name="Kim", password=PASSWORD, role="patient",
                                patient_id="P-021")
    app = create_app(db_path=tmp_db, key=KEY, allowed_origins=[origin], therapist_url="http://therapist.test:8501")
    with TestClient(app, base_url=origin) as c:
        door = c.post("/api/admin/login", json={"password": PASSWORD}, headers={"Origin": origin})
        assert door.status_code == 200 and any(h.startswith("limber_known=") for h in door.headers.get_list("set-cookie"))
        patient = c.post("/api/login", json={"username": "kim21", "password": PASSWORD}, headers={"Origin": origin})
        assert patient.status_code == 200
        value = c.cookies.get("limber_known")
        with SessionStore(tmp_db).open() as s:
            staff, kim = s.account_by_username("therapist"), s.account_by_username("kim21")
        assert devices.known(KEY, value, datetime.now()) == {staff.id, kim.id}
        code_only = c.post("/api/login", json={"code": "AAAA-BBBB-CCCC"}, headers={"Origin": origin})
        assert code_only.status_code == 401 and "limber_known" not in code_only.headers.get("set-cookie", "")
