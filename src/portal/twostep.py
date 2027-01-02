"""
Two-step sign-in for staff (spec 024, Story 5): a six-digit code from an authenticator app after the password.

- Codes follow RFC 6238: HMAC-SHA-1, 30-second steps, six digits. The step before and the step after are
  accepted, since phones and servers disagree by a few seconds, and a step is never accepted twice for one
  account, so a code seen over a shoulder cannot be used again.
- The key is kept encrypted (Fernet), with a key derived from the server key, which lives outside the database
  (`data/portal.key` or the environment). Someone with a copy of the database alone cannot make codes.
- Ten recovery codes, each good once, are kept only as keyed hashes.

Nothing here knows about web frameworks. `cryptography` and `segno` are imported where they are used, so an
installation that never turns two-step on never loads them.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import unicodedata
from datetime import datetime
from typing import List, Optional
from urllib.parse import quote

from src.ptlog.models import PortalError

STEP_SECONDS = 30
DIGITS = 6
WINDOW = 1                        # steps either side of now that are accepted
RECOVERY_CODES = 10
RECOVERY_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"        # as access codes: no I, L, O, U
ISSUER = "Limber"


class TwoStepError(PortalError):
    pass


# ----------------------------------------------------------------------------- codes (RFC 6238)

def new_secret() -> str:
    """A 160-bit key as 32 base32 characters, the form every authenticator app takes."""
    return base64.b32encode(secrets.token_bytes(20)).decode()


def _key_bytes(secret: str) -> bytes:
    text = "".join((secret or "").split()).upper()
    try:
        return base64.b32decode(text + "=" * (-len(text) % 8))
    except (ValueError, TypeError):
        raise TwoStepError("That key is not valid.")


def code_at(secret: str, step: int) -> str:
    digest = hmac.new(_key_bytes(secret), struct.pack(">Q", int(step)), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    number = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(number % 10 ** DIGITS).zfill(DIGITS)


def step_of(now: datetime) -> int:
    return int(now.timestamp()) // STEP_SECONDS


def clean_code(code) -> str:
    """The digits typed, as 0 to 9 whatever keyboard typed them (full-width, Arabic-Indic and the like). Anything
    else is dropped, a superscript included."""
    if not isinstance(code, str):
        return ""
    return "".join(str(unicodedata.decimal(ch)) for ch in code if ch.isdecimal())


def matching_step(secret: str, code, now: datetime, last_step: Optional[int] = None) -> Optional[int]:
    """The time step this code belongs to, or None. A step at or before `last_step` has been used already."""
    typed = clean_code(code)
    if len(typed) != DIGITS:
        return None
    current = step_of(now)
    for step in range(current - WINDOW, current + WINDOW + 1):
        if last_step is not None and step <= last_step:
            continue
        if hmac.compare_digest(code_at(secret, step), typed):
            return step
    return None


# ----------------------------------------------------------------------------- the key at rest

def _fernet(server_key: bytes):
    from cryptography.fernet import Fernet
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    derived = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=b"limber two-step key v1").derive(server_key)
    return Fernet(base64.urlsafe_b64encode(derived))


def seal(server_key: bytes, secret: str) -> str:
    return _fernet(server_key).encrypt(secret.encode()).decode()


def unseal(server_key: bytes, sealed: str) -> str:
    from cryptography.fernet import InvalidToken
    try:
        return _fernet(server_key).decrypt(sealed.encode()).decode()
    except (InvalidToken, ValueError, AttributeError):
        raise TwoStepError("The two-step key could not be read with this installation's server key. "
                           "An admin can reset two-step sign-in for the account.")


PENDING_SECONDS = 15 * 60         # how long a key that is being set up stays good


def seal_pending(server_key: bytes, secret: str, session: str, now: datetime) -> str:
    """A key that is still being set up, sealed together with the sign-in that began it. Fernet stamps the time."""
    return _fernet(server_key).encrypt_at_time(f"{secret}\n{session}".encode(), int(now.timestamp())).decode()


def unseal_pending(server_key: bytes, sealed: Optional[str], session: str, now: datetime) -> Optional[str]:
    """The key being set up, if this same sign-in began it less than fifteen minutes ago. Otherwise None: a key
    shown to another sign-in, or left on a screen, must never become the one that is confirmed."""
    from cryptography.fernet import InvalidToken
    if not sealed or not session:
        return None
    try:
        plain = _fernet(server_key).decrypt_at_time(sealed.encode(), ttl=PENDING_SECONDS,
                                                   current_time=int(now.timestamp())).decode()
    except (InvalidToken, ValueError, AttributeError):
        return None
    secret, _, bound = plain.partition("\n")
    return secret if bound and hmac.compare_digest(bound.encode(), session.encode()) else None


# ----------------------------------------------------------------------------- recovery codes

def new_recovery_codes(count: int = RECOVERY_CODES) -> List[str]:
    """Ten characters each (50 bits), shown as XXXXX-XXXXX."""
    codes = []
    for _ in range(count):
        raw = "".join(secrets.choice(RECOVERY_ALPHABET) for _ in range(10))
        codes.append(raw[:5] + "-" + raw[5:])
    return codes


def clean_recovery(code) -> str:
    text = "".join(ch for ch in code.upper() if ch.isalnum()) if isinstance(code, str) else ""
    return text.replace("O", "0").replace("I", "1").replace("L", "1")


def recovery_hash(server_key: bytes, code: str) -> str:
    return hmac.new(server_key, b"recovery:" + clean_recovery(code).encode(), hashlib.sha256).hexdigest()


def looks_like_recovery(code) -> bool:
    text = clean_recovery(code)
    return len(text) == 10 and all(ch in RECOVERY_ALPHABET for ch in text)


# ----------------------------------------------------------------------------- setting up

def setup_uri(secret: str, username: str, issuer: str = ISSUER) -> str:
    """What the QR code holds: the standard otpauth address an authenticator app reads."""
    label = quote(f"{issuer}:{username}")
    return f"otpauth://totp/{label}?secret={secret}&issuer={quote(issuer)}&algorithm=SHA1&digits={DIGITS}&period={STEP_SECONDS}"


def qr(text: str):
    """The QR code itself (a segno object), with room for a quarter of it to be misread."""
    import segno
    return segno.make(text, error="m")


def qr_data_url(text: str) -> str:
    """The QR code as an image address the page can show as it is (no markup is built from it)."""
    import io
    out = io.BytesIO()
    qr(text).save(out, kind="svg", scale=5, border=4, dark="#000000", light="#ffffff",
                  xmldecl=False, nl=False)                            # black on white with a full quiet zone
    return "data:image/svg+xml;base64," + base64.b64encode(out.getvalue()).decode()


def spaced(secret: str) -> str:
    """The key in groups of four, for typing by hand."""
    return " ".join(secret[i:i + 4] for i in range(0, len(secret), 4))
