"""
The pseudonymised record extract sent to the AI processor (feature 018, FR-006).

It is built only from the clinical record under the pseudonymous patient ID: the plan titles, the program,
and the last days of sessions, check-ins, questionnaire scores, messages, and host transcripts. It never
reads the accounts tables, the patient's label or notes, or a plan's diagnosis, so no name, username, or
account field can reach a request. Every record carries an ID (`S-`, `E-`, `M-`, `T-`) that a summary must
cite for each claim.

Free text that trips the privacy check is left out (issue #130, `src/assist/screen.py`): a message, a transcript, a
note or a plan title that looks identifying is replaced by a placeholder. The record keeps its ID, date and scores,
and its ID is listed in `Extract.left_out` so the therapist can be told.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Set

from src.assist import screen
from src.ptlog import programs
from src.ptlog.store import SessionStore

WINDOW_DAYS = 7
CONVERSATION_TAIL = 20


@dataclass
class Extract:
    data: Dict[str, Any]
    ids: Set[str] = field(default_factory=set)
    left_out: List[str] = field(default_factory=list)     # IDs of records whose text was left out, in order

    @property
    def empty(self) -> bool:
        return not self.data["records"]


def _num(value):
    """3.0 reads as 3: whole-number scores are sent without a decimal point."""
    return int(value) if isinstance(value, float) and value.is_integer() else value


def _since(store: SessionStore, days: int) -> str:
    return (datetime.fromisoformat(store._now()) - timedelta(days=days)).isoformat()


def _program(store: SessionStore, patient_id: str) -> Optional[Dict[str, Any]]:
    a = store.active_assignment(patient_id)
    if a is None:
        return None
    from src.ptlog import prescription
    out = {"name": screen.safe(a.program_name)[0], "sessions_per_week": a.sessions_per_week,
           "exercises": [programs.exercise_name(k) for k in a.exercise_keys]}
    # The dose the therapist set (021 N1, FR-005), so a draft never contradicts it. A note saved after the privacy
    # warning is not sent; the dose is.
    prescribed = [{"exercise": programs.exercise_name(k), "dose": prescription.dose(d),
                   **({"note": d["note"]} if d.get("note") and not screen.identifying(d["note"]) else {})}
                  for k, d in ((k, a.exercise_details.get(k) or {}) for k in a.exercise_keys) if d]
    if prescribed:
        out["prescription"] = prescribed
    return out


def _next_visit(store: SessionStore, patient_id: str) -> Optional[Dict[str, Any]]:
    """The patient's next booked visit, in clinic time, so a draft never guesses it from an old message (019 Q4).
    The visit's notes are left out: the therapist's note and the patient's request are free text and may identify."""
    from src.portal import plans as ptplans
    upcoming = [v for v in ptplans.appointments_view(store, patient_id) if v["state"] == "upcoming"]
    if not upcoming:
        return None
    v = min(upcoming, key=lambda a: a["starts_local"])
    plan = store.plan_get(v["plan_id"]) if v["plan_id"] is not None else None
    return {"date": v["date"], "day": datetime.fromisoformat(v["starts_local"]).strftime("%A"), "time": v["time"],
            "minutes": v["minutes"], "plan": screen.safe(plan.title)[0] if plan else None,
            "reschedule_requested": bool(v["reschedule_requested"])}


def _text(rec: Dict[str, Any], key: str, text: str, left_out: List[str]) -> None:
    """Put free text on a record, or the placeholder when it looks identifying (and note the record's ID)."""
    rec[key], hidden = screen.safe(text)
    if hidden and rec["id"] not in left_out:
        left_out.append(rec["id"])


def _sessions(store: SessionStore, patient_id: str, since: str, left_out: List[str]) -> List[Dict[str, Any]]:
    from src.portal import diary
    out = []
    for row in reversed(store.list_sessions(patient_id)):
        if row.start_time < since or row.status == "running":
            continue
        if row.source == "diary":
            s = store.load_session(row.id)
            note = diary.note_of(s)["note"]
            rec = {"id": f"S-{row.id}", "type": "self_reported_session", "at": row.start_time[:16],
                   "what": diary.summary(s)}
            if note:
                _text(rec, "note", note, left_out)
            out.append(rec)
        else:
            out.append({"id": f"S-{row.id}", "type": "session", "at": row.start_time[:16], "where": row.origin,
                        "exercises": row.exercises, "reps": row.total_reps,
                        "avg_form_score": None if row.avg_form_score is None else round(row.avg_form_score)})
    return out


