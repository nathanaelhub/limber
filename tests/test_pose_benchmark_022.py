"""Spec 022 Story 3 (FR-005 to FR-010): the labelled benchmark's checks and the pre-registered analysis, on
synthetic data whose answer is known. Never run on real outcomes here."""

import json
from pathlib import Path

import pytest

from scripts import compare_pose as cp
from scripts import pose_results as pr

POSE = Path(__file__).resolve().parent / "fixtures" / "pose"
HEADER = ",".join(cp.COLUMNS) + "\n"


def write(tmp_path, *lines, header=HEADER):
    path = tmp_path / "labels.csv"
    path.write_text(header + "".join(line + "\n" for line in lines))
    return path


# ---- labels ------------------------------------------------------------------------------------------------

def test_the_committed_template_has_exactly_the_protocols_columns():
    assert cp.LABELS.read_text().splitlines() == [",".join(cp.COLUMNS)]
    assert cp.load_labels(cp.LABELS) == []


def test_a_column_beyond_the_protocol_is_refused(tmp_path):
    path = write(tmp_path, "a.mp4,V-01,squat,side,bilateral,5,5,,5,,Jane",
                 header=",".join(cp.COLUMNS + ["name"]) + "\n")
    with pytest.raises(cp.LabelError, match="not allowed: \\['name'\\]"):
        cp.load_labels(path)


@pytest.mark.parametrize("line,why", [
    ("a.mp4,Jane,squat,side,bilateral,5,5,,5,", "volunteer"),
    ("a.mp4,V-01,jumping,side,bilateral,5,5,,5,", "unknown movement"),
    ("a.mp4,V-01,squat,top,bilateral,5,5,,5,", "unknown movement"),
    ("a.mp4,V-01,squat,side,bilateral,five,5,,5,", "whole number"),
    ("a.mp4,V-01,squat,side,bilateral,5,5,,4,", "median"),
    ("../a.mp4,V-01,squat,side,bilateral,5,5,,5,", "file name"),
    ("a.mp4,V-01,squat,side,bilateral,5,5,,5,ninety", "number"),
])
def test_bad_rows_are_refused_with_their_line(tmp_path, line, why):
    with pytest.raises(cp.LabelError, match=why):
        cp.load_labels(write(tmp_path, line))


def test_consensus_is_the_median_and_wide_raters_are_flagged(tmp_path):
    rows = cp.load_labels(write(tmp_path,
                                "a.mp4,V-01,squat,side,bilateral,5,5,,,",
                                "b.mp4,V-01,squat,front,bilateral,4,6,,,",
                                "c.mp4,V-02,knee_extension_right,45,right,4,6,5,5,12"))
    assert [(r["consensus"], r["needs_third"]) for r in rows] == [(5, False), (5, True), (5, False)]
    assert rows[2]["goniometer"] == 12.0


# ---- the convention table and the hold --------------------------------------------------------------------

def test_the_conversion_matches_clip_protocol():
    assert cp.CONVERT["knee_extension"][0](10) == 170 and cp.CONVERT["hip_abduction"][0](45) == 135
    assert cp.CONVERT["shoulder_flexion"][0](170) == 170 and cp.CONVERT["trunk_flexion"][0](45) == 45
    assert set(cp.CONVERT) == {cp.base(k) for k, _ in __import__("src.clinic.video", fromlist=["x"]).exercises()}
    assert cp.REPS_UNUSABLE == ("seated_hip_flexion", "hip_abduction", "trunk_flexion")      # issue #119


def test_the_hold_is_the_steady_window_furthest_toward_end_range():
    reps = [90 + 80 * abs(((i % 30) - 15) / 15) for i in range(150)]          # 5 reps between 90 and 170
    hold = [168 + (i % 3) for i in range(30)]                                  # 2 s steady at ~169
    rest = [92.0] * 40                                                         # back at rest, also steady
    angles = reps + hold + rest
    assert cp.end_range(angles, "max") == pytest.approx(169, abs=1)
    assert cp.end_range(angles, "min") == pytest.approx(92, abs=1)             # the other way: the rest
    gappy = reps + [None if i % 2 else 169.0 for i in range(30)] + [None] * 40
    assert cp.end_range(gappy, "max") is None                                  # 15 measured frames: not a hold


