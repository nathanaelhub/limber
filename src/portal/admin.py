"""
Therapist sign-in (feature 007, US6; per account since feature 016): the staff door on the front page,
single-use passes that hand a signed-in person over to the therapist app, and their sign-ins.

The installation password of feature 007 is now the password of the first admin-therapist account
(username "therapist"); setting it from the command line still works, and a door that is given no
username checks it, so a one-therapist installation signs in exactly as before. Nothing here knows
about web frameworks.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Callable, List, Optional, Set, Tuple

from src.portal import accounts, twostep
from src.portal.access import DENIED_ADMIN_MESSAGE, AccessDenied, LockedOut, LoginLimiter, token_hash
from src.ptlog.models import Account, PortalError
from src.ptlog.store import SessionStore, _ts_key

MIN_LENGTH, MAX_LENGTH = accounts.MIN_PASSWORD, accounts.MAX_PASSWORD
PASS_LIFETIME = timedelta(seconds=60)
SIGN_IN_LIFETIME = timedelta(hours=8)
# Spec 024, FR-005: a staff sign-in ends after this long without activity. The time of last activity is saved at
# most once a minute: each save is a write, and a round trip to Turso on the hosted demo.
IDLE_LIMIT = timedelta(minutes=30)
TOUCH_INTERVAL = timedelta(minutes=1)
IDLE_MESSAGE = "You were signed out after 30 minutes without activity."
STAFF = ("admin", "therapist")


# Two-step sign-in (spec 024, Story 5). After the password, an account with two-step on holds only this short
# sign-in, which opens nothing but the code page.
SECOND_STEP_LIFETIME = timedelta(minutes=5)
REQUIRED_SETTING = "staff_two_step_required"
DENIED_CODE_MESSAGE = "That code did not work. Wait for the next one, or use a recovery code."
# Six digits are a million codes, and three are right at any moment. The short waits alone would let someone who
# holds the password try about eight every fifteen minutes for as long as they like, so wrong codes in a row are
# capped for good: at twenty, a guesser has had six chances in a hundred thousand.
MAX_WRONG_CODES = 20
CLOSED_CODE_MESSAGE = ("Six-digit codes are switched off for this account, because too many wrong ones were entered. "
                       "Use a recovery code, or ask an admin to reset two-step sign-in.")


class SecondStepNeeded(PortalError):
    """The password was right and the account has two-step on. `token` is the short second-step sign-in: it is not
    a sign-in, and `signed_in` refuses it. A caller that does not know about two-step fails closed."""

    def __init__(self, token: str, account_id: int):
        super().__init__("Enter the six-digit code from your authenticator app.")
        self.token = token
        self.account_id = account_id


class NotConfigured(PortalError):
    def __init__(self):
        super().__init__("Therapist sign-in has not been set up on this installation. "
                         "Set a password with: python interfaces/cli.py portal admin set-password")


def password_is_set(store: SessionStore) -> bool:
    return store.staff_password_exists()


def set_password(store: SessionStore, password: Optional[str]) -> Account:
    """Set the installation account's password, creating that account the first time."""
    salt, digest = accounts.hash_password(password)
    account = store.installation_account()
    if account is None:
        account = accounts.create_account(store, username="therapist", display_name="Therapist",
                                          password=password, role="therapist", is_admin=True)
    else:
        store.account_set_password(account.id, salt, digest)
    store.admin_audit_add("password_set", account_id=account.id)
    return account


def clear_password(store: SessionStore) -> bool:
    account = store.installation_account()
    if account is None or not account.has_password:
        return False
    store.account_set_password(account.id, None, None)
    store.admin_audit_add("password_cleared", account_id=account.id)
    return True


def verify_password(store: SessionStore, password: Optional[str]) -> bool:
    account = store.installation_account()
    return account is not None and accounts.password_matches(store, account.id, password)


