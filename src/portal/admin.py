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

from src.portal import accounts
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


def redeem_pass(store: SessionStore, a_pass: Optional[str], clock: Callable[[], datetime] = datetime.now) -> Optional[str]:
    """Exchange a valid pass for a sign-in token of the same account; the pass stops working."""
    account = _valid(store, a_pass, "pass", clock)
    if account is None or not store.admin_token_delete(token_hash(a_pass)):
        return None
    return _new_token(store, "signin", SIGN_IN_LIFETIME, account.id, clock)


def sign_in(store: SessionStore, password: Optional[str], client: str, limiter: LoginLimiter,
            clock: Callable[[], datetime] = datetime.now, username: Optional[str] = None,
            known: Optional[Set[int]] = None) -> str:
    account = check_password(store, password, client, limiter, username=username, known=known)
    return _new_token(store, "signin", SIGN_IN_LIFETIME, account.id, clock)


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
