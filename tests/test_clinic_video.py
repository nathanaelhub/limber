"""Feature 019 slice 6 (T028, FR-014): video analysis on browser pose. The same MoveNet points as gate G2 must give
the same counts here; the session is a video measured by browser pose, with its own origin; the camera-angle note
appears when a set has more partial reps than full ones (owner's G2 decisions)."""

import json
from pathlib import Path

import pytest

from src.clinic import video
from src.ptlog.store import SessionStore
from tests.clinic_helpers import H, client, seed, sign_in

POSE = Path(__file__).resolve().parent / "fixtures" / "pose"


def points(clip, engine="movenet"):
    d = json.loads((POSE / f"{clip}.demo.video.mp4.{engine}.json").read_text())
    return {"w": d["w"], "h": d["h"], "pose_model": d["model"], "frames": d["frames"]}


def fake_yolo(monkeypatch, clip, calls=None):
    """The clinic model's points for a demo clip, from the committed G2 fixture: CI never runs Ultralytics."""
    from src.clinic import pose_engines

    def run(path, weights, fps):
        if calls is not None:
            calls.append((path, Path(path).read_bytes(), Path(str(weights)).name, fps))
        return points(clip, "yolo")
    monkeypatch.setattr(pose_engines, "yolo_frames", run)


@pytest.fixture
def store(tmp_db, fake_clock):
    seed(tmp_db, fake_clock)
    with SessionStore(tmp_db, clock=fake_clock).open() as s:
        yield s


def test_the_squats_count_as_in_g2(store):
    result = video.analyze_points(store, "P-001", "squat", 10, points("Squats"), label="Squats, side view")
    assert result["reps"] == 4 and result["warnings"] == []
    s = store.load_session(result["session_id"])
    assert s.source == "video" and s.status == "completed"
    assert s.source_extras["pose_source"] == "browser" and s.source_extras["pose_model"] == "movenet-lightning-4"
    assert store.list_sessions("P-001")[0].origin == "browser"
    assert s.duration_seconds == pytest.approx(len(points("Squats")["frames"]) / 15, abs=0.2)   # the clip's length


def test_the_angled_leg_extension_gets_the_camera_note(store):
    result = video.analyze_points(store, "P-001", "knee_extension", None, points("Legextension"))
    assert result["reps"] == 0 and any("camera angle" in w for w in result["warnings"])


def test_refusals(store):
    with pytest.raises(video.VideoRefused):
        video.analyze_points(store, "P-001", "not_an_exercise", None, points("Squats"))
    with pytest.raises(video.VideoRefused):
        video.analyze_points(store, "P-001", "squat", None, {"w": 640, "h": 480, "frames": [[1, 2, 3]] * 20})
    with pytest.raises(video.VideoRefused):
        video.analyze_points(store, "P-001", "squat", None, {"w": 640, "h": 480, "frames": []})
    sid = store.start_session("P-001", "webcam", "0", {"pid": 0})
    with pytest.raises(video.VideoRefused, match="being recorded"):
        video.analyze_points(store, "P-001", "squat", None, points("Squats"))
    assert store.load_session(sid).status == "running"              # the running session is left alone


def test_the_label_never_carries_a_file_name_character(store):
    assert video.clean_label("<script>Jane_Doe.mp4") == "scriptJane_Doe.mp4"[:60]
    assert video.clean_label(None) == "clip"


def test_the_page_and_the_route(tmp_db, fake_clock):
    seed(tmp_db, fake_clock)
    with client(tmp_db, fake_clock) as c:
        sign_in(c)
        page = c.get("/therapist/video").text
        assert "data-video" in page and "/therapist/static/vendor/pose-detection.min.js" in page
        from tests.test_clinic_static import _checked
        _checked(page, "video")
        r = c.post("/therapist/api/video", json={"patient_id": "P-001", "exercise": "squat", "target_reps": 10,
                                                 "label": "Squats", **points("Squats")}, headers=H)
        assert r.status_code == 201 and r.json()["redirect"].startswith("/therapist/logs/")
        assert c.get(r.json()["redirect"]).status_code == 200
        assert c.post("/therapist/api/video", json={"patient_id": "P-002", "exercise": "squat", **points("Squats")},
                      headers=H).status_code == 404                          # rivera's patient
        r = c.post("/therapist/api/video", content=b"x" * (video.MAX_BODY + 1),
                   headers={**H, "Content-Type": "application/json"})
        assert r.status_code == 413


def test_how_it_works_is_real(tmp_db, fake_clock):
    seed(tmp_db, fake_clock)
    with client(tmp_db, fake_clock) as c:
        sign_in(c)
        page = c.get("/therapist/how-it-works").text
        assert "Range, 40 points" in page and "Smoothness, 30 points" in page and "Balance, 30 points" in page
        main = page.split("<main", 1)[1]
        assert "placeholder" not in main and "<img" not in main and "MoveNet Lightning" in main
        from tests.test_clinic_static import _checked
        _checked(page, "how")