def check_password(store: SessionStore, password: Optional[str], client: str, limiter: LoginLimiter,
                   username: Optional[str] = None, known: Optional[Set[int]] = None) -> Account:
    """The staff account signing in. Raise NotConfigured, LockedOut, or AccessDenied. `known`: the accounts this
    browser has signed in to before (spec 024, FR-002)."""
    if not password_is_set(store):
        raise NotConfigured()
    if not username:
        installation = store.installation_account()
        username = installation.username if installation and installation.has_password else "-"
    # Which account the attempt was for (021 N4): a known username's account, else "unknown username"; the typed
    # name itself is never stored, as it could be a mistyped password.
    named = store.account_by_username(username.strip().lower()) if isinstance(username, str) and username.strip() else None
    tried = named.id if named is not None else store.UNKNOWN_USERNAME
    try:
        account = accounts.authenticate(store, username, password, client, limiter, roles=STAFF, known=known)
    except LockedOut:
        store.admin_audit_add("locked_out", client, tried)
        raise
    except AccessDenied:
        store.admin_audit_add("login_failed", client, tried)
        raise AccessDenied(DENIED_ADMIN_MESSAGE)
    if not account.two_step:                               # with two-step on, the sign-in is not complete yet
        store.admin_audit_add("login_ok", client, account.id)
    return account


def _new_token(store: SessionStore, kind: str, lifetime: timedelta, account_id: int,
               clock: Callable[[], datetime]) -> str:
    import secrets
    token = secrets.token_urlsafe(32)
    store.admin_token_add(token_hash(token), kind, clock() + lifetime, account_id)
    return token


def _state(store: SessionStore, token: Optional[str], kind: str, clock: Callable[[], datetime],
           active: bool = True) -> Tuple[Optional[Account], Optional[str]]:
    """(the account, None) while the token holds; (None, "idle") on the check that ends a sign-in for being idle;
    (None, None) for anything else that is not a live token. `active` is False for a page's own background check,
    which must not count as activity: it can end an idle sign-in but never extends one."""
    if not token or not isinstance(token, str):
        return None, None
    hashed = token_hash(token)
    row = store.admin_token_get(hashed)
    if row is None or row[0] != kind:
        return None, None
    now = clock()
    account = store.account_get(row[2])
    if _ts_key(row[1]) <= _ts_key(now.isoformat()) or account is None or account.status != "active":
        store.admin_token_delete(hashed)
        return None, None
    if kind == "signin":
        seen = datetime.fromisoformat(row[3]) if row[3] else None
        if seen is not None and now - seen > IDLE_LIMIT:
            store.admin_token_delete(hashed)
            store.admin_audit_add("idle_signout", None, account.id)
            return None, "idle"
        if active and (seen is None or now - seen >= TOUCH_INTERVAL):
            store.admin_token_touch(hashed, now)
    return account, None


def _valid(store: SessionStore, token: Optional[str], kind: str, clock: Callable[[], datetime]) -> Optional[Account]:
    return _state(store, token, kind, clock)[0]


def issue_pass(store: SessionStore, account_id: Optional[int] = None,
               clock: Callable[[], datetime] = datetime.now) -> str:
    """A single-use pass, valid one minute, that the front page hands to the therapist app."""
    if account_id is None:
        account_id = store.installation_account().id
    return _new_token(store, "pass", PASS_LIFETIME, account_id, clock)


def _after_password(store: SessionStore, account: Account, clock: Callable[[], datetime]) -> str:
    """The sign-in token, or SecondStepNeeded with the short second-step sign-in when the account has two-step on."""
    if account.two_step:
        raise SecondStepNeeded(_new_token(store, "second_step", SECOND_STEP_LIFETIME, account.id, clock), account.id)
    return _new_token(store, "signin", SIGN_IN_LIFETIME, account.id, clock)


