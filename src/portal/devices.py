"""
Known devices (spec 024, FR-002): a cookie that says which accounts have signed in from this browser before.

A username-wide limit on failed sign-ins stops guessing from many addresses, but on its own it lets anyone lock a
colleague out by guessing badly on purpose. So that limit, and the one for a whole address, skip a device the
account has already signed in from: it is held back only by its own wrong passwords.

The cookie holds account numbers and when each stops counting, signed with the server key. No name, no username,
nothing about the person. A forged, altered or expired cookie counts as no cookie. It grants nothing by itself:
the password is still needed.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from datetime import datetime, timedelta
from typing import Optional, Set

COOKIE = "limber_known"
LIFETIME = timedelta(days=90)
MAX_ACCOUNTS = 8                  # a shared clinic computer: the eight accounts that signed in most recently
MAX_LENGTH = 600


def _sign(key: bytes, payload: str) -> str:
    return hmac.new(key, b"known-device:" + payload.encode(), hashlib.sha256).hexdigest()


def _read(key: bytes, value, now: datetime) -> dict:
    """{account id: expiry as a timestamp} from a cookie that is intact and ours; empty otherwise."""
    if not isinstance(value, str) or not value or len(value) > MAX_LENGTH or value.count(".") != 1:
        return {}
    payload, signature = value.split(".")
    if not hmac.compare_digest(signature, _sign(key, payload)):
        return {}
    try:
        pairs = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        entries = {int(account): float(expires) for account, expires in pairs}
    except (ValueError, TypeError):
        return {}
    return {account: expires for account, expires in entries.items() if expires > now.timestamp()}


def known(key: bytes, value, now: datetime) -> Set[int]:
    """The accounts that have signed in from the browser that sent this cookie."""
    return set(_read(key, value, now))


def remember(key: bytes, value, account_id: int, now: datetime) -> str:
    """The cookie to send back after `account_id` signed in: what was there and still counts, plus this one."""
    entries = _read(key, value, now)
    entries[int(account_id)] = (now + LIFETIME).timestamp()
    newest = sorted(entries.items(), key=lambda item: item[1], reverse=True)[:MAX_ACCOUNTS]
    payload = base64.urlsafe_b64encode(json.dumps([[a, int(e)] for a, e in newest]).encode()).decode().rstrip("=")
    return payload + "." + _sign(key, payload)


def max_age() -> int:
    return int(LIFETIME.total_seconds())
