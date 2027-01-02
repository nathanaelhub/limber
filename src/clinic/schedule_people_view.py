"""The Schedule and People pages (feature 019 slice 4), from the design export. Forms are posted by forms.js."""

from __future__ import annotations

from datetime import datetime
from html import escape
from typing import List

from src.clinic import people as people_rules, shell
from src.clinic.patients_view import check, field, form, proposal, section, select
from src.ptlog.models import Account


def _e(text) -> str:
    return escape(str(text if text is not None else ""))


def _when(v: dict) -> str:
    return datetime.fromisoformat(v["starts_local"]).strftime("%a %-d %b, %H:%M")


def _who(v: dict) -> str:
    return (f'<a class="code" href="/therapist/patients/{_e(v["patient_id"])}">{_e(v["patient_id"])}</a>'
            + (f' · {_e(v["plan"])}' if v["plan"] else ""))


def schedule(groups: dict, zone: str) -> str:
    out = ['<div class="page-head"><div class="stack tight"><h1>Schedule</h1>'
           f'<p class="dim">Visits for your patients, in clinic time ({_e(zone)}). Add a visit on a patient\'s page.'
           '</p></div></div>']
    if groups["requests"]:
        cards = []
        for v in groups["requests"]:
            base = f"/api/patients/{v['patient_id']}/visits/{v['id']}"
            note = f'<blockquote class="bubble self-start">“{_e(v["request_note"])}”</blockquote>' if v["request_note"] else ""
            cards.append(f'<div class="card stack resched"><p>{_who(v)}</p><p class="dim">Booked {_e(_when(v))}, '
                         f'{v["minutes"]} minutes · asks to move it</p>{proposal(v["patient_id"], v)}{note}'
                         '<div class="rowflex top-row">'
                         + form(f"{base}/move", '<div class="rowflex">' + field("Day", "date", v["date"], "date", cls="w-day")
                                + field("Time", "time", v["time"], "time", cls="w-time") + "</div>", "Offer another time" if v.get("requested_label") else "Offer this time")
                         + form(f"{base}/decline", field("Note to the patient (optional)", "note", "",
                                                        extra=' maxlength="300"'), f"Keep {_when(v)}", quiet=True)
                         + "</div></div>")
        out.append(section("Reschedule requests", "".join(cards),
                           f'<span class="count">{len(groups["requests"])}</span>'))

    def rows(visits: List[dict], past: bool) -> str:
        items = []
        for v in visits:
            state = ("Cancelled" if v["state"] == "cancelled" else "Past") if past else (
                "Reschedule asked" if v["reschedule_requested"] else "")
            when = (f'<span class="strike num w-when">{_e(_when(v))}</span>' if v["state"] == "cancelled"
                    else f'<span class="strong num w-when">{_e(_when(v))}</span>')
            items.append(f'<li>{when}<div class="stack tight grow-col"><span>{_who(v)}</span><span class="small dim">'
                         f'{v["minutes"]} minutes' + (f' · {_e(v["note"])}' if v["note"] else "") + '</span></div>'
                         + (f'<span class="tag ghost">{state}</span>' if state else "") + "</li>")
        return f'<ul class="lines">{"".join(items)}</ul>'

    out.append(section("Upcoming", rows(groups["upcoming"], False) if groups["upcoming"] else
                       '<p class="dim">No upcoming visits. Add one on a patient\'s page, under Overview.</p>'))
    if groups["rest"]:
        out.append(f'<details class="edit"><summary class="btn quiet small">Past and cancelled ({len(groups["rest"])})'
                   f'</summary>{rows(groups["rest"], True)}</details>')
    return "".join(out)


