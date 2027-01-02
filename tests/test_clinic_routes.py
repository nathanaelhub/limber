"""Feature 019 slice 1 (T009, SC-004): the clinic app's route table.

Every route declares what it needs. An admin who is not a therapist is refused every clinical route, and a
therapist never reaches another therapist's patient on any route. This file grows with each slice: a route with
a patient in its path is checked here against `rivera`, who has P-002 only."""

import re

import pytest

from src.clinic import signin
from src.ptlog.store import SessionStore
from tests.clinic_helpers import client, seed, sign_in

# Paths that take a patient, plan, visit or file, with how to fill them for another therapist's patient. Each
# slice that adds such a route adds its pattern here; an unknown placeholder fails the walk below.
OTHERS = {"patient_id": "P-001", "message_id": "1", "media_id": "m1", "attachment_id": "a1",
          "appointment_id": "1", "plan_id": "1", "assignment_id": "1", "invite_id": "1", "account_id": "1",
          "session_id": "1", "fmt": "pta_log", "section": "trends", "kind": "report", "entry_id": "1"}


def _app(tmp_db, fake_clock):
    from interfaces.clinic import create_app
    return create_app(db_path=tmp_db, key=b"k" * 32, allowed_origins=["http://testserver"], clock=fake_clock)


def test_every_route_declares_a_known_need(tmp_db, fake_clock):
    app = _app(tmp_db, fake_clock)
    assert app.state.registry
    for route in app.state.registry:
        assert route.need in signin.NEEDS, route
        assert route.path.startswith("/therapist"), route


def test_only_the_sign_in_routes_health_and_files_are_public(tmp_db, fake_clock):
    public = {r.path for r in _app(tmp_db, fake_clock).state.registry if r.need == "public"}
    # The code page and its action are the second step of signing in (spec 024, Story 5): they need the short
    # second-step sign-in the password gave, not a staff sign-in.
    assert public == {"/therapist/", "/therapist/signin", "/therapist/api/login", "/therapist/api/health",
                      "/therapist/signin/code", "/therapist/api/login/code",
                      "/therapist/static", "/therapist/static/vendor"}


def test_a_route_without_a_known_need_cannot_be_added():
    with pytest.raises(ValueError):
        signin.require(None, "everyone")


def test_every_mounted_route_is_in_the_registry(tmp_db, fake_clock):
    app = _app(tmp_db, fake_clock)
    known = {r.path for r in app.state.registry} | {"/therapist"}            # the bare prefix redirects
    for route in app.routes:
        assert route.path in known, route.path


def _concrete(path):
    names = re.findall(r"{(\w+)(?::\w+)?}", path)
    unknown = [n for n in names if n not in OTHERS]
    assert not unknown, f"{path}: add {unknown} to OTHERS"
    return re.sub(r"{(\w+)(?::\w+)?}", lambda m: OTHERS[m.group(1)], path)


def test_an_admin_who_is_not_a_therapist_is_refused_every_clinical_route(tmp_db, fake_clock):
    seed(tmp_db, fake_clock)
    with client(tmp_db, fake_clock) as c:
        sign_in(c, "sam")
        clinical = [r for r in c.app.state.registry if r.need == "therapist"]
        assert clinical
        for route in clinical:
            if "GET" not in route.methods:
                continue
            r = c.get(_concrete(route.path), follow_redirects=False)
            assert r.status_code == 403, route.path


def test_a_therapist_cannot_reach_another_therapists_patient(tmp_db, fake_clock):
    from src.portal import plans
    seed(tmp_db, fake_clock)
    with SessionStore(tmp_db, clock=fake_clock).open() as store:
        plans.open_plan(store, "P-001", "Post-op knee")
        sid = store.start_session("P-001", "webcam", "0", {"pid": 0})        # the lead therapist's session
    walked = 0
    with client(tmp_db, fake_clock) as c:
        sign_in(c, "rivera")
        for route in c.app.state.registry:
            if "{" not in route.path:
                continue
            path = _concrete(route.path).replace("/sessions/1", f"/sessions/{sid}").replace("/logs/1", f"/logs/{sid}")
            if route.need != "therapist":
                continue                              # admin routes: a role refusal, tested in test_clinic_schedule_people
            for method in route.methods:
                r = c.get(path) if method == "GET" else c.post(path, json={}, headers={"Origin": "http://testserver"})
                assert r.status_code == 404, (method, route.path, r.status_code)
                walked += 1
    assert walked >= 10


def test_every_request_store_is_limited_to_the_caseload(tmp_db, fake_clock):
    """The opener restricts before the handler: rivera's store sees P-002 and not P-001."""
    from src.clinic import signin as s
    from src.portal import accounts
    made = seed(tmp_db, fake_clock)
    with SessionStore(tmp_db, clock=fake_clock).open() as store:
        accounts.restrict(store, made["rivera"])
        assert "P-002" in store.visible and "P-001" not in store.visible
    assert s.require(made["sam"], "therapist") == 403 and s.require(made["sam"], "admin") is None


def test_every_page_in_the_menus_is_online(tmp_db, fake_clock):
    """019 slice 7: with the live session, every Streamlit page has a clinic equivalent (SC-003)."""
    from src.clinic import nav
    assert [p.key for p in nav.PAGES if not p.online] == []
    seed(tmp_db, fake_clock)
    with client(tmp_db, fake_clock) as c:
        sign_in(c)
        for page in nav.PAGES:
            r = c.get(page.href)
            assert r.status_code == 200 and "not online yet" not in r.text, page.key