def test_a_labelled_clip_is_measured_through_the_shared_pipeline(tmp_path):
    (label,) = cp.load_labels(write(tmp_path, "Squats.demo.video.mp4,V-01,squat,side,bilateral,4,4,,4,"))
    points = json.loads((POSE / "Squats.demo.video.mp4.yolo.json").read_text())
    row = cp.measure(points, label, cp.ENGINES["yolo11m-pose"])
    assert (row["reps"], row["exact"], row["rep_error"], row["reps_usable"]) == (4, True, 0, True)
    assert row["angle_error"] is None and row["smoke"] is False and row["raters_agree"] is True


def test_missing_clips_are_named_not_skipped(tmp_path):
    labels = cp.load_labels(write(tmp_path, "Squats.demo.video.mp4,V-01,squat,side,bilateral,4,4,,4,",
                                  "gone.mp4,V-01,squat,front,bilateral,4,4,,4,"))
    said = []
    rows, missing = cp.labelled_rows(labels, POSE, [cp.ENGINES["yolo11m-pose"], cp.ENGINES["movenet-lightning-4"]],
                                     tmp_path, log=said.append)
    assert missing == ["gone.mp4"] and len(rows) == 2 and "gone.mp4" in said[0]
    assert cp.ensure_points(tmp_path / "pts", tmp_path, ["gone.mp4"], [cp.ENGINES["yolo11m-pose"]]) == ["gone.mp4"]


# ---- the pre-registered analysis ----------------------------------------------------------------------------

ENG = ["movenet-lightning-4", "movenet-thunder-4", "yolo11m-pose", "rtmpose-balanced"]
META = {"movenet-lightning-4": ("Apache-2.0", True, 30), "movenet-thunder-4": ("Apache-2.0", True, 60),
        "yolo11m-pose": ("AGPL-3.0", False, 100), "rtmpose-balanced": ("Apache-2.0", False, 250)}
VOLS = ("V-01", "V-02", "V-03", "V-04")
CLIPS = 25


def synthetic(hit, err, ms=None):
    """Exact answers: an engine counts the first round(hit * 25) of each volunteer's 25 clips exactly (hit may be per
    volunteer) and is err degrees off on every clip."""
    rows = []
    for v in VOLS:
        for c in range(CLIPS):
            for e in ENG:
                licence, browser, speed = META[e]
                h = hit[e][v] if isinstance(hit[e], dict) else hit[e]
                rows.append({"volunteer": v, "clip": f"{v}_{c}.mp4", "model": e, "licence": licence,
                             "browser": browser, "smoke": False, "reps_usable": True,
                             "exact": c < round(h * CLIPS), "angle_error": err[e],
                             "ms_per_frame": (ms or {}).get(e, speed), "raters_agree": True, "needs_third": False})
    return rows


def test_a_clearly_better_browser_engine_switches_the_hosted_demo_pending_the_phone():
    rows = synthetic({"movenet-lightning-4": .6, "movenet-thunder-4": .96, "yolo11m-pose": .92,
                      "rtmpose-balanced": .92}, {e: 6.0 for e in ENG})
    d = pr.decide(rows, ENG, draws=500)
    assert d["hosted"] == {"switch": "movenet-thunder-4", "baseline": "movenet-lightning-4", "needs_phone_check": True}


def test_an_engine_inside_the_margin_changes_nothing():
    rows = synthetic({"movenet-lightning-4": .8, "movenet-thunder-4": .88, "yolo11m-pose": .88,
                      "rtmpose-balanced": .92}, {e: 6.0 for e in ENG})
    d = pr.decide(rows, ENG, draws=500)
    assert "keep" in d["hosted"] and d["clinic"]["keep"] == "yolo11m-pose"      # +8 points: under the 10 margin
    assert d["licence"]["verdict"] == "choose the Apache engine, buy nothing"


def test_a_better_engine_that_is_too_slow_does_not_take_the_clinic():
    hit = {"movenet-lightning-4": .48, "movenet-thunder-4": .48, "yolo11m-pose": .48, "rtmpose-balanced": .96}
    rows = synthetic(hit, {e: 6.0 for e in ENG})                   # RTMPose 250 ms: more than twice YOLO's 100
    assert pr.decide(rows, ENG, draws=500)["clinic"] == {"keep": "yolo11m-pose", "baseline": "yolo11m-pose",
                                                         "needs_phone_check": False}
    fast = synthetic(hit, {e: 6.0 for e in ENG}, ms={"rtmpose-balanced": 200})
    assert pr.decide(fast, ENG, draws=500)["clinic"]["switch"] == "rtmpose-balanced"