def test_a_session_with_no_reps_shows_no_average(tmp_db, fake_clock):
    seed(tmp_db, fake_clock)
    with SessionStore(tmp_db, clock=fake_clock).open() as s:
        sid = video.analyze_points(s, "P-001", "knee_extension", None, points("Legextension"))["session_id"]
    with client(tmp_db, fake_clock) as c:
        sign_in(c)
        page = c.get(f"/therapist/logs/{sid}").text
        assert "Not measured" in page and "camera angle" in page and ">0<small> of 100" not in page


def test_a_local_install_with_the_clinic_model_analyses_with_yolo(tmp_db, fake_clock, monkeypatch):
    """Owner's G2 decision: local installs keep YOLO. Spec 022 FR-001: its points go through the same pipeline as
    browser pose, so the session has the side measured, the target, form scores and the pose model."""
    seed(tmp_db, fake_clock)
    calls = []
    fake_yolo(monkeypatch, "Squats", calls)
    monkeypatch.setattr(video, "yolo_available", lambda weights=video.YOLO_WEIGHTS: True)
    with client(tmp_db, fake_clock) as c:
        sign_in(c)
        assert 'value="yolo" checked' in c.get("/therapist/video").text
        r = c.post("/therapist/api/video/yolo", data={"patient_id": "P-001", "exercise": "squat", "label": "Side view",
                                                       "target_reps": "8"},
                   files=[("files", ("clip.mp4", b"not really a video", "video/mp4"))], headers=H)
        assert r.status_code == 201 and r.json()["redirect"].startswith("/therapist/logs/"), r.text
        assert r.json()["reps"] == 4                                   # G2: the clinic model counts the squats
        (path, *rest), = calls
        assert rest == [b"not really a video", "yolo11m-pose.pt", 15]
        assert not Path(path).exists()                                 # the clip is not kept
        with SessionStore(tmp_db, clock=fake_clock).open() as s:
            (row,) = s.list_sessions("P-001")
            session = s.load_session(row.id)
            assert row.origin == "clinic"                              # the clinic model's own origin, as before
            assert session.sets[0].target_reps == 8 and session.avg_form_score is not None
            extras = session.source_extras
            assert (extras["pose_model"], extras["pose_source"], extras["camera_id"]) == \
                ("yolo11m-pose", "yolo", "clinic-yolo")
            assert extras["fps_nominal"] == 15
        assert c.post("/therapist/api/video/yolo", data={"patient_id": "P-002", "exercise": "squat"},
                      files=[("files", ("c.mp4", b"x", "video/mp4"))], headers=H).status_code == 404


def test_both_engines_give_the_same_kind_of_session(tmp_db, fake_clock, monkeypatch):
    """Spec 022 SC-001: one clip through the browser path and the clinic path gives sessions with the same fields,
    each naming its pose model, and the two never share an origin."""
    seed(tmp_db, fake_clock)
    fake_yolo(monkeypatch, "Pushups")
    with SessionStore(tmp_db, clock=fake_clock).open() as s:
        browser = video.analyze_points(s, "P-001", "pushup_right", 10, points("Pushups"))
        clinic = video.analyze_with_yolo(s, tmp_db, "P-001", "pushup_right", b"clip", target_reps=10)
        a, b = (s.load_session(r["session_id"]) for r in (browser, clinic))
        assert set(a.source_extras) == set(b.source_extras)
        assert (a.source_extras["pose_model"], b.source_extras["pose_model"]) == ("movenet-lightning-4", "yolo11m-pose")
        assert a.sets[0].target_reps == b.sets[0].target_reps == 10
        origins = {r.id: r.origin for r in s.list_sessions("P-001")}
        assert (origins[a.id], origins[b.id]) == ("browser", "clinic")
    assert browser["side"] == clinic["side"] == "left"                 # both see the left arm (#24)
    assert set(browser) == set(clinic)


def test_a_clip_the_clinic_model_cannot_read_is_refused(tmp_db, fake_clock, monkeypatch):
    from src.clinic import pose_engines
    seed(tmp_db, fake_clock)

    def unreadable(path, weights, fps):
        raise ValueError("The clip could not be opened.")
    monkeypatch.setattr(pose_engines, "yolo_frames", unreadable)
    with SessionStore(tmp_db, clock=fake_clock).open() as s:
        with pytest.raises(video.VideoRefused, match="could not be analysed"):
            video.analyze_with_yolo(s, tmp_db, "P-001", "squat", b"clip")
        with pytest.raises(video.VideoRefused, match="Choose a clip"):
            video.analyze_with_yolo(s, tmp_db, "P-001", "squat", b"")
        assert s.list_sessions("P-001") == []


