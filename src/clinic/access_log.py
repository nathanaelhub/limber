"""
Who opened what (spec 024, Story 3): the table that says, for every clinic route, what opening it discloses.

`ROUTES` lists every route the clinic app registers, by method and path. A route is about one patient (`P`), about
the caseload as a list (`C`), or about neither (`None`). The app refuses to start when a route it registers is
missing here, so a new page cannot ship without someone deciding which it is.

A row in `record_views` holds the time, the staff account, the patient code, the area, and how: view, change,
export or live. Nothing clinical. Rows have no foreign keys: they outlive the account and the patient, and no
function here changes or removes one.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from src.ptlog.privacy import ID_RE
from src.ptlog.store import SessionStore

PATIENT, CASELOAD = "patient", "caseload"
HOWS = ("view", "change", "export", "live")
REPEAT_AFTER = timedelta(seconds=60)      # the same view by the same person is written once a minute at most


@dataclass(frozen=True)
class Opens:
    kind: str              # patient | caseload
    area: str              # what the person sees named in the history: "Overview", "Session log"
    how: str = ""          # "" means view for a GET and change for anything else
    who: str = "path"      # where the patient code is: the path, a session number in the path, or the body


def P(area: str, how: str = "", who: str = "path") -> Opens:
    return Opens(PATIENT, area, how, who)


def C(area: str, how: str = "") -> Opens:
    return Opens(CASELOAD, area, how)


_INBOX, _PAT, _REVIEW = "/api/inbox/{patient_id}", "/api/patients/{patient_id}", "/api/review/{patient_id}"

ROUTES: Dict[str, Optional[Opens]] = {
    # ---- neither: signing in, one's own settings, staff accounts, clinic-wide settings, static files
    "GET /": None, "GET /signin": None, "POST /api/login": None, "POST /api/logout": None,
    "GET /signin/code": None, "POST /api/login/code": None,
    "GET /settings/two-step": None, "POST /api/me/two-step/confirm": None, "POST /api/me/two-step/off": None,
    "POST /api/me/two-step/recovery": None,
    "POST /api/people/accounts/{account_id:int}/two-step/reset": None, "POST /api/people/two-step-required": None,
    "GET /api/health": None, "GET /api/me": None, "GET /api/me/preferences": None, "POST /api/me/preferences": None,
    "GET /settings": None, "GET /how-it-works": None, "GET /static": None, "GET /static/vendor": None,
    "GET /api/needs": None,                                   # a count, asked by the page itself
    "GET /patients/new": None,                                # an empty form
    "GET /people": None, "GET /people/history": None,
    "POST /api/people/invite": None, "POST /api/people/invites/{invite_id:int}/revoke": None,
    "POST /api/people/accounts/{account_id:int}/status": None,
    "POST /api/people/reassign": None,                        # already in the account history, with both parties
    "POST /api/tracker/thresholds": None, "POST /api/tracker/thresholds/restore": None,

    # ---- the caseload as a list
    "GET /dashboard": C("Dashboard"), "GET /inbox": C("Inbox"), "GET /patients": C("Patients"),
    "GET /schedule": C("Schedule"), "GET /sessions": C("Sessions"), "GET /logs": C("Observation logs"),
    "GET /review": C("Review"), "GET /tracker": C("Tracker"), "GET /tracker/{section}": C("Tracker"),
    "GET /tracker/export/roster.csv": C("Tracker roster", how="export"),
    "GET /video": C("Video analysis"), "GET /live": C("Live session"),

    # ---- one patient: pages
    "GET /patients/{patient_id}": P("Overview"), "GET /patients/{patient_id}/exercises": P("Exercises"),
    "GET /patients/{patient_id}/details": P("Details"), "GET /patients/{patient_id}/notes": P("Notes"),
    "GET /patients/{patient_id}/ai": P("AI settings"),
    "GET /inbox/{patient_id}": P("Conversation"),
    "GET /review/{patient_id}/report": P("Progress report"), "GET /review/{patient_id}/{section}": P("Review"),
    "GET /review/{patient_id}/export/{kind}": P("Review", how="export"),
    "GET /sessions/{session_id:int}": P("Session", who="session"),
    "GET /sessions/{session_id:int}/export/{fmt}": P("Session", how="export", who="session"),
    "GET /logs/{session_id:int}": P("Session log", who="session"),
    "GET /logs/{session_id:int}/reps.csv": P("Session log", how="export", who="session"),
    "GET /logs/{session_id:int}/log.json": P("Session log", how="export", who="session"),
    "GET /files/{patient_id}/attachments/{attachment_id}": P("Attached file"),
    "GET /files/{patient_id}/voice/{media_id}": P("Voice note"),
    "GET /files/{patient_id}/clips/{media_id}": P("Video clip"),

    # ---- one patient: the conversation
    f"POST {_INBOX}/read": P("Conversation", how="view"),     # opening the conversation marks it read
    f"POST {_INBOX}/reply": P("Conversation"), f"POST {_INBOX}/uploads": P("Conversation"),
    f"POST {_INBOX}/draft": P("Conversation, AI draft", how="view"),
    f"POST {_INBOX}/handled": P("Conversation"), f"POST {_INBOX}/messaging": P("Conversation"),
    f"POST {_INBOX}/messages/{{message_id:int}}/remove": P("Conversation"),
    f"POST {_INBOX}/visits/{{appointment_id:int}}/answer": P("Visits"),
    f"POST {_INBOX}/voice/{{media_id}}/heard": P("Voice note"),
    f"POST {_INBOX}/voice/{{media_id}}/delete": P("Voice note"),
    f"POST {_INBOX}/voice/{{media_id}}/text": P("Voice note"),

    # ---- one patient: the record
    "POST /api/patients": P("Registration", who="body"),
    f"POST {_PAT}/details": P("Details"), f"POST {_PAT}/archive": P("Archive"),
    "POST /api/people/patients/{patient_id}/restore": P("Restore"),        # an admin, on an archived patient
    "POST /api/people/patients/{patient_id}/erase": P("Erase"),
    f"POST {_PAT}/discharge": P("Discharge"), f"POST {_PAT}/reactivate": P("Discharge"),
    f"POST {_PAT}/access/issue": P("Access code"), f"POST {_PAT}/access/revoke": P("Access code"),
    f"POST {_PAT}/logging": P("Logging settings"), f"POST {_PAT}/notes": P("Notes"),
    f"POST {_PAT}/ai": P("AI settings"), f"POST {_PAT}/summary": P("Weekly summary, AI", how="view"),
    f"POST {_PAT}/plans": P("Plans of care"),
    f"POST {_PAT}/plans/{{plan_id:int}}/edit": P("Plans of care"),
    f"POST {_PAT}/plans/{{plan_id:int}}/complete": P("Plans of care"),
    f"POST {_PAT}/plans/{{plan_id:int}}/reopen": P("Plans of care"),
    f"POST {_PAT}/plans/{{plan_id:int}}/archive": P("Plans of care"),
    f"POST {_PAT}/program": P("Exercises"), f"POST {_PAT}/program/add": P("Exercises"),
    f"POST {_PAT}/program/remove": P("Exercises"), f"POST {_PAT}/program/exercise": P("Exercises"),
    f"POST {_PAT}/questionnaires": P("Questionnaires"),
    f"POST {_PAT}/questionnaires/{{assignment_id:int}}/end": P("Questionnaires"),
    f"POST {_PAT}/visits": P("Visits"),
    f"POST {_PAT}/visits/{{appointment_id:int}}/move": P("Visits"),
    f"POST {_PAT}/visits/{{appointment_id:int}}/decline": P("Visits"),
    f"POST {_PAT}/visits/{{appointment_id:int}}/cancel": P("Visits"),
    f"POST {_PAT}/visits/{{appointment_id:int}}/accept": P("Visits"),
    f"POST {_REVIEW}/goals": P("Review"), f"POST {_REVIEW}/thresholds": P("Review"),
    f"POST {_REVIEW}/thresholds/reset": P("Review"),
    f"POST {_REVIEW}/sessions/{{session_id:int}}/review": P("Review"),
    f"POST {_REVIEW}/checkins/{{entry_id:int}}/remove-note": P("Review"),
    f"POST {_REVIEW}/clips/{{media_id}}/reviewed": P("Video clip"),
    f"POST {_REVIEW}/clips/{{media_id}}/delete": P("Video clip"),
    "POST /api/video": P("Video analysis", who="body"), "POST /api/video/yolo": P("Video analysis", who="body"),

    # ---- one patient: a live session. The socket writes its own row when the session starts.
    "WS /ws/live": None,
}

LIVE = P("Live session", how="live", who="body")


def for_route(path: str, methods) -> Optional[Opens]:
    """What opening this route discloses. Raises KeyError for a route nobody has classified."""
    found = [ROUTES[f"{method} {path}"] for method in methods]          # KeyError: add the route to ROUTES
    return found[0]


def how_of(opens: Opens, method: str) -> str:
    return opens.how or ("view" if method == "GET" else "change")


def patient_of(store: SessionStore, opens: Opens, path_params: Dict[str, Any], body: Any) -> Optional[str]:
    """The patient code this request was about, or None when it cannot be told."""
    if opens.kind != PATIENT:
        return None
    if opens.who == "path":
        found = path_params.get("patient_id")
    elif opens.who == "session":
        row = store.conn.execute("SELECT patient_id FROM sessions WHERE id = ?",
                                 (path_params.get("session_id"),)).fetchone()
        found = row[0] if row else None
    else:
        found = body.get("patient_id") if isinstance(body, dict) else None
    found = found.strip() if isinstance(found, str) else None
    return found if found and ID_RE.match(found) else None


def record(store: SessionStore, account_id: int, opens: Opens, method: str, path_params: Dict[str, Any],
           body: Any = None) -> bool:
    """Write the row for a request that succeeded. A view repeated within a minute by the same person is not
    written again; changes, exports and live sessions always are. Returns whether a row was written."""
    how = how_of(opens, method)
    patient = patient_of(store, opens, path_params, body)
    if opens.kind == PATIENT and patient is None:
        return False
    now = store.clock()
    if how == "view":
        last = store.record_view_last(account_id, patient, opens.area, how)
        if last is not None and now - datetime.fromisoformat(last) < REPEAT_AFTER:
            return False
    store.record_view_add(account_id, patient, opens.area, how)
    return True


# ----------------------------------------------------------------------------- reading

_VERBS = {"view": "Opened", "change": "Changed", "export": "Exported", "live": "Ran a"}
# Actions that read badly as "Changed <area>".
_SAID = {("change", "Archive"): "Archived the patient", ("change", "Restore"): "Restored the patient",
         ("change", "Erase"): "Erased the patient's records", ("change", "Registration"): "Registered the patient",
         ("change", "Discharge"): "Discharged or reactivated the patient",
         ("change", "Video analysis"): "Ran a video analysis", ("live", "Live session"): "Ran a live session"}


def what(row: dict) -> str:
    """"Opened Overview", "Changed Exercises", "Exported Session log", "Archived the patient"."""
    said = _SAID.get((row["how"], row["area"]))
    return said or f"{_VERBS.get(row['how'], row['how'])} {row['area']}"


def name_of(store: SessionStore, account_id) -> str:
    """The staff member's name as the clinic shows it. A patient's own account never appears here."""
    account = store.account_get(int(account_id)) if account_id is not None else None
    if account is None:
        return "a removed account"
    return account.display_name or account.username


def lines_for_patient(store: SessionStore, patient_id: str, limit: int = 50) -> List[tuple]:
    """(when, who, what) for the patient's own page, newest first."""
    return [(r["at"][:16].replace("T", " "), name_of(store, r["account_id"]), what(r))
            for r in store.record_views(patient_id=patient_id, limit=limit)]