def redeem_pass(store: SessionStore, a_pass: Optional[str], clock: Callable[[], datetime] = datetime.now) -> Optional[str]:
    """Exchange a valid pass for a sign-in token of the same account; the pass stops working. Raises
    SecondStepNeeded when the account has two-step on: the front door checked only the password."""
    account = _valid(store, a_pass, "pass", clock)
    if account is None or not store.admin_token_delete(token_hash(a_pass)):
        return None
    return _after_password(store, account, clock)


def sign_in(store: SessionStore, password: Optional[str], client: str, limiter: LoginLimiter,
            clock: Callable[[], datetime] = datetime.now, username: Optional[str] = None,
            known: Optional[Set[int]] = None) -> str:
    """A sign-in token for the right password. Raises SecondStepNeeded when the account has two-step on."""
    account = check_password(store, password, client, limiter, username=username, known=known)
    return _after_password(store, account, clock)


def signed_in(store: SessionStore, token: Optional[str], clock: Callable[[], datetime] = datetime.now) -> Optional[Account]:
    """The signed-in staff account for this token, or None. Asking counts as activity."""
    return _valid(store, token, "signin", clock)


def sign_in_state(store: SessionStore, token: Optional[str], clock: Callable[[], datetime] = datetime.now,
                  active: bool = True) -> Tuple[Optional[Account], Optional[str]]:
    """(the account, None), or (None, "idle") when this very check ended the sign-in for being idle, so the
    person can be told why (spec 024, FR-006)."""
    return _state(store, token, "signin", clock, active)


def sign_out(store: SessionStore, token: Optional[str], client: Optional[str] = None) -> None:
    row = store.admin_token_get(token_hash(token)) if token else None
    if token and store.admin_token_delete(token_hash(token)):
        store.admin_audit_add("logout", client, row[2] if row else None)


def history(store: SessionStore, limit: int = 200, offset: int = 0) -> List[dict]:
    return store.admin_audit_list(limit, offset)


# ----------------------------------------------------------------------------- two-step sign-in (spec 024, Story 5)

def two_step_required(store: SessionStore) -> bool:
    """The clinic setting: every staff member must use two-step sign-in. Off unless an admin turns it on."""
    return store.clinic_setting(REQUIRED_SETTING, "0") == "1"


DEMO_MESSAGE = ("Two-step sign-in is switched off in this demo. Its sign-ins are shared, so anyone could turn it "
                "on for an account and shut everyone else out.")


def two_step_available(store: SessionStore) -> bool:
    """False on the shared public demo (a hosted record of simulated data): its staff passwords are published."""
    from src.ptlog import backend
    return not (backend.hosted() and store.clinic_setting(backend.MARKER) == "1")


def must_set_up_two_step(store: SessionStore, account: Optional[Account]) -> bool:
    """The clinic requires two-step sign-in and this staff member has not set it up (spec 024, FR-018). Every way
    into the clinic app asks this: the page wrapper, and the live-session socket beside it."""
    return (account is not None and not account.two_step and two_step_required(store)
            and two_step_available(store))


def set_two_step_required(store: SessionStore, actor: Account, on: bool) -> None:
    if actor is None or not actor.is_admin or actor.status != "active":
        raise accounts.NotAllowed()
    if on and not two_step_available(store):
        raise twostep.TwoStepError(DEMO_MESSAGE)
    if on != two_step_required(store):
        store.set_clinic_setting(REQUIRED_SETTING, "1" if on else "0")
        store.account_audit_add("two_step_required" if on else "two_step_optional", actor.id, None)


def second_step_account(store: SessionStore, token: Optional[str],
                        clock: Callable[[], datetime] = datetime.now) -> Optional[Account]:
    """The account waiting at the code page with this short sign-in, or None."""
    return _valid(store, token, "second_step", clock)


