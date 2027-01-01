"""
What never reaches the AI processor: free text that looks like it identifies someone (feature 018, FR-006; issue #130).

Limber warns before it saves text that looks identifying, and the writer may send it anyway, so the clinic's record
can hold such text. A request to the processor must not. Every piece of free text passes through `safe` on its way
into a request: text that trips the check is replaced whole by a placeholder, never trimmed, because one detail the
check found suggests others it cannot see.

The check is the one patients and therapists already meet (`src.portal.messages.check_text`): a full name (two
capitalised words in a row), a phone number, an email address, a date, or a long number. Before checking, words the
record itself supplies or that everyone writes are set aside, since they are capitalised like names: the catalogue's
exercise and program names, the weekdays, and the months that are not also common given names.

Its limit is the check's own: a first name on its own is not found.
"""

from __future__ import annotations

import re
from typing import List, Optional, Tuple

from src.portal import messages
from src.ptlog import programs

PLACEHOLDER = "[left out: may identify the patient]"

WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
# April, May, June and August are also given names, so "April Jones" must still be found.
MONTHS = ("January", "February", "March", "July", "September", "October", "November", "December")

_known: Optional[re.Pattern] = None


def _pattern() -> re.Pattern:
    """One pattern for every phrase that is set aside, longest first so a whole exercise name is taken at once."""
    global _known
    if _known is None:
        catalog = programs.load_catalog()
        phrases = {e["display_name"] for e in catalog.exercises.values()} | {p.name for p in catalog.programs.values()}
        words = set(WEEKDAYS) | set(MONTHS)
        for phrase in phrases:                          # "Push-Up (Right Arm)" also as "Push-Up" and "Right Arm"
            words.update(part.strip() for part in re.split(r"[()]", phrase) if part.strip())
        ordered = sorted(phrases | words, key=len, reverse=True)
        _known = re.compile("|".join(r"(?<![A-Za-z])" + re.escape(p) + r"(?![A-Za-z])" for p in ordered))
    return _known


def identifying(text: Optional[str]) -> List[str]:
    """Which kinds of identifying detail the text appears to hold (empty when none)."""
    if not text:
        return []
    return messages.check_text(_pattern().sub(lambda m: m.group(0).lower(), text))


def safe(text: Optional[str]) -> Tuple[str, bool]:
    """(the text, or the placeholder; whether it was left out)."""
    if identifying(text):
        return PLACEHOLDER, True
    return text or "", False