def test_an_angle_gain_alone_can_switch_and_yolo_far_ahead_asks_for_a_quote():
    rows = synthetic({e: .8 for e in ENG}, {"movenet-lightning-4": 14.0, "movenet-thunder-4": 4.0,
                                           "yolo11m-pose": 3.0, "rtmpose-balanced": 12.0})
    assert pr.decide(rows, ENG, draws=500)["hosted"]["switch"] == "movenet-thunder-4"
    rows = synthetic({"movenet-lightning-4": .48, "movenet-thunder-4": .48, "yolo11m-pose": .96,
                      "rtmpose-balanced": .6}, {e: 6.0 for e in ENG})
    assert pr.decide(rows, ENG, draws=500)["licence"]["verdict"] == "ask Ultralytics for a quote"


def test_the_bootstrap_resamples_volunteers_and_is_reproducible():
    thunder = {"V-01": .64, "V-02": .72, "V-03": .76, "V-04": .8}
    rows = synthetic({"movenet-lightning-4": .6, "movenet-thunder-4": thunder, "yolo11m-pose": .9,
                      "rtmpose-balanced": .9}, {e: 6.0 for e in ENG})
    a = pr.careful(rows, "exact", "movenet-thunder-4", "movenet-lightning-4", draws=300, seed=22)
    assert a == pr.careful(rows, "exact", "movenet-thunder-4", "movenet-lightning-4", draws=300, seed=22)
    assert (a["volunteers"], a["clips"]) == (4, 100) and a["estimate"] == pytest.approx(13.0)
    assert 4.0 <= a["low"] < a["estimate"] < a["high"] <= 20.0           # volunteer means: 4, 12, 16, 20


def test_one_volunteer_who_carries_the_result_makes_it_unsettled():
    # Thunder's gain is 4 points for V-01 and 12 for the rest: 10 on average, just at the margin, so leaving out any
    # of V-02 to V-04 takes it under.
    thunder = {"V-01": .64, "V-02": .72, "V-03": .72, "V-04": .72}
    rows = synthetic({"movenet-lightning-4": .6, "movenet-thunder-4": thunder, "yolo11m-pose": .6,
                      "rtmpose-balanced": .6}, {e: 6.0 for e in ENG})
    assert pr.decide(rows, ENG, draws=300)["hosted"]["switch"] == "movenet-thunder-4"
    assert pr.leave_one_out(rows, ENG, draws=300, seed=22)["hosted"] == ["V-02", "V-03", "V-04"]
    assert "**Unsettled:** leaving out V-02, V-03, V-04 changes it." in pr.report(rows, ENG, draws=300)


def test_rows_that_never_count_stay_out():
    rows = synthetic({e: .8 for e in ENG}, {e: 6.0 for e in ENG})
    noise = [{**r, "smoke": True, "exact": False} for r in rows[:40]] + \
            [{**r, "reference": True, "model": "aigym-yolo11m", "reps": 1, "consensus": 1} for r in rows[:4]] + \
            [{**r, "clip": "x" + r["clip"], "reps_usable": False, "exact": False} for r in rows[40:80]]
    kept = pr.candidates(rows + noise)
    assert len(kept) == len(rows) + 40
    assert pr.plain(kept, "exact", "yolo11m-pose") == pr.plain(rows, "exact", "yolo11m-pose")
    assert pr.candidates(rows, tuning=["V-01"]) == [r for r in rows if r["volunteer"] != "V-01"]


def test_the_report_leads_with_the_decision_and_says_its_limits():
    rows = synthetic({"movenet-lightning-4": .6, "movenet-thunder-4": .96, "yolo11m-pose": .92,
                      "rtmpose-balanced": .92}, {e: 6.0 for e in ENG})
    text = pr.report(rows, ENG, draws=200)
    assert text.index("## Decision") < text.index("## The units") < text.index("## Limits")
    assert "switch to **movenet-thunder-4** once it runs at 15 fps" in text
    assert "the two raters gave the same count on 100 of 100 clips" in text