def two_step_begin(store: SessionStore, key: bytes, account: Account, session: str,
                   clock: Callable[[], datetime] = datetime.now) -> dict:
    """The key to scan or type. It is made for this sign-in (`session` is the sign-in token's hash) and is good
    for fifteen minutes, so a reload shows the same QR code, and a key that another sign-in saw, or that sat on a
    screen, can never be the one confirmed. Nothing is on until a code from it has been entered."""
    if account.role not in STAFF:
        raise twostep.TwoStepError("Two-step sign-in is for staff accounts.")
    if account.two_step:
        raise twostep.TwoStepError("Two-step sign-in is already on.")
    if not two_step_available(store):
        raise twostep.TwoStepError(DEMO_MESSAGE)
    secret = twostep.unseal_pending(key, store.two_step_get(account.id)["secret"], session, clock())
    if secret is None:
        secret = twostep.new_secret()
        store.two_step_set_pending(account.id, twostep.seal_pending(key, secret, session, clock()))
    return {"secret": secret, "uri": twostep.setup_uri(secret, account.username)}


def _fresh_recovery_codes(store: SessionStore, key: bytes, account_id: int) -> List[str]:
    codes = twostep.new_recovery_codes()
    store.recovery_codes_replace(account_id, [twostep.recovery_hash(key, c) for c in codes])
    return codes


def two_step_confirm(store: SessionStore, key: bytes, account: Account, code, session: str,
                     clock: Callable[[], datetime] = datetime.now) -> List[str]:
    """Turn two-step on with a first code from the app, in the sign-in that began the set-up. Every other sign-in
    of the account ends. Returns the ten recovery codes, shown this once."""
    state = store.two_step_get(account.id)
    if account.two_step or not state["secret"]:
        raise twostep.TwoStepError("Start the set-up again from My settings.")
    if not two_step_available(store):
        raise twostep.TwoStepError(DEMO_MESSAGE)
    secret = twostep.unseal_pending(key, state["secret"], session, clock())
    if secret is None:
        raise twostep.TwoStepError("That set-up has run out, or was begun in another sign-in. Reload this page "
                                   "and scan the new code.")
    step = twostep.matching_step(secret, code, clock())
    if step is None:
        raise twostep.TwoStepError("That code did not match. Check the time on your phone is right, then enter "
                                   "the next code the app shows.")
    store.two_step_confirm(account.id, step, twostep.seal(key, secret))
    store.end_other_sign_ins(account.id, session)
    store.account_audit_add("two_step_on", account.id, f"{account.role}:{account.id}")
    return _fresh_recovery_codes(store, key, account.id)


def _code_ok(store: SessionStore, key: bytes, account_id: int, code, clock: Callable[[], datetime]) -> bool:
    """A one-time code or a recovery code for this account. Whichever it was, it cannot be used again."""
    if twostep.looks_like_recovery(code):
        return store.recovery_code_use(account_id, twostep.recovery_hash(key, code))
    state = store.two_step_get(account_id)
    if not state["secret"] or not state["confirmed_at"]:
        return False
    step = twostep.matching_step(twostep.unseal(key, state["secret"]), code, clock(), state["last_step"])
    if step is None:
        return False
    return store.two_step_used(account_id, step)        # False when another request used this step first


def _checked_code(store: SessionStore, key: bytes, account: Account, code, client: str, limiter: LoginLimiter,
                  clock: Callable[[], datetime]) -> None:
    """Accept the code or raise. Wrong codes are limited per account like wrong passwords, wherever they are
    entered, and after MAX_WRONG_CODES in a row six-digit codes stop for the account until a recovery code signs
    in or two-step is reset, so nobody can try all million codes. A recovery code has 50 bits and is never closed."""
    limit_key = f"second:{account.id}"
    wait = limiter.retry_after(limit_key, store)
    if wait:
        store.admin_audit_add("locked_out", client, account.id)
        raise LockedOut(wait)
    six_digits = not twostep.looks_like_recovery(code)
    if six_digits and store.second_step_failures(account.id) >= MAX_WRONG_CODES:
        limiter.failure(limit_key, store)                   # not looked at, not recorded again: it is closed
        raise AccessDenied(CLOSED_CODE_MESSAGE)
    # Counted as wrong before it is looked at, and uncounted if it turns out right. Requests sent together each
    # see the ones before them, so a burst cannot try more codes than the cap allows.
    row, failures = store.second_step_attempt(client, account.id)
    if six_digits and failures > MAX_WRONG_CODES:
        limiter.failure(limit_key, store)
        raise AccessDenied(CLOSED_CODE_MESSAGE)
    if _code_ok(store, key, account.id, code, clock):
        store.second_step_attempt_ok(row)
        limiter.success(limit_key, store)
        return
    limiter.failure(limit_key, store)
    if failures == MAX_WRONG_CODES:
        store.admin_audit_add("second_step_closed", client, account.id)
        raise AccessDenied(CLOSED_CODE_MESSAGE)
    raise AccessDenied(DENIED_CODE_MESSAGE)


