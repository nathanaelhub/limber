"""Spec 022 FR-011 (issue #120): the two form checks that could never fire are gone (owner's decision D2 a), and the
engine reads config.yaml's `settings:` block instead of hardcoding its values."""

import inspect
import random

import numpy as np
import pytest

import analyze
from src import form_assessment


def test_the_angle_is_never_above_180():
    # Why the checks could never fire: the engine's angle is unsigned.
    rng = random.Random(22)
    for _ in range(2000):
        a, v, b = (np.array([rng.uniform(-500, 500), rng.uniform(-500, 500)]) for _ in range(3))
        assert 0.0 <= analyze.calculate_angle(a, v, b) <= 180.0


def test_the_unreachable_checks_are_gone():
    assert "knee_hyperextension" not in form_assessment.SAFETY_THRESHOLDS
    src = inspect.getsource(form_assessment)
    assert "body_line_angle > 190" not in src and "hips sag" not in src
    assert "Knee hyperextension risk" not in src


def test_settings_come_from_config_yaml(tmp_path):
    assert analyze.load_settings() == {"confidence_threshold": 0.3, "smoothing_window": 5}
    cfg = tmp_path / "config.yaml"
    cfg.write_text("settings:\n  confidence_threshold: 0.5\n  smoothing_window: 3\n")
    assert analyze.load_settings(cfg) == {"confidence_threshold": 0.5, "smoothing_window": 3}
    assert analyze.load_settings(tmp_path / "missing.yaml") == {"confidence_threshold": 0.3, "smoothing_window": 5}


def test_a_changed_setting_takes_effect(monkeypatch):
    kp = np.zeros((17, 3))
    kp[5] = [10, 20, 0.4]
    assert analyze.extract_keypoint(kp, 5) is not None                       # 0.4 clears the default 0.3
    monkeypatch.setitem(analyze.SETTINGS, "confidence_threshold", 0.5)
    assert analyze.extract_keypoint(kp, 5) is None
    monkeypatch.setitem(analyze.SETTINGS, "smoothing_window", 3)
    config = analyze.load_config("config.yaml")["squat"]
    assert analyze.ExerciseTracker(config, 15).angle_buffer.maxlen == 3


@pytest.mark.parametrize("bad", ["settings: [1, 2]\n", "settings:\n  confidence_threshold: high\n  smoothing_window: 0\n"])
def test_a_bad_settings_block_falls_back_to_the_defaults(tmp_path, bad):
    cfg = tmp_path / "config.yaml"
    cfg.write_text(bad)
    assert analyze.load_settings(cfg) == {"confidence_threshold": 0.3, "smoothing_window": 5}
