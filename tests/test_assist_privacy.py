"""Issue #130 (feature 018, FR-006): free text that trips the privacy check never reaches the AI processor.

The writer may send such text anyway after the warning, so the clinic keeps it; the extract replaces it with a
placeholder, the draft and the summary say how much was left out, and the coach never sends such a question.
Every test uses the fake client."""

import json
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest

from src.assist import assistant, client as aclient, coach, extract, screen
from src.clinic import assist_view, inbox as clinic_inbox
from src.portal import messages
from src.ptlog import programs
from src.ptlog.store import SessionStore

NOW = datetime(2026, 3, 23, 9, 15, 0)
PHONE = "615 555 0142"


def _reply(text, model=assistant.MODEL):
    return aclient.Reply(text=text, stop_reason="end_turn", model=model, input_tokens=900, output_tokens=120)


@pytest.fixture
def store(tmp_db, fake_clock):
    fake_clock._now = NOW
    with SessionStore(tmp_db, clock=fake_clock).open() as s:
        s.add_patient("P-021")
        messages.set_enabled(s, "P-021", True)
        assistant.set_switch(s, "P-021", "summaries", True)
        assistant.set_switch(s, "P-021", "coach", True)
        s.assign_program("P-021", "hip_strengthening", "Hip Strengthening", ["hip_abduction", "squat"], 3,
                         start_date=date(2026, 3, 1))
        yield s


# ---- the check ----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text,reason", [
    (f"Call me on {PHONE}", "phone number"),
    ("Write to kim.doe@example.org", "email address"),
    ("This is Kim Doe, the knee is worse", "name"),
    ("Dear Jane Smith, thank you", "name"),
    ("I was born on 04/11/1961", "date"),
    ("My record is 20031188", "record number"),
    ("April Jones drove me in", "name"),                 # a month that is also a given name is not set aside
    ("On Monday Kim Doe called", "name"),                # a weekday beside a name does not hide the name
])
def test_identifying_text_is_found(text, reason):
    assert reason in screen.identifying(text)


@pytest.mark.parametrize("text", [
    "On Monday my Hip Abduction felt easier",
    "Since Friday the Knee Extension (Right) pinches",
    "In March I could not do the Push-Up (Right Arm) at all",
    "Hip Strengthening is going well. On Tuesday I did every set.",
    "Harder on Thursday, knee felt tight. Should I keep doing heel slides?",
    "",
])
def test_ordinary_text_is_read(text):
    assert screen.identifying(text) == []
    assert screen.safe(text) == (text, False)


def test_every_catalogue_name_and_every_suggested_question_is_read():
    catalog = programs.load_catalog()
    names = [e["display_name"] for e in catalog.exercises.values()]
    for name in names + [p.name for p in catalog.programs.values()]:
        assert screen.identifying(f"On Monday I did {name} twice") == [], name
    for name in names:
        for question in coach.suggestions({"exercises": [{"name": name}, {"name": name}]}):
            assert screen.identifying(question) == [], question


def test_left_out_text_becomes_the_placeholder():
    assert screen.safe(f"Call me on {PHONE}") == (screen.PLACEHOLDER, True)
    assert screen.PLACEHOLDER == "[left out: may identify the patient]"


# ---- the extract --------------------------------------------------------------------------------------------

def _confirmed(store, text, sender="patient"):
    with pytest.raises(messages.NeedsConfirmation):
        messages.send(store, "P-021", sender, text)
    return messages.send(store, "P-021", sender, text, confirm=True)


def test_a_message_sent_after_the_warning_is_left_out_of_both_extracts(store):
    plain = messages.send(store, "P-021", "patient", "The hip swelled after the stairs.")
    told = _confirmed(store, f"It is Kim Doe here, call me on {PHONE}")
    for ex in (extract.build(store, "P-021"), extract.build_for_reply(store, "P-021", None)):
        dump = json.dumps(ex.data)
        assert PHONE not in dump and "Kim Doe" not in dump
        by_id = {r["id"]: r for r in ex.data["records"]}
        assert by_id[f"M-{told.id}"]["text"] == screen.PLACEHOLDER          # the record, its id and date stay
        assert by_id[f"M-{told.id}"]["at"] and f"M-{told.id}" in ex.ids
        assert by_id[f"M-{plain.id}"]["text"] == "The hip swelled after the stairs."
        assert ex.left_out == [f"M-{told.id}"]