def complete_second_step(store: SessionStore, key: bytes, token: Optional[str], code, client: str,
                         limiter: LoginLimiter, clock: Callable[[], datetime] = datetime.now) -> str:
    """Exchange the short second-step sign-in and a valid code for a sign-in token."""
    account = second_step_account(store, token, clock)
    if account is None:
        raise AccessDenied("That sign-in ran out. Start again with your password.")
    _checked_code(store, key, account, code, client, limiter, clock)
    store.admin_token_delete(token_hash(token))
    store.admin_audit_add("second_step_ok", client, account.id)
    return _new_token(store, "signin", SIGN_IN_LIFETIME, account.id, clock)


def two_step_off(store: SessionStore, key: bytes, account: Account, code, client: str, limiter: LoginLimiter,
                 clock: Callable[[], datetime] = datetime.now) -> None:
    """Turn it off for oneself, with a current code. Not while the clinic requires it."""
    if not account.two_step:
        raise twostep.TwoStepError("Two-step sign-in is not on.")
    if two_step_required(store):
        raise twostep.TwoStepError("This clinic requires two-step sign-in, so it cannot be turned off.")
    _checked_code(store, key, account, code, client, limiter, clock)
    store.two_step_clear(account.id)
    store.account_audit_add("two_step_off", account.id, f"{account.role}:{account.id}")


def two_step_new_recovery_codes(store: SessionStore, key: bytes, account: Account, code, client: str,
                                limiter: LoginLimiter, clock: Callable[[], datetime] = datetime.now) -> List[str]:
    """Ten new recovery codes for a current code; the old ones stop working."""
    if not account.two_step:
        raise twostep.TwoStepError("Two-step sign-in is not on.")
    _checked_code(store, key, account, code, client, limiter, clock)
    store.account_audit_add("two_step_codes", account.id, f"{account.role}:{account.id}")
    return _fresh_recovery_codes(store, key, account.id)


def two_step_reset(store: SessionStore, actor: Optional[Account], account_id: int) -> Account:
    """An admin clears another staff member's two-step (a lost phone), and that person is signed out everywhere.
    `actor` None is the command line on the clinic computer. Recorded either way."""
    if actor is not None and (not actor.is_admin or actor.status != "active"):
        raise accounts.NotAllowed()
    target = store.account_get(account_id)
    if target is None or target.role not in STAFF:
        raise twostep.TwoStepError("No staff account with that number.")
    if actor is not None and actor.id == target.id:
        # Turning it off for oneself takes a code. Without this, anyone at a signed-in admin's computer could
        # drop that admin's second step and come back later with the password alone.
        raise twostep.TwoStepError("You cannot reset two-step sign-in for yourself. Turn it off in My settings with "
                                   "a code, or ask another admin. With a lost phone and no other admin, use a "
                                   "recovery code, or the command line on the clinic computer.")
    store.two_step_clear(target.id)
    store.end_sign_ins(target.id)
    store.account_audit_add("two_step_reset", actor.id if actor else None, f"{target.role}:{target.id}")
    return target
