"""The clinic app's page frame (feature 019, T007): the design's top bar and menus around a page's content.

Pages are rendered on the server with the signed-in person's display classes already on the `.lb` root, so
Larger text and Higher contrast are right on the first paint. No inline style or script: the policy blocks both.
"""

from __future__ import annotations

from contextvars import ContextVar
from html import escape
from typing import Iterable, Optional

from src.clinic import nav
from src.ptlog.models import Account

STATIC = "/therapist/static"
PREFIX = "/therapist"

LOGO = ('<svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true"><path d="M5 19C5 11 9 5 19 5" '
        'fill="none" stroke="#0E6B64" stroke-width="3.5" stroke-linecap="round"/>'
        '<circle cx="5" cy="19" r="3" fill="#F2684A"/></svg>')
# How many items Needs you holds, for the top bar on every page (019 Q2). Set per request by the clinic app's route
# wrapper for therapists, so no page has to pass it along; None means no badge (admins, the sign-in page).
BADGE: ContextVar[Optional[int]] = ContextVar("limber_badge", default=None)
FIND = ('<form class="find-form" method="get" action="/therapist/patients" role="search"><label class="find">'
        '<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>'
        '</svg><span class="vh">Find a patient</span><input type="search" name="q" placeholder="Find a patient" '
        'autocomplete="off" maxlength="60"></label></form>')

CHECK = '<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="m5 12 5 5 9-10"/></svg>'


def _link(page: nav.Page, active: Optional[str]) -> str:
    current = ' aria-current="page"' if page.key == active else ""
    if page.key == "inbox" and BADGE.get() is not None:
        n = BADGE.get()
        count = f' <span class="count" data-count>{n}<span class="vh"> need you</span></span>' if n else ""
        return f'<a href="{page.href}"{current} data-badge>{escape(page.label)}{count}</a>'
    return f'<a href="{page.href}"{current}>{escape(page.label)}</a>'


def top_bar(account: Account, active: Optional[str] = None) -> str:
    main = "".join(_link(p, active) for p in nav.main_items(account))
    tools = nav.tools_items(account)
    tools_menu = ('<details class="drop"><summary>Tools</summary><div class="menu">'
                  + "".join(_link(p, active) for p in tools) + "</div></details>") if tools else ""
    me = "".join(_link(p, active) for p in nav.me_items(account))
    who = (f'<p class="who">Signed in as <b>{escape(account.display_name or account.username)}</b>'
           f' · {escape(nav.role_text(account))}</p>')
    return (f'<header class="top"><a class="brand" href="{nav.home(account)}">{LOGO}Limber</a>'
            f'<nav class="nav" aria-label="Main">{main}</nav>{FIND if account.role == "therapist" else ""}{tools_menu}'
            f'<details class="drop sp"><summary>Me</summary><div class="menu">{who}{me}'
            f'<button type="button" data-signout>Sign out</button></div></details></header>')


def _count_prefix() -> str:
    n = BADGE.get()
    return f"({n}) " if n else ""


def document(title: str, body: str, classes: str = "", scripts: Iterable[str] = ("clinic.js",)) -> str:
    tags = "".join(f'<script src="{STATIC}/{escape(s)}" defer></script>' for s in scripts)
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{_count_prefix()}Limber · {escape(title)}</title>'
            f'<link rel="icon" href="{STATIC}/favicon.png" type="image/png">'
            f'<link rel="stylesheet" href="{STATIC}/limber.css">{tags}</head>'
            f'<body><div class="lb app {escape(classes)}">{body}</div></body></html>')


def page(account: Account, title: str, content: str, classes: str = "", active: Optional[str] = None,
         width: str = "") -> str:
    main = f'<main class="page {escape(width)}" id="main">{content}</main>'
    return document(title, top_bar(account, active) + main, classes)


def not_online(account: Account, page_info: nav.Page, classes: str) -> str:
    """A page whose slice is not built yet: say so, and list what does work."""
    links = "".join(f'<a class="btn quiet" href="{p.href}">{escape(p.label)}</a>' for p in nav.online(account))
    content = (f'<div class="stack loose"><div class="stack tight"><h1>{escape(page_info.label)}</h1>'
               f'<p class="dim">This page is not online yet. The clinic app is moving here from the old '
               f'therapist app one part at a time.</p></div>'
               f'<div class="stack tight"><h2>Online so far</h2><div class="online-list">{links}</div></div></div>')
    return page(account, page_info.label, content, classes, active=page_info.key, width="mid")


def refused(account: Account, classes: str) -> str:
    content = ('<div class="stack tight"><h1>Not part of your role</h1>'
               '<p class="dim">This page is for therapists. An admin account manages people and sees no '
               'patient records.</p>'
               f'<p><a href="{nav.home(account)}">Back to your start page</a></p></div>')
    return page(account, "Not part of your role", content, classes, width="mid")