def test_a_therapists_message_is_screened_too(store):
    _confirmed(store, "Dr Alan Reyes will see you at the visit.", sender="therapist")
    ex = extract.build_for_reply(store, "P-021", None)
    assert "Alan Reyes" not in json.dumps(ex.data) and len(ex.left_out) == 1


def test_a_check_in_note_is_left_out_but_its_score_stays(store):
    at = (NOW - timedelta(days=1)).isoformat()
    store.entry_add("P-021", "checkin", {"pain": 6, "note": f"Ask for Kim Doe on {PHONE}"}, 6, at, "c-1",
                    "standalone", None, True, False)
    store.entry_add("P-021", "checkin", {"pain": 3, "note": "Stairs ok"}, 3, at, "c-2", "standalone", None, False,
                    False)
    ex = extract.build(store, "P-021")
    first, second = sorted(ex.data["records"], key=lambda r: r["id"])
    assert (first["pain_0_to_10"], first["note"]) == (6, screen.PLACEHOLDER)
    assert second["note"] == "Stairs ok" and ex.left_out == [first["id"]]
    assert PHONE not in json.dumps(ex.data)


def test_a_logged_sessions_note_is_left_out(store, fake_clock):
    from src.portal import diary
    store.set_diary_enabled("P-021", True)
    diary.log(store, "P-021", {"exercise": "squat", "reps": 10, "sets": 2, "effort": 3,
                               "note": f"Text my wife Ann Doe on {PHONE}"}, now=NOW, confirm=True)
    ex = extract.build(store, "P-021")
    (rec,) = ex.data["records"]
    assert rec["note"] == screen.PLACEHOLDER and "Squat" in rec["what"] and ex.left_out == [rec["id"]]
    assert PHONE not in json.dumps(ex.data)


def test_a_voice_note_transcript_is_left_out_with_its_message(store, monkeypatch):
    spoken = SimpleNamespace(id=7, sender="patient", body="", sent_at=NOW.isoformat(), removed=False, plan_id=None,
                             media_id="m-1", attachments=[])
    heard = SimpleNamespace(id=3, state="done", text=f"this is Kim Doe my number is {PHONE}", removed=False)
    monkeypatch.setattr(store, "message_thread", lambda patient_id, plan_id=None: [spoken])
    monkeypatch.setattr(store, "transcription_for", lambda media_id: heard)
    ex = extract.build_for_reply(store, "P-021", None)
    assert PHONE not in json.dumps(ex.data)
    assert {r["id"]: r.get("text") for r in ex.data["records"]} == {"M-7": None, "T-3": screen.PLACEHOLDER}
    assert ex.left_out == ["M-7", "T-3"]                    # nothing of what was said can be read


def test_the_therapists_exercise_note_and_a_plan_title_are_screened(store):
    store.set_exercise_detail("P-021", "squat", {"sets": 3, "reps": 10, "note": "Hold the counter for balance."})
    store.set_exercise_detail("P-021", "hip_abduction", {"sets": 2, "reps": 12, "note": f"Ask Dr Alan Reyes, {PHONE}"})
    plan = store.plans("P-021")[0]
    store.plan_update(plan.id, title="Kim Doe hip")
    messages.send(store, "P-021", "patient", "How many today?")
    for ex in (extract.build(store, "P-021"), extract.build_for_reply(store, "P-021", None)):
        dump = json.dumps(ex.data)
        assert "Alan Reyes" not in dump and PHONE not in dump and "Kim Doe" not in dump
        notes = {p["exercise"]: p.get("note") for p in ex.data["program"]["prescription"]}
        assert notes == {"Hip Abduction": None, "Squat": "Hold the counter for balance."}
    program = coach.program_extract(store, "P-021")
    dump = json.dumps(program)
    assert "Alan Reyes" not in dump and PHONE not in dump and "Kim Doe" not in dump
    assert program["plan"] == screen.PLACEHOLDER
    assert [e.get("therapist_note") for e in program["exercises"]] == [None, "Hold the counter for balance."]


def test_an_ordinary_plan_title_is_sent_as_it_is(store):
    plan = store.plans("P-021")[0]
    store.plan_update(plan.id, title="Right hip, week 10")
    messages.send(store, "P-021", "patient", "How many today?")
    assert extract.build_for_reply(store, "P-021", None).data["plan"] == "Right hip, week 10"
    assert coach.program_extract(store, "P-021")["plan"] == "Right hip, week 10"


# ---- the draft reply ----------------------------------------------------------------------------------------