def people(me: Account, staff: List[dict], patients: List[dict], invites: List[dict], therapists: List[Account],
           patient_ids: List[tuple], now: datetime, archived: List[dict] = (),
           two_step_required: bool = False, two_step_available: bool = True) -> str:
    waiting = len(invites)
    head = ('<div class="page-head"><div class="stack tight"><h1>People</h1>'
            f'<p class="dim">{len(staff)} staff account{"s" if len(staff) != 1 else ""} · {waiting} invite'
            f'{"s" if waiting != 1 else ""} waiting</p></div>'
            '<a class="btn quiet small sp" href="/therapist/people/history">History</a></div>')
    rows = []
    for s in staff:
        status = ('<span class="tag teal">Active</span>' if s["status"] == "active"
                  else '<span class="tag ghost">Disabled</span>')
        if s["you"]:
            action = '<span class="small dim">You can\'t disable yourself</span>'
        else:
            flip = "disabled" if s["status"] == "active" else "active"
            action = form(f"/api/people/accounts/{s['id']}/status", f'<input type="hidden" name="status" value="{flip}">',
                          "Disable" if flip == "disabled" else "Re-enable", cls="inline-form", quiet=True,
                          confirm=("Disable this account? It can't sign in until re-enabled. Its records stay."
                                   if flip == "disabled" else ""))
        # Two-step sign-in (spec 024, Story 5): whether it is on, and a reset for a lost phone.
        if not s.get("two_step"):
            second = '<span class="small dim">Off</span>'
        elif s["you"]:
            second = '<span class="tag teal">On</span>'
        else:
            second = ('<span class="tag teal">On</span> '
                      + form(f"/api/people/accounts/{s['id']}/two-step/reset", "", "Reset", cls="inline-form", quiet=True,
                             confirm=f"Reset two-step sign-in for {s['name']}? They are signed out, sign in with their "
                                     "password alone, and set it up again. Use this when their phone is lost."))
        rows.append(f'<tr><td class="strong">{_e(s["name"])}' + (' <span class="tag ghost">You</span>' if s["you"] else "")
                    + f'</td><td>{_e(s["username"])}</td><td>{_e(s["role"])}</td><td>{status}</td>'
                    f'<td>{second}</td>'
                    f'<td class="r">{s["patients"] if s["patients"] is not None else "None"}</td><td>{action}</td></tr>')
    rule = form("/api/people/two-step-required",
                check("Require two-step sign-in for all staff", "required", two_step_required)
                + '<p class="hint">When this is on, a staff member who has not set it up is taken to set it up the '
                'next time they open a page, before anything else. Patients are not affected.</p>', "Save", quiet=True,
                confirm="" if two_step_required else "Require two-step sign-in? Every staff member without it, you "
                                                     "included, sets it up at their next page.")
    staff_html = ('<div class="scroll" tabindex="0" role="region" aria-label="Table, scrolls sideways when wide"><table class="table"><thead><tr><th scope="col">Name</th><th scope="col">Username'
                  '</th><th scope="col">Role</th><th scope="col">Status</th><th scope="col">Two-step sign-in</th>'
                  '<th scope="col" class="r">Patients</th>'
                  '<th scope="col"><span class="vh">Actions</span></th></tr></thead><tbody>' + "".join(rows)
                  + '</tbody></table></div><p class="hint">A disabled account can\'t sign in. Its records stay. '
                  'Its patients need a therapist: move them below.</p>' + (rule if two_step_available else ""))
    tlist = [(t.id, t.display_name or t.username) for t in therapists]
    invite = form("/api/people/invite",
                  '<div class="rowflex">' + select("Role", "role", [("therapist", "Therapist"), ("patient", "Patient"),
                                                                    ("admin", "Admin")], cls="w-day")
                  + select("Patient's therapist (for a patient)", "therapist_id", tlist, cls="w-wide")
                  + field("Patient code (for a patient)", "patient_id", "", extra=' maxlength="32" placeholder="P-031"',
                          cls="w-day") + "</div>"
                  + check("Also an admin (for a therapist)", "make_admin", False),
                  "Create invite link", result=True)
    inv_items = "".join(
        f'<li><div class="stack tight grow-col"><span class="strong">{_e(i["role"].capitalize())}'
        + (f' {_e(i["patient_id"])}, with {_e(i["therapist"])}' if i["patient_id"] else "")
        + f'</span><span class="small dim">Not used · {_e(people_rules.expires_words(i["expires"], now))}</span></div>'
        + form(f"/api/people/invites/{i['id']}/revoke", "", "Revoke", cls="inline-form", quiet=True,
               confirm="Revoke this invite? The link stops working.") + "</li>" for i in invites)
    invites_html = (f'<ul class="lines">{inv_items}</ul>' if inv_items else '<p class="dim">No invites waiting.</p>') + (
        '<details class="edit"><summary class="btn quiet small">Invite someone</summary>' + invite
        + '<p class="hint">The link is shown once, works once and lasts 7 days. Limber does not send it anywhere.</p>'
        + "</details>")
    pat_rows = "".join(f'<tr><td class="code">{_e(p["patient_id"])}</td><td>{_e(p["username"])}</td>'
                       f'<td>{_e(p["therapist"] or "nobody")}</td><td>{_e(p["status"].capitalize())}</td></tr>'
                       for p in patients)
    pat_html = ('<div class="scroll" tabindex="0" role="region" aria-label="Table, scrolls sideways when wide"><table class="table"><thead><tr><th scope="col">Patient</th><th scope="col">Username'
                '</th><th scope="col">Therapist</th><th scope="col">Status</th></tr></thead><tbody>' + pat_rows
                + '</tbody></table></div>') if patients else '<p class="dim">No patient has a username yet.</p>'
    move = ""
    if patient_ids and tlist:
        move = section("Move a patient to another therapist",
                       '<p class="small dim">The new therapist sees the patient\'s whole history; the old one no longer '
                       'sees any of it.</p>' + form("/api/people/reassign", '<div class="rowflex">'
                       + select("Patient", "patient_id", [(pid, f"{pid} (now {who})") for pid, who in patient_ids],
                                cls="w-wide") + select("To therapist", "therapist_id", tlist, cls="w-wide") + "</div>",
                       "Move patient", confirm="Move this patient? Only the new therapist will see them."))
    gone = ""
    if archived:                                          # spec 024, Story 4: restore, or erase for good
        rows_html = "".join(
            f'<tr><td class="strong">{_e(a["id"])}</td><td class="num">{_e(a["when"])}</td><td>{_e(a["by"])}</td>'
            f'<td>{_e(a["therapist"])}</td><td><div class="rowflex">'
            + form(f'/api/people/patients/{a["id"]}/restore', "", "Restore", cls="inline-form", quiet=True,
                   confirm=f'Restore {a["id"]}? They go back to {a["therapist"]} with every record. They will need a '
                           'new access code.')
            + '<details class="edit"><summary class="btn quiet small">Erase</summary>'
            + form(f'/api/people/patients/{a["id"]}/erase',
                   field(f'Type {a["id"]} to confirm', "confirm", "", extra=' autocomplete="off"'),
                   f'Erase {a["id"]} for good', cls="stack danger-zone", result=True,
                   confirm=f'Erase {a["id"]}? Their sessions, messages, files and logs are removed for good. '
                           'This cannot be undone.')
            + '</details></div></td></tr>' for a in archived)
        gone = section("Archived patients",
                       '<p class="small dim">Archived patients are hidden from everyone and nothing of theirs has been '
                       'removed. Restore puts a patient back as they were. Erase removes their sessions, messages, '
                       'files and logs for good, and keeps the record of who opened them. The patient code is never '
                       'used again. Nothing is erased unless you do it here.</p>'
                       '<div class="scroll" tabindex="0" role="region" aria-label="Table, scrolls sideways when wide">'
                       '<table class="table"><thead><tr><th scope="col">Patient</th><th scope="col">Archived</th>'
                       '<th scope="col">By</th><th scope="col">Therapist</th><th scope="col"><span class="vh">Actions'
                       f'</span></th></tr></thead><tbody>{rows_html}</tbody></table></div>')
    return (head + section("Staff", staff_html) + section("Invites waiting", invites_html)
            + section("Patients with a username", pat_html) + move + gone)