def not_found(account: Optional[Account], classes: str) -> str:
    content = ('<div class="stack tight"><h1>Not found</h1>'
               '<p class="dim">This is not on your caseload, or it was removed.</p>'
               f'<p><a href="{nav.home(account)}">Back to your start page</a></p></div>')
    if account is None:
        return document("Not found", f'<main class="page mid">{content}</main>', classes)
    return page(account, "Not found", content, classes, width="mid")


def settings(account: Account, prefs: dict, classes: str) -> str:
    from src.clinic.prefs import HINTS, LABELS
    rows = []
    for key, label in LABELS.items():
        checked = " checked" if prefs.get(key) else ""
        rows.append(f'<li class="setting"><div class="stack tight grow"><h3 id="s-{key}">{escape(label)}</h3>'
                    f'<p class="dim">{escape(HINTS[key])}</p></div>'
                    f'<label class="switch"><input type="checkbox" role="switch" aria-labelledby="s-{key}" '
                    f'data-pref="{key}"{checked}><span class="track"></span><span class="state"></span></label></li>')
    content = ('<div class="stack tight"><h1>My settings</h1>'
               '<p class="dim">These follow you to every device you sign in on.</p></div>'
               f'<ul class="lines">{"".join(rows)}</ul>'
               f'<p class="rowflex small" role="status" data-saved hidden>{CHECK}<span>Saved.</span></p>'
               '<section class="sec tight-top"><h2>Account</h2><dl class="kv">'
               f'<dt>Name shown</dt><dd>{escape(account.display_name or account.username)}</dd>'
               f'<dt>Username</dt><dd>{escape(account.username)}</dd>'
               f'<dt>Role</dt><dd>{escape(_role_sentence(account))}</dd>'
               f'<dt>Two-step sign-in</dt><dd>{"On" if account.two_step else "Off"} · '
               f'<a href="{PREFIX}/settings/two-step">{"Manage" if account.two_step else "Set it up"}</a></dd></dl>'
               '<div class="rowflex"><button class="btn plain" type="button" data-signout>Sign out</button></div>'
               '</section>')
    return page(account, "My settings", content, classes, active="settings", width="narrow")


def two_step(account: Account, classes: str, required: bool, qr: str = "", key_text: str = "",
             codes_left: int = 0) -> str:
    """My settings, two-step sign-in (spec 024, Story 5): set it up with a QR code or the key and a first code;
    once on, turn it off or make new recovery codes, each with a current code."""
    from src.clinic.patients_view import field, form
    code_field = field("Six-digit code", "code", "", extra=' inputmode="numeric" autocomplete="one-time-code" '
                       'maxlength="12" required', cls="w-day")
    must = ('<div class="notice info"><div class="stack tight"><h3>Your clinic requires two-step sign-in</h3>'
            '<p>Set it up here to carry on. It takes about a minute.</p></div></div>'
            if required and not account.two_step else "")
    if not account.two_step:
        body = (must + '<ol class="lines">'
                '<li><div class="stack tight"><p><span class="strong">1. Install an authenticator app</span> on your '
                'phone if you have none: Google Authenticator, Microsoft Authenticator, 1Password and Authy all work.'
                '</p></div></li>'
                '<li><div class="stack tight"><p><span class="strong">2. Scan this code</span> with the app, or type '
                'the key in by hand.</p>'
                f'<div class="rowflex top-row"><img class="qr" src="{escape(qr)}" width="220" height="220" '
                'alt="QR code for your authenticator app. If you cannot scan it, type the key shown beside it.">'
                f'<div class="stack tight"><span class="small dim">Key</span><code class="code">{escape(key_text)}</code>'
                '<span class="small dim">Account: Limber. Type: time-based.</span></div></div></div></li>'
                '<li><div class="stack tight"><p><span class="strong">3. Enter the six digits the app shows.</span> '
                'That proves the app is set up, and turns two-step sign-in on.</p>'
                + form("/api/me/two-step/confirm", code_field, "Turn on two-step sign-in", result=True)
                + '</div></li></ol><p class="hint">This code is good for 15 minutes, in this sign-in only. After this, signing in asks for your password and then a code from the '
                'app. You will get ten recovery codes to keep for the day your phone is not with you.</p>')
    else:
        off = ('<p class="small dim">This clinic requires two-step sign-in, so it cannot be turned off.</p>' if required
               else '<details class="edit"><summary class="btn quiet small">Turn off</summary>'
               + form("/api/me/two-step/off", code_field, "Turn off two-step sign-in", quiet=True,
                      confirm="Turn off two-step sign-in? Your password alone will sign you in.") + "</details>")
        body = ('<ul class="lines"><li><div class="stack tight grow-col"><span class="strong">Two-step sign-in is on'
                f'</span><span class="small dim">{codes_left} of 10 recovery codes left. Each signs you in once '
                'without your phone.</span></div></li></ul>'
                '<details class="edit"><summary class="btn quiet small">Make new recovery codes</summary>'
                + form("/api/me/two-step/recovery", code_field, "Make ten new codes", quiet=True, result=True,
                       confirm="Make new recovery codes? The old ones stop working.")
                + "</details>" + off
                + '<p class="hint">Lost your phone and your recovery codes? An admin can reset two-step sign-in for '
                'you in People.</p>')
    content = ('<div class="stack tight"><h1>Two-step sign-in</h1><p class="dim">A six-digit code from an app on '
               'your phone, asked for after your password.</p></div>' + body
               + f'<p><a class="btn quiet small" href="{PREFIX}/settings">Back to My settings</a></p>')
    main = f'<main class="page narrow" id="main">{content}</main>'
    return document("Two-step sign-in", top_bar(account, "settings") + main, classes, scripts=("clinic.js", "forms.js"))