def test_hosted_or_without_the_model_there_is_no_yolo(tmp_db, fake_clock, monkeypatch):
    seed(tmp_db, fake_clock)
    monkeypatch.setattr(video, "yolo_available", lambda weights=video.YOLO_WEIGHTS: False)
    with client(tmp_db, fake_clock) as c:
        sign_in(c)
        assert 'name="mode" value="browser"' in c.get("/therapist/video").text
        assert c.post("/therapist/api/video/yolo", data={"patient_id": "P-001", "exercise": "squat"},
                      files=[("files", ("c.mp4", b"x", "video/mp4"))], headers=H).status_code == 404


# ---- #24: measure the side the camera sees ----------------------------------------------------------------------

def test_every_left_right_pair_mirrors_both_ways():
    keys = [k for k, _ in video.exercises()]
    for base in ("knee_extension", "shoulder_flexion", "seated_hip_flexion", "hip_abduction", "pushup",
                 "elbow_flexion"):
        assert video.mirror(base, keys) == base + "_right" and video.mirror(base + "_right", keys) == base
    for single in ("squat", "partial_squat", "trunk_flexion"):
        assert video.mirror(single, keys) is None


def test_the_hidden_arm_is_swapped_for_the_visible_one(store):
    """The push-up clip is side-on, facing left: the camera sees the left arm (both models agree)."""
    result = video.analyze_points(store, "P-001", "pushup_right", None, points("Pushups"))
    assert result["side"] == "left" and any("Measured the left side" in w for w in result["warnings"])
    extras = store.load_session(result["session_id"]).source_extras
    assert extras["side_requested"] == "right" and extras["side_measured"] == "left"
    assert extras["side_visibility"]["left"] > extras["side_visibility"]["right"]
    assert result["reps"] == 4


def test_the_visible_side_as_chosen_is_kept(store):
    result = video.analyze_points(store, "P-001", "pushup", None, points("Pushups"))
    assert result["side"] == "left" and not any("Measured the" in w for w in result["warnings"])
    extras = store.load_session(result["session_id"]).source_extras
    assert extras["side_requested"] == extras["side_measured"] == "left"


def test_the_session_page_says_which_side_was_measured(tmp_db, fake_clock):
    seed(tmp_db, fake_clock)
    with SessionStore(tmp_db, clock=fake_clock).open() as s:
        swapped = video.analyze_points(s, "P-001", "pushup_right", None, points("Pushups"))["session_id"]
        squat = video.analyze_points(s, "P-001", "squat", None, points("Squats"))["session_id"]
    with client(tmp_db, fake_clock) as c:
        sign_in(c)
        page = c.get(f"/therapist/logs/{swapped}").text
        assert "Side measured" in page and "Left side" in page and "the camera saw it better" in page
        assert "Side measured" not in c.get(f"/therapist/logs/{squat}").text


def test_the_clinic_model_path_names_the_side_it_measured(tmp_db, fake_clock, monkeypatch):
    """The clinic model now chooses the side the camera saw better, as browser pose does (#24, spec 022 FR-001)."""
    seed(tmp_db, fake_clock)
    fake_yolo(monkeypatch, "Pushups")
    with SessionStore(tmp_db, clock=fake_clock).open() as s:
        kept = video.analyze_with_yolo(s, tmp_db, "P-001", "pushup", b"clip")
        swapped = video.analyze_with_yolo(s, tmp_db, "P-001", "pushup_right", b"clip")
    assert kept["side"] == "left" and kept["warnings"] == []
    assert swapped["side"] == "left" and any("Measured the left side" in w for w in swapped["warnings"])
    with client(tmp_db, fake_clock) as c:
        sign_in(c)
        assert "Left side · as chosen" in c.get(f"/therapist/logs/{kept['session_id']}").text
        assert "the camera saw it better" in c.get(f"/therapist/logs/{swapped['session_id']}").text


def test_the_session_page_says_which_pose_model_measured_it(tmp_db, fake_clock, monkeypatch):
    """Spec 022 Story 1: a video session names its pose model and where it ran (issue #128)."""
    seed(tmp_db, fake_clock)
    fake_yolo(monkeypatch, "Squats")
    with SessionStore(tmp_db, clock=fake_clock).open() as s:
        clinic = video.analyze_with_yolo(s, tmp_db, "P-001", "squat", b"clip")["session_id"]
        browser = video.analyze_points(s, "P-001", "squat", None, points("Squats"))["session_id"]
        bare = s.start_session("P-001", "video", "old clip", {})
        s.end_session(bare)
    with client(tmp_db, fake_clock) as c:
        sign_in(c)
        assert "Pose model:</span> yolo11m-pose · the clinic model, on this computer" in \
            c.get(f"/therapist/logs/{clinic}").text
        assert "Pose model:</span> movenet-lightning-4 · browser pose, in the therapist&#x27;s browser" in \
            c.get(f"/therapist/logs/{browser}").text
        assert "Pose model:" not in c.get(f"/therapist/logs/{bare}").text