def test_no_draft_and_no_call_when_no_waiting_message_can_be_read(store):
    told = _confirmed(store, f"Call me on {PHONE} please")
    fake = aclient.FakeClient([])
    result = assistant.draft_reply(store, "P-021", client=fake)
    assert (result.state, result.left_out, fake.bodies) == ("private", 1, [])
    assert result.message_ids == [told.id]
    assert store.conn.execute("SELECT COUNT(*) FROM assist_calls").fetchone()[0] == 0
    assert "identifying details" in clinic_inbox.DRAFT_NOTICES["private"]


def test_a_draft_answers_only_the_messages_it_could_read(store):
    told = _confirmed(store, f"Call me on {PHONE} please")
    plain = messages.send(store, "P-021", "patient", "Should I keep doing the hip abduction?")
    fake = aclient.FakeClient([_reply("Yes, keep going as prescribed.")])
    result = assistant.draft_reply(store, "P-021", client=fake)
    assert (result.state, result.text, result.left_out) == ("ok", "Yes, keep going as prescribed.", 1)
    sent = json.dumps(fake.bodies[0])
    assert PHONE not in sent and screen.PLACEHOLDER in sent
    instruction = fake.bodies[0]["messages"][0]["content"][1]["text"]
    assert f"M-{plain.id}" in instruction and f"M-{told.id}" not in instruction


def test_a_red_flag_still_withholds_first(store):
    _confirmed(store, f"I had a fall, call me on {PHONE}")
    fake = aclient.FakeClient([])
    assert assistant.draft_reply(store, "P-021", client=fake).state == "withheld" and fake.bodies == []


def test_nothing_left_out_is_the_draft_as_before(store):
    messages.send(store, "P-021", "patient", "Should I keep doing the hip abduction?")
    result = assistant.draft_reply(store, "P-021", client=aclient.FakeClient([_reply("Yes.")]))
    assert (result.state, result.left_out) == ("ok", 0)


# ---- the weekly summary -------------------------------------------------------------------------------------

def test_the_summary_says_how_many_records_were_left_out(store):
    told = _confirmed(store, f"Call me on {PHONE} please")
    plain = messages.send(store, "P-021", "patient", "The hip swelled after the stairs.")
    answer = json.dumps({"sections": [{"heading": "Questions asked", "text": "Reported swelling after stairs.",
                                       "record_ids": [f"M-{plain.id}"]}], "next_steps": []})
    fake = aclient.FakeClient([_reply(answer)])
    result = assistant.weekly_summary(store, "P-021", client=fake)
    assert (result.state, result.left_out, result.record_count) == ("ok", 1, 2)
    assert PHONE not in json.dumps(fake.bodies[0])
    shown = assist_view.summary_json(result, "P-021")
    assert shown["left_out"] == "1 record was left out because it may identify the patient."
    assert assist_view.left_out_line(0) == "" and "2 records were left out" in assist_view.left_out_line(2)
    assert f"M-{told.id}" not in json.dumps(shown)


def test_the_prompts_say_what_the_placeholder_means():
    for prompt in (assistant.SUMMARY_SYSTEM, assistant.DRAFT_SYSTEM):
        assert screen.PLACEHOLDER in prompt and "never guess" in prompt.lower()


# ---- the coach ----------------------------------------------------------------------------------------------

def test_an_identifying_question_is_not_sent_and_not_kept(store):
    fake = aclient.FakeClient([])
    r = coach.ask(store, "P-021", f"I am Kim Doe on {PHONE}, how many squats?", client=fake)
    assert (r.kind, r.text, r.ai, r.turn_id) == ("private", coach.PRIVATE_TEXT, False, None)
    assert fake.bodies == []
    assert store.coach_turns("P-021") == []                              # the details are kept nowhere
    assert store.conn.execute("SELECT COUNT(*) FROM assist_calls").fetchone()[0] == 0
    assert coach.questions_left_today(store, "P-021") == coach.DEFAULT_DAILY_CAP


def test_an_emergency_still_comes_first(store):
    r = coach.ask(store, "P-021", f"My calf is swollen and hot, call {PHONE}", client=aclient.FakeClient([]))
    assert r.kind == "emergency"


def test_the_coachs_own_suggestions_and_exercise_names_still_go_through(store):
    answer = json.dumps({"kind": "answer", "exercise": "Hip Abduction", "answer": "Hip Abduction: 10 reps."})
    for question in coach.suggestions(coach.program_extract(store, "P-021")) + ["On Monday I skipped Hip Abduction?"]:
        fake = aclient.FakeClient([_reply(answer, coach.MODEL)])
        assert coach.ask(store, "P-021", question, client=fake).kind == "answer", question
        assert len(fake.bodies) == 1