def history(data: dict) -> str:
    """People → History (021 N4): who did what, newest first, 200 rows at a time. No clinical field."""
    opts = "".join(f'<option value="{k}"{" selected" if k == data["kind"] else ""}>{_e(label)}</option>'
                   for k, label in people_rules.KINDS)
    head = ('<div class="page-head"><div class="stack tight"><h1>History</h1><p class="dim">Account changes and staff '
            'sign-ins, newest first. Choose Record access to see which staff member opened which patient\'s record. '
            'Patients appear by code only; their own sign-ins are on their page.</p></div>'
            '<a class="btn quiet small sp" href="/therapist/people">Back to People</a></div>')
    filt = ('<form class="rowflex top-row" method="get" action="/therapist/people/history"><label class="field w-wide">'
            f'<span>Show</span><select class="input" name="kind" data-submit-on-change>{opts}</select></label>'
            '<button class="btn quiet small" type="submit">Show</button></form>')
    if data["rows"]:
        body = "".join(f'<tr><td class="num">{_e(r["when"])}</td><td>{_e(r["kind"])}</td><td>{_e(r["what"])}</td>'
                       f'<td>{_e(r["who"])}</td><td>{_e(r["subject"])}</td></tr>' for r in data["rows"])
        table = ('<div class="scroll" tabindex="0" role="region" aria-label="Table, scrolls sideways when wide">'
                 '<table class="table"><thead><tr><th scope="col">When</th><th scope="col">Kind</th><th scope="col">'
                 'What happened</th><th scope="col">Who</th><th scope="col">To whom or what</th></tr></thead>'
                 f'<tbody>{body}</tbody></table></div>')
    else:
        table = '<p class="dim">Nothing recorded yet.</p>'
    more = (f'<a class="btn quiet small" href="/therapist/people/history?kind={data["kind"]}&amp;page={data["page"] + 1}">'
            'Show older</a>' if data["older"] else "")
    newer = (f'<a class="btn quiet small" href="/therapist/people/history?kind={data["kind"]}&amp;page={data["page"] - 1}">'
             'Show newer</a>' if data["page"] else "")
    return head + filt + table + (f'<div class="rowflex">{newer}{more}</div>' if more or newer else "")


def page(account: Account, classes: str, active: str, title: str, content: str) -> str:
    body = shell.top_bar(account, active) + f'<main class="page wide" id="main">{content}</main>'
    return shell.document(title, body, classes, scripts=("clinic.js", "forms.js"))
