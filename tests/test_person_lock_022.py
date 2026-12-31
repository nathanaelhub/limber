"""Spec 022 Story 2 (FR-004): the clinic model follows the patient, not whoever walks past."""

import pytest

from src.clinic import pose_engines, video
from src.ptlog.store import SessionStore
from tests.clinic_helpers import client, seed, sign_in
from tests.test_clinic_video import points

pick = pose_engines.pick_track


def frames(n, *tracks):
    """n frames; each track is (id, area, first frame, last frame)."""
    return [[(t, a) for t, a, lo, hi in tracks if lo <= i <= hi] for i in range(n)]


def test_one_person_is_followed_and_nobody_else_is_noted():
    assert pick(frames(100, (1, 900.0, 0, 99))) == ({1}, False)


def test_the_person_nearest_the_camera_is_kept_when_two_are_in_view():
    # The patient (large box) all clip; a partner further back (small box) for the middle third.
    assert pick(frames(90, (1, 900.0, 0, 89), (2, 200.0, 30, 59))) == ({1}, True)


def test_the_largest_over_the_clip_wins_not_the_largest_in_one_frame():
    # Someone walks right past the camera (huge box) for 5 frames; the patient is there for all 100.
    assert pick(frames(100, (1, 500.0, 0, 99), (2, 4000.0, 40, 44))) == ({1}, False)


def test_a_brief_walk_past_gets_no_note_but_a_long_one_does():
    assert pick(frames(100, (1, 900.0, 0, 99), (2, 300.0, 10, 18)))[1] is False      # 9 frames: under 10%
    assert pick(frames(100, (1, 900.0, 0, 99), (2, 300.0, 10, 19)))[1] is True       # 10 frames: 10%


def test_a_new_id_after_the_patient_was_hidden_is_still_the_patient():
    # The tracker loses the patient at frame 50 and gives them id 7 afterwards; a partner (id 2) is there too.
    patient, others = pick(frames(100, (1, 900.0, 0, 49), (7, 900.0, 52, 99), (2, 100.0, 0, 99)))
    assert patient == {1, 7} and others is True


def test_no_tracks_at_all():
    assert pick([[], [], []]) == (set(), False)
    assert pick([]) == (set(), False)


def tracked_payload(clip, others):
    d = points(clip, "yolo")
    return {**d, "person_lock": "tracked", "others_in_view": others}


@pytest.fixture
def store(tmp_db, fake_clock):
    seed(tmp_db, fake_clock)
    with SessionStore(tmp_db, clock=fake_clock).open() as s:
        yield s


def test_the_session_says_someone_else_was_in_the_video(tmp_db, fake_clock, monkeypatch, store):
    monkeypatch.setattr(pose_engines, "yolo_frames", lambda path, weights, fps: tracked_payload("Squats", True))
    result = video.analyze_with_yolo(store, tmp_db, "P-001", "squat", b"clip")
    assert video.OTHERS_NOTE in result["warnings"] and result["reps"] == 4
    extras = store.load_session(result["session_id"]).source_extras
    assert (extras["person_lock"], extras["others_in_view"]) == ("tracked", True)
    with client(tmp_db, fake_clock) as c:
        sign_in(c)
        assert "Someone else was in the video" in c.get(f"/therapist/logs/{result['session_id']}").text


def test_one_person_in_the_clip_adds_no_note(tmp_db, monkeypatch, store):
    monkeypatch.setattr(pose_engines, "yolo_frames", lambda path, weights, fps: tracked_payload("Squats", False))
    result = video.analyze_with_yolo(store, tmp_db, "P-001", "squat", b"clip")
    assert video.OTHERS_NOTE not in result["warnings"]
    extras = store.load_session(result["session_id"]).source_extras
    assert (extras["person_lock"], extras["others_in_view"]) == ("tracked", False)


def test_browser_pose_reports_the_lock_as_unavailable(store):
    # MoveNet Lightning finds one person and cannot say whether anyone else was there; a page claiming otherwise is
    # not believed.
    claimed = {**points("Squats"), "person_lock": "tracked", "others_in_view": True}
    result = video.analyze_points(store, "P-001", "squat", None, claimed)
    extras = store.load_session(result["session_id"]).source_extras
    assert (extras["person_lock"], extras["others_in_view"]) == ("unavailable", False)
    assert video.OTHERS_NOTE not in result["warnings"]