def _entries(store: SessionStore, patient_id: str, since: str, left_out: List[str]) -> List[Dict[str, Any]]:
    out = []
    for e in store.entries(patient_id):
        if e.recorded_at < since:
            continue
        rec: Dict[str, Any] = {"id": f"E-{e.id}", "type": e.kind, "at": e.recorded_at[:16]}
        if e.kind == "checkin":
            rec["pain_0_to_10"] = _num(e.score)
            if e.phase in ("before", "after"):
                rec["when"] = f"{e.phase} a session"
        elif e.kind == "questionnaire":
            rec["questionnaire"] = e.payload.get("name") or e.payload.get("instrument")
            rec["total"] = _num(e.score)
        elif e.score is not None:
            rec["score"] = _num(e.score)
        note = "" if e.note_removed else (e.payload.get("note") or "")
        if note:
            _text(rec, "note", note, left_out)
        out.append(rec)
    return out


def _messages(store: SessionStore, patient_id: str, since: Optional[str], plan_id: Optional[int],
              titles: Dict[int, str], left_out: List[str]) -> List[Dict[str, Any]]:
    thread = store.message_thread(patient_id, plan_id=plan_id)
    if since is not None:
        thread = [m for m in thread if m.sent_at >= since]
    else:
        thread = thread[-CONVERSATION_TAIL:]
    out = []
    for m in thread:
        if m.removed:
            continue
        rec: Dict[str, Any] = {"id": f"M-{m.id}", "type": "message", "from": m.sender, "at": m.sent_at[:16],
                               "plan": titles.get(m.plan_id, "")}
        if m.body:
            _text(rec, "text", m.body, left_out)
        if m.media_id:
            rec["voice_note"] = "the patient sent a recording; the therapist has it, but it is not included here"
        live = [a for a in m.attachments if a.deleted_at is None]
        if live:
            photos = sum(1 for a in live if a.kind == "photo")
            rec["attached"] = (f"{photos} photo" + ("s" if photos != 1 else "")) if photos else "a PDF"
        out.append(rec)
        if m.media_id:
            t = store.transcription_for(m.media_id)
            if t is not None and t.state == "done" and t.text and not t.removed:
                heard = {"id": f"T-{t.id}", "type": "voice_note_transcript", "at": m.sent_at[:16], "from": m.sender}
                if screen.identifying(t.text) and not m.body and rec["id"] not in left_out:
                    left_out.append(rec["id"])          # a voice note with nothing written: none of it can be read
                _text(heard, "text", t.text, left_out)
                out.append(heard)
    return out


def _titles(plans) -> Dict[int, str]:
    """Plan titles are the therapist's free text, with no check when they are written, so they are screened here."""
    return {p.id: screen.safe(p.title)[0] for p in plans}


def build(store: SessionStore, patient_id: str, days: int = WINDOW_DAYS) -> Extract:
    """For the weekly summary: every plan's records of the last `days` days."""
    since = _since(store, days)
    plans = store.plans(patient_id)
    titles = _titles(plans)
    left_out: List[str] = []
    records = _sessions(store, patient_id, since, left_out) + _entries(store, patient_id, since, left_out) + \
        _messages(store, patient_id, since, None, titles, left_out)
    records.sort(key=lambda r: (r["at"], r["id"]))
    data = {
        "patient": patient_id,
        "window": {"from": since[:10], "to": store._now()[:10]},
        "plans": [{"title": titles[p.id], "status": p.status, "started": p.start_date} for p in plans
                  if p.status != "archived"],
        "program": _program(store, patient_id),
        "next_visit": _next_visit(store, patient_id),
        "records": records,
    }
    return Extract(data, {r["id"] for r in records}, left_out)


def build_for_reply(store: SessionStore, patient_id: str, plan_id: Optional[int], days: int = WINDOW_DAYS) -> Extract:
    """For a draft reply: the plan's recent conversation plus the week's logs for context."""
    since = _since(store, days)
    plans = store.plans(patient_id)
    titles = _titles(plans)
    left_out: List[str] = []
    plan = next((p for p in plans if p.id == plan_id), None) or store.current_plan(patient_id)
    conversation = _messages(store, patient_id, None, plan.id if plan else None, titles, left_out)
    logs = _sessions(store, patient_id, since, left_out) + _entries(store, patient_id, since, left_out)
    logs.sort(key=lambda r: (r["at"], r["id"]))
    data = {
        "patient": patient_id,
        # The day the therapist will send the reply, so the model can date records (issue #25).
        "today": datetime.fromisoformat(store._now()).strftime("%Y-%m-%d (%A)"),
        "plan": screen.safe(plan.title)[0] if plan else None,
        "program": _program(store, patient_id),
        "next_visit": _next_visit(store, patient_id),
        "recent_logs": logs,
        "records": conversation,
    }
    return Extract(data, {r["id"] for r in conversation + logs}, left_out)