def two_step_unavailable(account: Account, classes: str, why: str) -> str:
    content = ('<div class="stack tight"><h1>Two-step sign-in</h1></div>'
               f'<div class="notice plain"><div class="stack tight"><p>{escape(why)}</p></div></div>'
               f'<p><a class="btn quiet small" href="{PREFIX}/settings">Back to My settings</a></p>')
    return page(account, "Two-step sign-in", content, classes, active="settings", width="narrow")


def sign_in_code(note: str = "") -> str:
    """The second step at sign-in: the six digits, or a recovery code."""
    form = ('<form class="card signin stack loose" data-signin-code novalidate>'
            f'<p class="brand">{LOGO}Limber</p><div class="stack tight"><h1>Enter your code</h1>'
            f'<p class="dim">{escape(note or "Open your authenticator app and enter the six digits it shows for Limber.")}'
            '</p></div>'
            '<label class="field"><span>Code</span><input class="input" type="text" name="code" inputmode="numeric" '
            'autocomplete="one-time-code" maxlength="12" autofocus required></label>'
            '<p class="error-text" role="alert" data-error hidden></p>'
            '<div class="rowflex"><button class="btn" type="submit">Sign in</button>'
            f'<a class="btn quiet" href="{PREFIX}/signin">Start again</a></div>'
            '<p class="hint">No phone with you? Enter one of your recovery codes instead. Each works once.</p></form>')
    return document("Enter your code", f'<div class="signin-wrap">{form}</div>')


def _role_sentence(account: Account) -> str:
    if account.role == "therapist" and account.is_admin:
        return "Therapist and admin. You see your patients and manage people."
    if account.role == "therapist":
        return "Therapist. You see the patients on your caseload."
    return "Admin. You manage people and see no patient records."


def sign_in(configured: bool, username: str = "", note: str = "") -> str:
    """The clinic's own sign-in screen, or the setup message when no staff password exists yet."""
    if not configured:
        form = ('<div class="card signin stack loose">'
                f'<p class="brand">{LOGO}Limber</p><div class="stack tight"><h1>The clinic side is not set up</h1>'
                '<p class="dim">No staff password has been set yet. Someone with access to the clinic computer '
                'sets it from the command line:</p></div>'
                '<p><code class="code">python interfaces/cli.py portal admin set-password</code></p>'
                '<p class="hint">Then come back to this page and sign in.</p></div>')
        return document("Set up", f'<div class="signin-wrap">{form}</div>')
    form = ('<form class="card signin stack loose" data-signin novalidate>'
            f'<p class="brand">{LOGO}Limber</p><div class="stack tight"><h1>Sign in to carry on</h1>'
            f'<p class="dim">{escape(note or "Sign in with your clinic username and password.")}</p></div>'
            '<div class="notice info" data-kept hidden>' + CHECK +
            '<div class="stack tight"><h3>Your typed reply is kept</h3>'
            '<p>It has not been sent. It will be back in the reply box after you sign in.</p></div></div>'
            '<label class="field"><span>Username</span><input class="input" type="text" name="username" '
            f'autocomplete="username" value="{escape(username)}" required></label>'
            '<label class="field"><span>Password</span><input class="input" type="password" name="password" '
            'autocomplete="current-password" required></label>'
            '<p class="error-text" role="alert" data-error hidden></p>'
            '<div class="rowflex"><button class="btn" type="submit">Sign in</button></div>'
            '<p class="hint">Patients sign in on the front page, not here.</p></form>')
    return document("Sign in", f'<div class="signin-wrap">{form}</div>')
