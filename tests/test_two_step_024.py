"""Spec 024 Story 5 (FR-015 to FR-019, issue #146): two-step sign-in for staff."""

import base64
import re
from datetime import datetime, timedelta, timezone

import pytest

from src.portal import twostep

KEY = b"k" * 32
# RFC 6238, Appendix B: the SHA-1 test key is the ASCII text "12345678901234567890".
RFC_SECRET = base64.b32encode(b"12345678901234567890").decode()
RFC_VECTORS = [(59, "94287082"), (1111111109, "07081804"), (1111111111, "14050471"), (1234567890, "89005924"),
               (2000000000, "69279037"), (20000000000, "65353130")]


def at(seconds: int) -> datetime:
    return datetime.fromtimestamp(seconds, tz=timezone.utc)


# ---- the codes (FR-015) -----------------------------------------------------------------------------------------

@pytest.mark.parametrize("seconds,eight_digits", RFC_VECTORS)
def test_codes_match_the_rfc_6238_test_values(seconds, eight_digits):
    """The RFC prints eight digits; six digits are the last six of the same number."""
    assert twostep.code_at(RFC_SECRET, seconds // 30) == eight_digits[-6:]
    assert twostep.matching_step(RFC_SECRET, eight_digits[-6:], at(seconds)) == seconds // 30


def test_the_step_before_and_after_are_accepted_and_no_further():
    now = at(1_800_000_000)
    step = twostep.step_of(now)
    for offset in (-1, 0, 1):
        assert twostep.matching_step(RFC_SECRET, twostep.code_at(RFC_SECRET, step + offset), now) == step + offset
    for offset in (-3, -2, 2, 3):
        assert twostep.matching_step(RFC_SECRET, twostep.code_at(RFC_SECRET, step + offset), now) is None


def test_a_step_is_never_accepted_twice():
    now = at(1_800_000_000)
    step = twostep.step_of(now)
    code = twostep.code_at(RFC_SECRET, step)
    assert twostep.matching_step(RFC_SECRET, code, now, last_step=step - 1) == step
    assert twostep.matching_step(RFC_SECRET, code, now, last_step=step) is None              # used already
    earlier = twostep.code_at(RFC_SECRET, step - 1)
    assert twostep.matching_step(RFC_SECRET, earlier, now, last_step=step) is None           # nor one before it


@pytest.mark.parametrize("typed", ["", "12345", "1234567", "abcdef", None, 123456, "12 34 5"])
def test_what_is_not_six_digits_is_not_a_code(typed):
    assert twostep.matching_step(RFC_SECRET, typed, at(59)) is None


def test_spaces_in_a_typed_code_are_forgiven():
    assert twostep.matching_step(RFC_SECRET, "287 082", at(59)) == 1


def test_a_new_key_is_160_bits_and_different_each_time():
    a, b = twostep.new_secret(), twostep.new_secret()
    assert a != b and re.fullmatch(r"[A-Z2-7]{32}", a) and len(base64.b32decode(a)) == 20
    assert twostep.spaced(a).replace(" ", "") == a and twostep.spaced(a).count(" ") == 7


# ---- the key at rest (FR-016) -----------------------------------------------------------------------------------

def test_the_key_is_stored_encrypted_and_only_this_installation_reads_it():
    secret = twostep.new_secret()
    sealed = twostep.seal(KEY, secret)
    assert secret not in sealed and twostep.unseal(KEY, sealed) == secret
    assert twostep.seal(KEY, secret) != sealed                               # never the same text twice
    with pytest.raises(twostep.TwoStepError):
        twostep.unseal(b"x" * 32, sealed)                                    # another installation's key
    with pytest.raises(twostep.TwoStepError):
        twostep.unseal(KEY, sealed[:-4] + "AAAA")                            # altered
    with pytest.raises(twostep.TwoStepError):
        twostep.unseal(KEY, None)


def test_recovery_codes_are_kept_as_keyed_hashes():
    codes = twostep.new_recovery_codes()
    assert len(codes) == len(set(codes)) == 10 and all(re.fullmatch(r"[0-9A-HJKMNP-TV-Z]{5}-[0-9A-HJKMNP-TV-Z]{5}", c) for c in codes)
    h = twostep.recovery_hash(KEY, codes[0])
    assert codes[0] not in h and len(h) == 64
    assert twostep.recovery_hash(KEY, codes[0].lower().replace("-", " ")) == h           # typed loosely
    assert twostep.recovery_hash(b"x" * 32, codes[0]) != h
    assert twostep.looks_like_recovery(codes[0]) and not twostep.looks_like_recovery("123456")


# ---- setting up -------------------------------------------------------------------------------------------------

def test_the_qr_code_holds_the_standard_address():
    uri = twostep.setup_uri(RFC_SECRET, "dr rivera")
    assert uri == (f"otpauth://totp/Limber%3Adr%20rivera?secret={RFC_SECRET}&issuer=Limber"
                   "&algorithm=SHA1&digits=6&period=30")
    image = twostep.qr_data_url(uri)
    assert image.startswith("data:image/svg+xml;base64,")
    svg = base64.b64decode(image.split(",", 1)[1]).decode()
    assert svg.startswith("<svg") and "script" not in svg.lower() and RFC_SECRET not in svg


def test_a_camera_reads_the_set_up_code_back_as_the_same_address(tmp_path):
    """Read back with both of OpenCV's QR readers at three sizes. A reader that sees nothing has missed (the older
    one misses about one valid code in 300, this one among them at two sizes). A reader that sees anything other
    than the address would be our fault."""
    cv2 = pytest.importorskip("cv2")
    uri = twostep.setup_uri("IGBDACDP5B5FNLK2NTG7SHC7PGKPRETD", "therapist")
    readers = [cv2.QRCodeDetector()] + ([cv2.QRCodeDetectorAruco()] if hasattr(cv2, "QRCodeDetectorAruco") else [])
    seen = []
    for scale in (3, 5, 8):
        picture = tmp_path / f"qr{scale}.png"
        twostep.qr(uri).save(str(picture), kind="png", scale=scale, border=4, dark="#000000", light="#ffffff")
        image = cv2.imread(str(picture))
        seen += [reader.detectAndDecode(image)[0] for reader in readers]
    assert uri in seen and set(seen) <= {uri, ""}


# ---- the flows, on the record (FR-015 to FR-019) ----------------------------------------------------------------

from src.portal import access, accounts, admin  # noqa: E402
from src.ptlog.store import SessionStore  # noqa: E402
from tests.fixtures.golden.sequence import FixedClock  # noqa: E402

PASSWORD = "correct horse battery"
T0 = datetime(2026, 12, 31, 9, 0, 0)


@pytest.fixture
def world(tmp_db):
    clock = FixedClock(T0)
    with SessionStore(tmp_db, clock=clock).open() as s:
        boss = admin.set_password(s, PASSWORD)                                   # "therapist": admin and therapist
        theo = accounts.create_account(s, username="theo", display_name="Theo", password=PASSWORD, role="therapist")
        s.add_patient("P-021")
        kim = accounts.create_account(s, username="kim", display_name="Kim", password=PASSWORD, role="patient",
                                      patient_id="P-021")
        yield s, clock, access.LoginLimiter(clock=clock), boss, theo, kim


SESSION = "sign-in-1"                         # stands for the sign-in a set-up is begun and confirmed in


def _now_code(s, account_id, clock, offset=0):
    secret = twostep.unseal(KEY, s.two_step_get(account_id)["secret"]).partition("\n")[0]
    return twostep.code_at(secret, twostep.step_of(clock()) + offset)


def _turn_on(s, clock, account):
    admin.two_step_begin(s, KEY, account, SESSION, clock)
    codes = admin.two_step_confirm(s, KEY, account, _now_code(s, account.id, clock), SESSION, clock)
    clock.set(clock() + timedelta(seconds=31))                                   # the confirming code is spent
    return s.account_get(account.id), codes


def test_setting_up_shows_one_key_until_it_is_confirmed(world):
    s, clock, limiter, boss, theo, kim = world
    first = admin.two_step_begin(s, KEY, theo, SESSION, clock)
    assert admin.two_step_begin(s, KEY, theo, SESSION, clock) == first                           # a reload shows the same QR code
    assert first["uri"].startswith("otpauth://totp/Limber%3Atheo?secret=" + first["secret"])
    assert s.account_get(theo.id).two_step is False                              # nothing is on yet
    stored = s.two_step_get(theo.id)["secret"]
    assert first["secret"] not in stored                                         # encrypted in the record
    with pytest.raises(twostep.TwoStepError, match="did not match"):
        admin.two_step_confirm(s, KEY, theo, "000000", SESSION, clock)
    assert s.account_get(theo.id).two_step is False


def test_a_first_code_turns_it_on_and_gives_ten_recovery_codes_once(world):
    s, clock, limiter, boss, theo, kim = world
    admin.two_step_begin(s, KEY, theo, SESSION, clock)
    codes = admin.two_step_confirm(s, KEY, theo, _now_code(s, theo.id, clock), SESSION, clock)
    assert s.account_get(theo.id).two_step is True and len(codes) == 10 and s.recovery_codes_left(theo.id) == 10
    stored = [r[0] for r in s.conn.execute("SELECT code_hash FROM recovery_codes")]
    assert not set(codes) & set(stored)
    assert s.account_audit_list(1)[0]["event"] == "two_step_on"
    with pytest.raises(twostep.TwoStepError, match="already on"):
        admin.two_step_begin(s, KEY, s.account_get(theo.id), SESSION, clock)
    with pytest.raises(twostep.TwoStepError):
        admin.two_step_begin(s, KEY, kim, SESSION, clock)                                        # staff only


def test_the_password_alone_opens_nothing(world):
    """SC-005."""
    s, clock, limiter, boss, theo, kim = world
    theo, _ = _turn_on(s, clock, theo)
    with pytest.raises(admin.SecondStepNeeded) as needed:
        admin.sign_in(s, PASSWORD, "c", limiter, clock=clock, username="theo")
    pending = needed.value.token
    assert admin.signed_in(s, pending, clock) is None                            # not a sign-in
    assert admin.second_step_account(s, pending, clock).id == theo.id
    events = [e["event"] for e in s.admin_audit_list()]
    assert "login_ok" not in events                                              # not signed in, so not recorded as such
    token = admin.complete_second_step(s, KEY, pending, _now_code(s, theo.id, clock), "c", limiter, clock)
    assert admin.signed_in(s, token, clock).id == theo.id
    assert admin.second_step_account(s, pending, clock) is None                  # the short sign-in is spent
    assert s.admin_audit_list(1)[0]["event"] == "second_step_ok"


def test_a_code_works_once_and_the_step_before_it_never_again(world):
    s, clock, limiter, boss, theo, kim = world
    theo, _ = _turn_on(s, clock, theo)
    code = _now_code(s, theo.id, clock)

    def pending():
        with pytest.raises(admin.SecondStepNeeded) as needed:
            admin.sign_in(s, PASSWORD, "c", limiter, clock=clock, username="theo")
        return needed.value.token
    assert admin.complete_second_step(s, KEY, pending(), code, "c", limiter, clock)
    with pytest.raises(access.AccessDenied):
        admin.complete_second_step(s, KEY, pending(), code, "c", limiter, clock)             # the same code again
    with pytest.raises(access.AccessDenied):
        admin.complete_second_step(s, KEY, pending(), _now_code(s, theo.id, clock, -1), "c", limiter, clock)
    clock.set(clock() + timedelta(seconds=30))
    assert admin.complete_second_step(s, KEY, pending(), _now_code(s, theo.id, clock), "c", limiter, clock)


def test_a_recovery_code_signs_in_once(world):
    s, clock, limiter, boss, theo, kim = world
    theo, codes = _turn_on(s, clock, theo)

    def pending():
        with pytest.raises(admin.SecondStepNeeded) as needed:
            admin.sign_in(s, PASSWORD, "c", limiter, clock=clock, username="theo")
        return needed.value.token
    assert admin.complete_second_step(s, KEY, pending(), codes[3].lower(), "c", limiter, clock)
    assert s.recovery_codes_left(theo.id) == 9
    with pytest.raises(access.AccessDenied):
        admin.complete_second_step(s, KEY, pending(), codes[3], "c", limiter, clock)
    with pytest.raises(access.AccessDenied):                                     # someone else's recovery code
        admin.complete_second_step(s, KEY, pending(), "ABCDE-FGHJK", "c", limiter, clock)


def test_five_wrong_codes_wait_like_a_wrong_password(world):
    s, clock, limiter, boss, theo, kim = world
    theo, _ = _turn_on(s, clock, theo)
    with pytest.raises(admin.SecondStepNeeded) as needed:
        admin.sign_in(s, PASSWORD, "c", limiter, clock=clock, username="theo")
    for _ in range(5):
        with pytest.raises(access.AccessDenied):
            admin.complete_second_step(s, KEY, needed.value.token, "000000", "c", limiter, clock)
    with pytest.raises(access.LockedOut):
        admin.complete_second_step(s, KEY, needed.value.token, _now_code(s, theo.id, clock), "c", limiter, clock)
    events = [e["event"] for e in s.admin_audit_list()]
    assert events.count("second_step_failed") == 5 and events[0] == "locked_out"


def test_the_short_sign_in_runs_out_after_five_minutes(world):
    s, clock, limiter, boss, theo, kim = world
    theo, _ = _turn_on(s, clock, theo)
    with pytest.raises(admin.SecondStepNeeded) as needed:
        admin.sign_in(s, PASSWORD, "c", limiter, clock=clock, username="theo")
    clock.set(clock() + timedelta(minutes=5, seconds=1))
    with pytest.raises(access.AccessDenied, match="ran out"):
        admin.complete_second_step(s, KEY, needed.value.token, _now_code(s, theo.id, clock), "c", limiter, clock)


def test_the_front_doors_pass_leads_to_the_code_step_too(world):
    """FR-017: the door checked only the password."""
    s, clock, limiter, boss, theo, kim = world
    theo, _ = _turn_on(s, clock, theo)
    who = admin.check_password(s, PASSWORD, "c", limiter, username="theo")
    a_pass = admin.issue_pass(s, who.id, clock=clock)
    with pytest.raises(admin.SecondStepNeeded) as needed:
        admin.redeem_pass(s, a_pass, clock)
    assert admin.signed_in(s, needed.value.token, clock) is None
    assert admin.redeem_pass(s, a_pass, clock) is None                           # the pass is spent either way
    plain = admin.redeem_pass(s, admin.issue_pass(s, boss.id, clock=clock), clock)           # an account without it
    assert admin.signed_in(s, plain, clock).id == boss.id


def test_turning_it_off_and_new_recovery_codes_each_need_a_code(world):
    s, clock, limiter, boss, theo, kim = world
    theo, codes = _turn_on(s, clock, theo)
    with pytest.raises(access.AccessDenied):
        admin.two_step_off(s, KEY, theo, "000000", "c", limiter, clock)
    fresh = admin.two_step_new_recovery_codes(s, KEY, theo, _now_code(s, theo.id, clock), "c", limiter, clock)
    assert len(fresh) == 10 and not set(fresh) & set(codes) and s.recovery_codes_left(theo.id) == 10
    clock.set(clock() + timedelta(seconds=31))
    admin.two_step_off(s, KEY, theo, _now_code(s, theo.id, clock), "c", limiter, clock)
    assert s.account_get(theo.id).two_step is False and s.recovery_codes_left(theo.id) == 0
    assert s.two_step_get(theo.id) == {"secret": None, "confirmed_at": None, "last_step": None}
    assert admin.sign_in(s, PASSWORD, "c", limiter, clock=clock, username="theo")            # a password is enough again


def test_the_clinic_can_require_it_and_then_it_cannot_be_turned_off(world):
    s, clock, limiter, boss, theo, kim = world
    assert admin.two_step_required(s) is False                                   # off unless an admin says so
    with pytest.raises(accounts.NotAllowed):
        admin.set_two_step_required(s, theo, True)
    admin.set_two_step_required(s, boss, True)
    admin.set_two_step_required(s, boss, True)                                   # saying it twice is recorded once
    assert admin.two_step_required(s) is True
    assert [e["event"] for e in s.account_audit_list()].count("two_step_required") == 1
    theo, _ = _turn_on(s, clock, theo)
    with pytest.raises(twostep.TwoStepError, match="requires"):
        admin.two_step_off(s, KEY, theo, _now_code(s, theo.id, clock), "c", limiter, clock)
    admin.set_two_step_required(s, boss, False)
    assert s.account_audit_list(1)[0]["event"] == "two_step_optional"


def test_an_admin_resets_a_lost_phone_and_the_person_is_signed_out(world):
    s, clock, limiter, boss, theo, kim = world
    theo, _ = _turn_on(s, clock, theo)
    with pytest.raises(admin.SecondStepNeeded) as needed:
        admin.sign_in(s, PASSWORD, "c", limiter, clock=clock, username="theo")
    token = admin.complete_second_step(s, KEY, needed.value.token, _now_code(s, theo.id, clock), "c", limiter, clock)
    with pytest.raises(accounts.NotAllowed):
        admin.two_step_reset(s, theo, theo.id)                                   # not an admin
    with pytest.raises(twostep.TwoStepError):
        admin.two_step_reset(s, boss, kim.id)                                    # a patient's account has none
    admin.two_step_reset(s, boss, theo.id)
    assert s.account_get(theo.id).two_step is False and admin.signed_in(s, token, clock) is None
    assert s.account_audit_list(1)[0] == {"at": s._now(), "event": "two_step_reset", "actor": boss.id,
                                          "subject": f"therapist:{theo.id}"}
    admin.two_step_reset(s, None, boss.id)                                       # the command line on the clinic computer
    assert s.account_audit_list(1)[0]["actor"] is None


def test_patients_sign_in_as_before(world):
    s, clock, limiter, boss, theo, kim = world
    admin.set_two_step_required(s, boss, True)
    assert accounts.patient_sign_in(s, "kim", PASSWORD, "phone", limiter, clock=clock)


def test_nothing_secret_reaches_the_history(world):
    s, clock, limiter, boss, theo, kim = world
    secret = admin.two_step_begin(s, KEY, theo, SESSION, clock)["secret"]
    codes = admin.two_step_confirm(s, KEY, theo, twostep.code_at(secret, twostep.step_of(clock())), SESSION, clock)
    dump = repr(s.account_audit_list()) + repr(s.admin_audit_list())
    assert secret not in dump and not any(c in dump for c in codes)


# ---- through the clinic app -------------------------------------------------------------------------------------

from tests.clinic_helpers import H, KEY as APP_KEY, client, seed, sign_in  # noqa: E402


def _app_code(db, clock, username, offset=0):
    with SessionStore(db, clock=clock).open() as s:
        account = s.account_by_username(username)
        secret = twostep.unseal(APP_KEY, s.two_step_get(account.id)["secret"]).partition("\n")[0]
    return twostep.code_at(secret, twostep.step_of(clock()) + offset)


def _set_up(c, db, clock, username="therapist"):
    """Set two-step up through the pages, as a person would; returns the recovery codes shown."""
    page = c.get("/therapist/settings/two-step").text
    assert 'src="data:image/svg+xml;base64,' in page and "Turn on two-step sign-in" in page
    r = c.post("/therapist/api/me/two-step/confirm", json={"code": _app_code(db, clock, username)}, headers=H)
    assert r.status_code == 200, r.text
    clock.advance(31)
    assert "show" not in r.json() and "not shown again" in r.json()["note"]
    return r.json()["list"]


def test_setting_it_up_in_my_settings(tmp_db, fake_clock):
    seed(tmp_db, fake_clock)
    with client(tmp_db, fake_clock) as c:
        sign_in(c)
        assert "Two-step sign-in</dt><dd>Off" in c.get("/therapist/settings").text
        first = c.get("/therapist/settings/two-step").text
        key_shown = re.search(r'<code class="code">([A-Z2-7 ]+)</code>', first).group(1)
        assert c.get("/therapist/settings/two-step").text.count(key_shown) == 1           # the same key on a reload
        wrong = c.post("/therapist/api/me/two-step/confirm", json={"code": "000000"}, headers=H)
        assert wrong.status_code == 400 and "did not match" in wrong.json()["error"]
        codes = _set_up(c, tmp_db, fake_clock)
        assert len(codes) == 10
        page = c.get("/therapist/settings/two-step").text
        assert "Two-step sign-in is on" in page and "10 of 10 recovery codes left" in page and key_shown not in page
        assert "Two-step sign-in</dt><dd>On" in c.get("/therapist/settings").text
        assert "Two-step sign-in turned on" in c.get("/therapist/people/history").text


def test_the_password_alone_reaches_only_the_code_page(tmp_db, fake_clock):
    """SC-005, through the real routes."""
    seed(tmp_db, fake_clock)
    with client(tmp_db, fake_clock) as c:
        sign_in(c)
        _set_up(c, tmp_db, fake_clock)
        c.post("/therapist/api/logout", json={}, headers=H)
        c.cookies.delete("limber_known")
        r = c.post("/therapist/api/login", json={"username": "therapist", "password": "correct horse battery",
                                                 "next": "/therapist/patients/P-001"}, headers=H)
        assert r.status_code == 200 and r.json() == {"redirect": "/therapist/signin/code?next=/therapist/patients/P-001",
                                                     "second_step": True}
        set_cookies = r.headers.get_list("set-cookie")
        assert [h.split("=")[0] for h in set_cookies] == ["limber_staff_step"]     # no sign-in, no known device yet
        assert "HttpOnly" in set_cookies[0] and "Max-Age=300" in set_cookies[0] and "Path=/therapist" in set_cookies[0]
        for path in ("/therapist/dashboard", "/therapist/patients/P-001", "/therapist/settings", "/therapist/people"):
            assert c.get(path, follow_redirects=False).status_code == 303, path
        assert c.get("/therapist/api/me").status_code == 401
        assert c.post("/therapist/api/patients/P-001/details", json={"label": "x", "notes": ""}, headers=H).status_code == 401
        assert "Enter your code" in c.get("/therapist/signin/code").text
        bad = c.post("/therapist/api/login/code", json={"code": "000000"}, headers=H)
        assert bad.status_code == 401 and "did not work" in bad.json()["error"]
        good = c.post("/therapist/api/login/code", json={"code": _app_code(tmp_db, fake_clock, "therapist"),
                                                         "next": "/therapist/patients/P-001"}, headers=H)
        assert good.status_code == 200 and good.json()["redirect"] == "/therapist/patients/P-001"
        names = sorted(h.split("=")[0] for h in good.headers.get_list("set-cookie"))
        assert names == ["limber_known", "limber_staff", "limber_staff_step"]       # signed in; the step cookie cleared
        assert c.get("/therapist/patients/P-001").status_code == 200
        history = c.get("/therapist/people/history?kind=signins").text
        assert "Signed in with a code" in history and "Wrong sign-in code" in history


def test_the_code_page_needs_a_password_first(tmp_db, fake_clock):
    seed(tmp_db, fake_clock)
    with client(tmp_db, fake_clock) as c:
        r = c.get("/therapist/signin/code", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/therapist/signin"
        none = c.post("/therapist/api/login/code", json={"code": "123456"}, headers=H)
        assert none.status_code == 401 and "Start again with your password" in none.json()["error"]


def test_the_front_doors_pass_lands_on_the_code_page(tmp_db, fake_clock):
    seed(tmp_db, fake_clock)
    with client(tmp_db, fake_clock) as c:
        sign_in(c)
        _set_up(c, tmp_db, fake_clock)
        c.post("/therapist/api/logout", json={}, headers=H)
        with SessionStore(tmp_db, clock=fake_clock).open() as s:
            a_pass = admin.issue_pass(s, s.account_by_username("therapist").id, clock=fake_clock)
        r = c.get(f"/therapist/?pass={a_pass}", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/therapist/signin/code"
        assert [h.split("=")[0] for h in r.headers.get_list("set-cookie")] == ["limber_staff_step"]
        assert c.get("/therapist/dashboard", follow_redirects=False).status_code == 303
        ok = c.post("/therapist/api/login/code", json={"code": _app_code(tmp_db, fake_clock, "therapist")}, headers=H)
        assert ok.status_code == 200 and c.get("/therapist/dashboard").status_code == 200


def test_a_recovery_code_signs_in_and_the_page_counts_them_down(tmp_db, fake_clock):
    seed(tmp_db, fake_clock)
    with client(tmp_db, fake_clock) as c:
        sign_in(c)
        codes = _set_up(c, tmp_db, fake_clock)
        c.post("/therapist/api/logout", json={}, headers=H)
        c.post("/therapist/api/login", json={"username": "therapist", "password": "correct horse battery"}, headers=H)
        assert c.post("/therapist/api/login/code", json={"code": codes[0]}, headers=H).status_code == 200
        assert "9 of 10 recovery codes left" in c.get("/therapist/settings/two-step").text
        fresh = c.post("/therapist/api/me/two-step/recovery", json={"code": _app_code(tmp_db, fake_clock, "therapist")},
                       headers=H)
        assert fresh.status_code == 200 and len(fresh.json()["list"]) == 10
        assert "data.list.forEach" in c.get("/therapist/static/forms.js").text        # one code to a line on the page
        assert ".code-list li{white-space:nowrap}" in c.get("/therapist/static/limber.css").text
        assert "10 of 10 recovery codes left" in c.get("/therapist/settings/two-step").text


def test_when_the_clinic_requires_it_a_person_sets_it_up_before_anything_else(tmp_db, fake_clock):
    seed(tmp_db, fake_clock)
    with client(tmp_db, fake_clock) as c:
        sign_in(c)                                                                   # an admin and therapist
        assert "Require two-step sign-in for all staff" in c.get("/therapist/people").text
        assert c.post("/therapist/api/people/two-step-required", json={"required": True}, headers=H).status_code == 200
        for path in ("/therapist/dashboard", "/therapist/patients/P-001", "/therapist/people", "/therapist/settings"):
            r = c.get(path, follow_redirects=False)
            assert r.status_code == 303 and r.headers["location"] == "/therapist/settings/two-step", path
        api = c.post("/therapist/api/patients/P-001/details", json={"label": "x", "notes": ""}, headers=H)
        assert api.status_code == 403 and api.json()["two_step_setup"] is True
        page = c.get("/therapist/settings/two-step").text
        assert "Your clinic requires two-step sign-in" in page
        _set_up(c, tmp_db, fake_clock)
        assert c.get("/therapist/dashboard").status_code == 200
        assert "cannot be turned off" in c.get("/therapist/settings/two-step").text
        off = c.post("/therapist/api/me/two-step/off", json={"code": _app_code(tmp_db, fake_clock, "therapist")}, headers=H)
        assert off.status_code == 400 and "requires" in off.json()["error"]
        c.post("/therapist/api/logout", json={}, headers=H)
        sign_in(c, "rivera")                                                         # someone who has not set it up
        assert c.get("/therapist/patients/P-002", follow_redirects=False).headers["location"] == "/therapist/settings/two-step"
        assert c.post("/therapist/api/people/two-step-required", json={"required": False}, headers=H).status_code == 403
        assert 'data.two_step_setup' in c.get("/therapist/static/clinic.js").text
        # The set-up page's own once-a-minute check must not send the page to itself and wipe a half-typed code.
        assert 'location.pathname !== BASE + "/settings/two-step"' in c.get("/therapist/static/clinic.js").text
        assert 'form[data-signin-code]' in c.get("/therapist/static/clinic.js").text


def test_an_admin_resets_a_colleague_and_only_an_admin(tmp_db, fake_clock):
    made = seed(tmp_db, fake_clock)
    with client(tmp_db, fake_clock) as c:
        sign_in(c, "rivera")
        _set_up(c, tmp_db, fake_clock, "rivera")
        assert c.post(f"/therapist/api/people/accounts/{made['therapist'].id}/two-step/reset", json={}, headers=H).status_code == 403
        c.post("/therapist/api/logout", json={}, headers=H)
        sign_in(c)
        people = c.get("/therapist/people").text
        assert "Two-step sign-in</th>" in people and "Reset" in people
        r = c.post(f"/therapist/api/people/accounts/{made['rivera'].id}/two-step/reset", json={}, headers=H)
        assert r.status_code == 200 and "reset for Rivera" in r.json()["notice"]
        assert "Two-step sign-in reset" in c.get("/therapist/people/history").text
        c.post("/therapist/api/logout", json={}, headers=H)
        assert sign_in(c, "rivera").json()["redirect"] == "/therapist/dashboard"     # the password is enough again


def test_turning_it_off_needs_a_code(tmp_db, fake_clock):
    seed(tmp_db, fake_clock)
    with client(tmp_db, fake_clock) as c:
        sign_in(c)
        _set_up(c, tmp_db, fake_clock)
        assert c.post("/therapist/api/me/two-step/off", json={"code": "000000"}, headers=H).status_code == 400
        r = c.post("/therapist/api/me/two-step/off", json={"code": _app_code(tmp_db, fake_clock, "therapist")}, headers=H)
        assert r.status_code == 200
        assert "Two-step sign-in</dt><dd>Off" in c.get("/therapist/settings").text


def test_the_command_line_resets_it_on_the_clinic_computer(tmp_db, fake_clock, monkeypatch, capsys):
    import argparse
    from interfaces import cli
    seed(tmp_db, fake_clock)
    with client(tmp_db, fake_clock) as c:
        sign_in(c)
        _set_up(c, tmp_db, fake_clock)
    monkeypatch.setenv("PTASSIST_DB", str(tmp_db))
    assert cli.cmd_portal(argparse.Namespace(portal_cmd="admin", admin_cmd="reset-two-step", username="nobody")) == 1
    assert cli.cmd_portal(argparse.Namespace(portal_cmd="admin", admin_cmd="reset-two-step", username="Therapist")) == 0
    assert "Two-step sign-in is reset for therapist" in capsys.readouterr().out
    with SessionStore(tmp_db).open() as s:
        assert s.account_by_username("therapist").two_step is False
        assert s.account_audit_list(1)[0]["event"] == "two_step_reset" and s.account_audit_list(1)[0]["actor"] is None


def test_the_requirement_also_closes_the_live_session_socket(tmp_db, fake_clock):
    """The socket is registered outside the page wrapper, so it needs the same rule said to it (FR-018)."""
    import json
    from starlette.websockets import WebSocketDisconnect
    seed(tmp_db, fake_clock)
    start = json.dumps({"type": "start", "patient_id": "P-001", "exercise": "squat", "target_reps": 10})
    with client(tmp_db, fake_clock) as c:
        sign_in(c)
        with c.websocket_connect("/therapist/ws/live", headers=H) as ws:      # nothing required yet: it opens
            ws.send_text(start)
            assert ws.receive_json()["type"] == "state"
        assert c.post("/therapist/api/people/two-step-required", json={"required": True}, headers=H).status_code == 200
        with pytest.raises(WebSocketDisconnect):                              # required, and not set up
            with c.websocket_connect("/therapist/ws/live", headers=H) as ws:
                ws.send_text(start)
                ws.receive_json()
        _set_up(c, tmp_db, fake_clock)
        with c.websocket_connect("/therapist/ws/live", headers=H) as ws:      # set up: it opens again
            ws.send_text(start)
            assert ws.receive_json()["type"] == "state"


# ---- found in review before the pull request ---------------------------------------------------------------------

def _pending(s, clock, limiter, username="theo"):
    with pytest.raises(admin.SecondStepNeeded) as needed:
        admin.sign_in(s, PASSWORD, "c", limiter, clock=clock, username=username)
    return needed.value.token


def _wrong_code(s, account_id, clock):
    """Six digits that are not one of the three codes accepted now."""
    good = {_now_code(s, account_id, clock, offset) for offset in (-1, 0, 1)}
    return next(c for c in ("000000", "111111", "222222", "333333") if c not in good)


def _wrong_codes(s, clock, limiter, account_id, count, expect=None):
    for _ in range(count):
        clock.set(clock() + timedelta(minutes=16))            # spaced out, so the short waits never start
        with pytest.raises(access.AccessDenied, match=expect):
            admin.complete_second_step(s, KEY, _pending(s, clock, limiter), _wrong_code(s, account_id, clock), "c",
                                       limiter, clock)


@pytest.mark.parametrize("digits", ["０１２３４５６７８９", "٠١٢٣٤٥٦٧٨٩", "०१२३४५६७८९"])
def test_a_code_typed_with_another_keyboards_digits_is_read(digits):
    """Full-width, Arabic-Indic and Devanagari digits are the same six numbers. They used to stop the server."""
    secret, now = twostep.new_secret(), datetime(2026, 5, 4, 9, 0, tzinfo=timezone.utc)
    step = twostep.step_of(now)
    typed = "".join(digits[int(ch)] for ch in twostep.code_at(secret, step))
    assert twostep.matching_step(secret, typed, now) == step
    wrong = "".join(digits[(int(ch) + 1) % 10] for ch in twostep.code_at(secret, step))
    assert twostep.matching_step(secret, wrong, now) in (None, step - 1, step + 1)      # read, and (almost surely) refused
    assert twostep.clean_code("12345²") == "12345"                                       # a superscript is no digit


def test_other_digits_at_the_code_page_are_a_wrong_code_not_a_server_error(tmp_db, fake_clock):
    seed(tmp_db, fake_clock)
    with client(tmp_db, fake_clock) as c:
        sign_in(c)
        _set_up(c, tmp_db, fake_clock)
        c.post("/therapist/api/logout", json={}, headers=H)
        c.post("/therapist/api/login", json={"username": "therapist", "password": "correct horse battery"}, headers=H)
        right = _app_code(tmp_db, fake_clock, "therapist")
        wrong = "".join("０１２３４５６７８９"[(int(ch) + 1) % 10] for ch in right)
        assert c.post("/therapist/api/login/code", json={"code": wrong}, headers=H).status_code == 401
        full_width = "".join("０１２３４５６７８９"[int(ch)] for ch in right)
        assert c.post("/therapist/api/login/code", json={"code": full_width}, headers=H).status_code == 200


def test_a_code_is_accepted_once_even_when_two_requests_read_the_record_together(world, monkeypatch):
    """Both requests read "last step used" before either writes. The record itself must refuse the second."""
    s, clock, limiter, boss, theo, kim = world
    theo, _ = _turn_on(s, clock, theo)
    code, before = _now_code(s, theo.id, clock), s.two_step_get(theo.id)
    monkeypatch.setattr(s, "two_step_get", lambda account_id: dict(before))      # every read is the early one
    assert admin._code_ok(s, KEY, theo.id, code, clock) is True
    assert admin._code_ok(s, KEY, theo.id, code, clock) is False
    assert admin._code_ok(s, KEY, theo.id, _now_code(s, theo.id, clock, -1), clock) is False     # nor an earlier step


def test_nineteen_wrong_codes_in_a_row_leave_the_right_one_working(world):
    s, clock, limiter, boss, theo, kim = world
    theo, _ = _turn_on(s, clock, theo)
    _wrong_codes(s, clock, limiter, theo.id, 19, expect="did not work")
    assert s.second_step_failures(theo.id) == 19
    clock.set(clock() + timedelta(minutes=16))
    assert admin.complete_second_step(s, KEY, _pending(s, clock, limiter), _now_code(s, theo.id, clock), "c", limiter, clock)
    assert s.second_step_failures(theo.id) == 0                                  # a right code starts the count again
    assert "second_step_closed" not in [e["event"] for e in s.admin_audit_list()]


def test_twenty_wrong_codes_in_a_row_switch_six_digit_codes_off(world):
    """Someone who holds the password could otherwise keep guessing: about eight tries every fifteen minutes."""
    s, clock, limiter, boss, theo, kim = world
    theo, recovery = _turn_on(s, clock, theo)
    _wrong_codes(s, clock, limiter, theo.id, 19, expect="did not work")
    _wrong_codes(s, clock, limiter, theo.id, 1, expect="switched off")           # the twentieth says so
    clock.set(clock() + timedelta(minutes=16))
    with pytest.raises(access.AccessDenied, match="switched off"):               # now the right code is refused too
        admin.complete_second_step(s, KEY, _pending(s, clock, limiter), _now_code(s, theo.id, clock), "c", limiter, clock)
    with pytest.raises(access.AccessDenied, match="switched off"):               # in My settings as well
        admin.two_step_new_recovery_codes(s, KEY, theo, _now_code(s, theo.id, clock), "c", limiter, clock)
    events = [e["event"] for e in s.admin_audit_list()]
    assert events.count("second_step_failed") == 20 and events.count("second_step_closed") == 1
    from src.clinic import people
    assert admin.MAX_WRONG_CODES == 20 and "20 wrong" in people._SIGNIN_EVENTS["second_step_closed"]
    clock.set(clock() + timedelta(minutes=16))
    assert admin.complete_second_step(s, KEY, _pending(s, clock, limiter), recovery[0], "c", limiter, clock)
    clock.set(clock() + timedelta(seconds=31))                                   # a recovery code still signs in,
    assert admin.complete_second_step(s, KEY, _pending(s, clock, limiter), _now_code(s, theo.id, clock), "c", limiter, clock)


def test_a_reset_and_a_new_set_up_start_the_count_again(world):
    s, clock, limiter, boss, theo, kim = world
    theo, _ = _turn_on(s, clock, theo)
    _wrong_codes(s, clock, limiter, theo.id, 20)
    admin.two_step_reset(s, boss, theo.id)
    clock.set(clock() + timedelta(minutes=1))
    theo, _ = _turn_on(s, clock, s.account_get(theo.id))                         # a new key on a new phone
    assert s.second_step_failures(theo.id) == 0
    assert admin.complete_second_step(s, KEY, _pending(s, clock, limiter), _now_code(s, theo.id, clock), "c", limiter, clock)


def test_an_admin_cannot_reset_their_own_two_step_without_a_code(world):
    """Turning it off for yourself takes a code. A reset of yourself from a signed-in computer would skip that."""
    s, clock, limiter, boss, theo, kim = world
    boss, _ = _turn_on(s, clock, boss)
    with pytest.raises(twostep.TwoStepError, match="yourself"):
        admin.two_step_reset(s, boss, boss.id)
    assert s.account_get(boss.id).two_step is True
    admin.two_step_reset(s, None, boss.id)                                       # the clinic computer's command line may
    assert s.account_get(boss.id).two_step is False


def test_the_people_page_refuses_an_admin_resetting_themselves(tmp_db, fake_clock):
    made = seed(tmp_db, fake_clock)
    with client(tmp_db, fake_clock) as c:
        sign_in(c)
        _set_up(c, tmp_db, fake_clock)
        r = c.post(f"/therapist/api/people/accounts/{made['therapist'].id}/two-step/reset", json={}, headers=H)
        assert r.status_code == 400 and "yourself" in r.json()["error"]
        assert "Two-step sign-in</dt><dd>On" in c.get("/therapist/settings").text


def test_new_recovery_codes_are_recorded(world):
    s, clock, limiter, boss, theo, kim = world
    theo, _ = _turn_on(s, clock, theo)
    admin.two_step_new_recovery_codes(s, KEY, theo, _now_code(s, theo.id, clock), "c", limiter, clock)
    assert s.account_audit_list(1)[0] == {"at": s._now(), "event": "two_step_codes", "actor": theo.id,
                                          "subject": f"therapist:{theo.id}"}


def test_before_set_up_the_required_page_shows_no_inbox_count(tmp_db, fake_clock, monkeypatch):
    """"Before anything else" includes how many patients are waiting."""
    from src.clinic import inbox
    monkeypatch.setattr(inbox, "needs_you", lambda store: [1, 2, 3])
    seed(tmp_db, fake_clock)
    with client(tmp_db, fake_clock) as c:
        sign_in(c)
        assert "data-count>3<" in c.get("/therapist/settings/two-step").text      # not required: the usual top bar
        assert c.post("/therapist/api/people/two-step-required", json={"required": True}, headers=H).status_code == 200
        page = c.get("/therapist/settings/two-step").text
        assert "Your clinic requires two-step sign-in" in page
        assert "data-count" not in page and "data-badge" not in page
        assert c.get("/therapist/api/needs").status_code == 403


def test_the_front_door_remembers_the_device_only_after_the_code(tmp_db):
    from starlette.testclient import TestClient
    from interfaces.patient_portal import create_app
    origin, clock = "http://testserver", FixedClock(T0)
    with SessionStore(tmp_db, clock=clock).open() as s:
        boss = admin.set_password(s, PASSWORD)
        _turn_on(s, clock, boss)
    app = create_app(db_path=tmp_db, key=KEY, allowed_origins=[origin], therapist_url="http://therapist.test:8501",
                     clock=clock)
    with TestClient(app, base_url=origin) as c:
        door = c.post("/api/admin/login", json={"password": PASSWORD}, headers={"Origin": origin})
        assert door.status_code == 200 and "?pass=" in door.json()["redirect"]
        assert not any(h.startswith("limber_known=") for h in door.headers.get_list("set-cookie"))


def test_at_the_code_page_twenty_wrong_codes_switch_six_digit_codes_off(tmp_db, fake_clock):
    seed(tmp_db, fake_clock)
    password = {"username": "therapist", "password": "correct horse battery"}
    with client(tmp_db, fake_clock) as c:
        sign_in(c)
        recovery = _set_up(c, tmp_db, fake_clock)
        c.post("/therapist/api/logout", json={}, headers=H)
        for n in range(20):
            fake_clock.advance(16 * 60)                                            # spaced out: no short wait starts
            assert c.post("/therapist/api/login", json=password, headers=H).json()["second_step"] is True
            good = {_app_code(tmp_db, fake_clock, "therapist", offset) for offset in (-1, 0, 1)}
            wrong = next(x for x in ("000000", "111111", "222222", "333333") if x not in good)
            r = c.post("/therapist/api/login/code", json={"code": wrong}, headers=H)
            assert r.status_code == 401 and ("switched off" in r.json()["error"]) == (n == 19), n
        fake_clock.advance(16 * 60)
        c.post("/therapist/api/login", json=password, headers=H)
        right = c.post("/therapist/api/login/code", json={"code": _app_code(tmp_db, fake_clock, "therapist")}, headers=H)
        assert right.status_code == 401 and "Use a recovery code" in right.json()["error"]
        assert c.get("/therapist/dashboard", follow_redirects=False).status_code == 303          # still not signed in
        fake_clock.advance(16 * 60)
        c.post("/therapist/api/login", json=password, headers=H)
        assert c.post("/therapist/api/login/code", json={"code": recovery[0]}, headers=H).status_code == 200
        history = c.get("/therapist/people/history?kind=signins").text
        assert "Six-digit codes switched off after 20 wrong in a row" in history
        assert "New recovery codes made" not in history


# ---- found by the security review of the branch ------------------------------------------------------------------

def test_the_set_up_key_belongs_to_the_sign_in_that_began_it(world):
    """Someone who signed in with a stolen password before the owner enrolled could copy the key off the set-up
    page, and later make the owner's codes. A key now lives in one sign-in."""
    s, clock, limiter, boss, theo, kim = world
    copied = admin.two_step_begin(s, KEY, theo, "sign-in-A", clock)["secret"]
    mine = admin.two_step_begin(s, KEY, theo, "sign-in-B", clock)["secret"]
    assert mine != copied                                                        # another sign-in gets its own key
    assert admin.two_step_begin(s, KEY, theo, "sign-in-B", clock)["secret"] == mine          # a reload keeps it
    code = twostep.code_at(mine, twostep.step_of(clock()))
    with pytest.raises(twostep.TwoStepError, match="another sign-in"):
        admin.two_step_confirm(s, KEY, theo, code, "sign-in-A", clock)
    assert len(admin.two_step_confirm(s, KEY, theo, code, "sign-in-B", clock)) == 10
    clock.set(clock() + timedelta(seconds=31))
    with pytest.raises(access.AccessDenied):                                     # the copied key makes no valid code
        admin.complete_second_step(s, KEY, _pending(s, clock, limiter),
                                   twostep.code_at(copied, twostep.step_of(clock())), "c", limiter, clock)
    assert admin.complete_second_step(s, KEY, _pending(s, clock, limiter),
                                      twostep.code_at(mine, twostep.step_of(clock())), "c", limiter, clock)


def test_a_set_up_left_for_more_than_fifteen_minutes_starts_again(world):
    s, clock, limiter, boss, theo, kim = world
    first = admin.two_step_begin(s, KEY, theo, SESSION, clock)["secret"]
    clock.set(clock() + timedelta(minutes=14))
    assert admin.two_step_begin(s, KEY, theo, SESSION, clock)["secret"] == first
    clock.set(clock() + timedelta(minutes=2))
    with pytest.raises(twostep.TwoStepError, match="run out"):
        admin.two_step_confirm(s, KEY, theo, twostep.code_at(first, twostep.step_of(clock())), SESSION, clock)
    assert s.account_get(theo.id).two_step is False
    assert admin.two_step_begin(s, KEY, theo, SESSION, clock)["secret"] != first


def _key_on_page(c):
    return re.search(r'<code class="code">([A-Z2-7 ]+)</code>', c.get("/therapist/settings/two-step").text).group(1).replace(" ", "")


def test_someone_who_saw_the_set_up_page_first_cannot_sign_in_later(tmp_db, fake_clock):
    seed(tmp_db, fake_clock)
    password = {"username": "therapist", "password": "correct horse battery"}
    with client(tmp_db, fake_clock) as thief, client(tmp_db, fake_clock) as owner:
        sign_in(thief)
        copied = _key_on_page(thief)
        sign_in(owner)
        shown = _key_on_page(owner)
        assert shown != copied
        now = lambda key: twostep.code_at(key, twostep.step_of(fake_clock()))
        assert owner.post("/therapist/api/me/two-step/confirm", json={"code": now(shown)}, headers=H).status_code == 200
        # turning it on ends every other sign-in of the account, and keeps this one
        assert thief.get("/therapist/dashboard", follow_redirects=False).status_code == 303
        assert owner.get("/therapist/dashboard").status_code == 200
        fake_clock.advance(31)
        assert thief.post("/therapist/api/login", json=password, headers=H).json()["second_step"] is True
        assert thief.post("/therapist/api/login/code", json={"code": now(copied)}, headers=H).status_code == 401
        assert thief.get("/therapist/dashboard", follow_redirects=False).status_code == 303


def test_an_attempt_is_counted_before_the_code_is_looked_at(world, monkeypatch):
    """Requests sent together each see the ones before them, so a burst cannot try more codes than the cap."""
    s, clock, limiter, boss, theo, kim = world
    theo, _ = _turn_on(s, clock, theo)
    counted, real = [], admin._code_ok

    def looking(store, key, account_id, code, clock_):
        counted.append(store.second_step_failures(account_id))
        return real(store, key, account_id, code, clock_)
    monkeypatch.setattr(admin, "_code_ok", looking)
    with pytest.raises(access.AccessDenied):
        admin.complete_second_step(s, KEY, _pending(s, clock, limiter), _wrong_code(s, theo.id, clock), "c", limiter, clock)
    clock.set(clock() + timedelta(minutes=16))
    assert admin.complete_second_step(s, KEY, _pending(s, clock, limiter), _now_code(s, theo.id, clock), "c", limiter, clock)
    assert counted == [1, 2]                                                     # each was counted first
    events = [e["event"] for e in s.admin_audit_list()]
    assert events.count("second_step_failed") == 1 and s.second_step_failures(theo.id) == 0   # the right one left no mark


def test_the_shared_demo_has_no_two_step(tmp_db, fake_clock, monkeypatch):
    """Its staff passwords are published, so any visitor could turn it on for a shared account and shut the rest out."""
    from src.ptlog import backend
    seed(tmp_db, fake_clock)
    with SessionStore(tmp_db, clock=fake_clock).open() as s:
        backend.mark_simulated(s)
    monkeypatch.setattr(backend, "hosted", lambda: True)
    monkeypatch.setenv("LIMBER_DEMO", "1")                                       # a hosted record opens only in demo mode
    with client(tmp_db, fake_clock) as c:
        sign_in(c)
        page = c.get("/therapist/settings/two-step")
        assert page.status_code == 200 and "switched off in this demo" in page.text and "data:image" not in page.text
        assert c.post("/therapist/api/me/two-step/confirm", json={"code": "123456"}, headers=H).status_code == 400
        required = c.post("/therapist/api/people/two-step-required", json={"required": True}, headers=H)
        assert required.status_code == 400 and "demo" in required.json()["error"]
        assert "Require two-step sign-in" not in c.get("/therapist/people").text
        assert c.get("/therapist/dashboard").status_code == 200                 # and nobody is sent to set it up
    monkeypatch.setattr(backend, "hosted", lambda: False)                        # the same data on a clinic's own computer
    with client(tmp_db, fake_clock) as c:
        sign_in(c)
        assert "data:image" in c.get("/therapist/settings/two-step").text
