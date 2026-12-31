#!/usr/bin/env python3
"""Pose-engine benchmark (spec 022; gate G2 of 019 = G5 of 020 is its smoke test).

Each engine's body points, one frame every 1/15 s, go through the real engine, so the pose model is the only
difference between two rows of the same clip.

**Smoke test (G2):** the three Ultralytics demo clips, replayed through `LiveSession` exactly as G2 did. They were
seen in G2 and never count toward the engine decision (FR-010).

    python scripts/compare_pose.py                                         # replay the committed G2 points
    python scripts/compare_pose.py --videos videos --make --engines all    # make each engine's points first

**Labelled set (spec 022 Story 3):** the volunteer clips listed in `specs/022-pose-engines/labels.csv`, through
`video.analyze_points` (side choice, 15 fps), each row compared with the consensus hand count, the side recorded and,
where taken, the goniometer reading at the end-range hold, converted as `clip-protocol.md` says.

    python scripts/compare_pose.py --labels specs/022-pose-engines/labels.csv --make --json rows.json
    python scripts/pose_results.py rows.json                               # the pre-registered analysis

Points are cached as `<clip>.<suffix>.json` (labelled set: `data/pose-benchmark/points/`). Making them needs the
development-only engines in `requirements-bench.txt`; replaying them needs only the app.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import statistics
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

FPS = 15
BENCH = REPO / "data" / "pose-benchmark"
LABELS = REPO / "specs" / "022-pose-engines" / "labels.csv"

# clip -> (exercise keys to measure, hand-counted full reps)
CLIPS = {
    "Squats.demo.video.mp4": (["squat"], 4),
    "Pushups.demo.video.mp4": (["pushup", "pushup_right"], 4),               # issue #24: the side matters
    "Legextension.demo.video.mp4": (["knee_extension", "knee_extension_right"], 3),   # issue #23: hand count 3
}


# ----------------------------------------------------------------------------------------------------- engines

@dataclass(frozen=True)
class Engine:
    name: str              # the pose_model a session records
    suffix: str            # points cache: <clip>.<suffix>.json
    licence: str
    kind: str              # browser | yolo | rtmpose
    browser: bool          # could run in the patient's or therapist's browser (the hosted demo)
    weights: str = ""


ENGINES: Dict[str, Engine] = {e.name: e for e in (
    Engine("movenet-lightning-4", "movenet", "Apache-2.0", "browser", True),
    Engine("movenet-thunder-4", "movenet-thunder", "Apache-2.0", "browser", True),
    Engine("yolo11m-pose", "yolo", "AGPL-3.0", "yolo", False, "models/yolo11m-pose.pt"),
    Engine("yolo26n-pose", "yolo26n", "AGPL-3.0", "yolo", False, "models/yolo26n-pose.pt"),
    Engine("yolo26s-pose", "yolo26s", "AGPL-3.0", "yolo", False, "models/yolo26s-pose.pt"),
    Engine("yolo26m-pose", "yolo26m", "AGPL-3.0", "yolo", False, "models/yolo26m-pose.pt"),
    Engine("rtmpose-balanced", "rtmpose", "Apache-2.0", "rtmpose", False),
)}
DEFAULT_ENGINES = list(ENGINES)                     # owner's decision D1, 30 December 2026: the full list
REFERENCE = "aigym-yolo11m"                         # Ultralytics' own counter: a second opinion, not a candidate


def engines(spec: str) -> List[Engine]:
    if spec in ("", "all"):
        return [ENGINES[n] for n in DEFAULT_ENGINES]
    names = [n.strip() for n in spec.split(",") if n.strip()]
    unknown = [n for n in names if n not in ENGINES]
    if unknown:
        raise SystemExit(f"Unknown engine(s): {', '.join(unknown)}. Known: {', '.join(ENGINES)}")
    return [ENGINES[n] for n in names]


def make_points(engine: Engine, video: Path) -> dict:
    """The engine's body points for one clip, in the cache format."""
    from src.clinic import pose_engines
    # ms_per_frame is the median time of the model call alone, for every engine: YOLO's tracked call, RTMPose's
    # detector and pose model, MoveNet's estimatePoses (in Chrome, on the GPU through WebGL).
    if engine.kind == "yolo":
        d = pose_engines.yolo_frames(video, REPO / engine.weights, FPS)
    elif engine.kind == "rtmpose":
        d = pose_engines.rtmpose_frames(video, "balanced", FPS)
    else:
        from scripts import browser_points
        d = browser_points.points(video, "thunder" if "thunder" in engine.name else "lightning")
        d["pose_model"] = d["model"]
    return {"clip": video.name, "w": d["w"], "h": d["h"], "fps": FPS, "model": engine.name, "frames": d["frames"],
            "ms_per_frame": d.get("ms_per_frame")}


def yolo_points(video: Path, weights: Path) -> dict:
    """YOLO body points at 15 frames per second, for one tracked person: the adapter the clinic computer's video
    analysis uses (`src/clinic/pose_engines.py`, spec 022 FR-001 and FR-004)."""
    from src.clinic import pose_engines
    d = pose_engines.yolo_frames(video, weights, FPS)
    return {"clip": video.name, "w": d["w"], "h": d["h"], "fps": FPS, "model": d["pose_model"], "frames": d["frames"]}


def cached(points_dir: Path, clip: str, engine: Engine) -> Path:
    return points_dir / f"{clip}.{engine.suffix}.json"


def ensure_points(points_dir: Path, videos: Path, clips: Sequence[str], chosen: Sequence[Engine],
                  log: Callable[[str], None] = print) -> List[str]:
    """Make any missing points file; returns the clips with no video to make them from."""
    missing = []
    points_dir.mkdir(parents=True, exist_ok=True)
    for clip in clips:
        video = videos / clip
        for engine in chosen:
            target = cached(points_dir, clip, engine)
            if target.is_file():
                continue
            if not video.is_file():
                if clip not in missing:
                    missing.append(clip)
                continue
            log(f"points   {clip} · {engine.name}")
            target.write_text(json.dumps(make_points(engine, video)))
    return missing


# ------------------------------------------------------------------------------------------- smoke test (G2)

def replay(points: dict, exercise_key: str) -> dict:
    """Run the engine over the points with a 1/15 s clock, as the hosted video analysis will."""
    import numpy as np
    from src.live_session import LiveSession
    from src.portal import frames as pframes
    from src.ptlog.store import SessionStore

    start = datetime(2026, 1, 5, 9, 0)
    tick = {"i": 0}
    clock = lambda: start + timedelta(seconds=tick["i"] / FPS)            # noqa: E731
    current = {"kp": None}
    with tempfile.TemporaryDirectory() as tmp:
        store = SessionStore(Path(tmp) / "g2.db", clock=clock).open()
        live = LiveSession(store, "unassigned", exercise_key, 10, "g2", lambda _f: current["kp"], fps=float(FPS),
                           draw=False, clock=clock, extras={"pose_model": points["model"]})
        live.start()
        dummy = np.zeros((1, 1, 3), dtype=np.uint8)
        for n, k in enumerate(points["frames"], 1):
            tick["i"] = n
            if k is None:
                current["kp"] = None
            else:
                kp, w, h = pframes.validate_frame({"k": k, "w": points["w"], "h": points["h"]})
                current["kp"] = pframes.to_engine_keypoints(kp, w, h)
            live.process(dummy, frame_num=n)
        session = live.end()
        partials = sum(len(s.partial_reps) for s in session.sets)
        form_events = sum(len(s.form_events) for s in session.sets)
        store.close()
    return {"reps": session.total_reps or 0, "rom": session.avg_rom, "form": session.avg_form_score,
            "partials": partials, "form_events": form_events}


def compare(points_dir: Path, chosen: Optional[Sequence[Engine]] = None) -> list:
    """G2 rows for every engine whose points for a demo clip are in `points_dir`, tagged `smoke`."""
    rows = []
    for clip, (keys, hand) in CLIPS.items():
        for engine in chosen or engines("all"):
            path = cached(points_dir, clip, engine)
            if not path.is_file():
                continue
            points = json.loads(path.read_text())
            for key in keys:
                rows.append({"clip": clip, "exercise": key, "model": engine.name, "licence": engine.licence,
                             "hand_count": hand, "smoke": True, "ms_per_frame": points.get("ms_per_frame"),
                             **replay(points, key)})
    return rows


def table(rows: list) -> str:
    out = ["| Clip | Exercise | Model | Reps (hand count) | Avg ROM | Avg form | Partial reps | Form events |",
           "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        rom = "—" if r["rom"] is None else f"{r['rom']:.1f}°"
        form = "—" if r["form"] is None else f"{r['form']:.1f}"
        out.append(f"| {r['clip'].split('.')[0]} | {r['exercise']} | {r['model']} | {r['reps']} ({r['hand_count']}) | "
                   f"{rom} | {form} | {r['partials']} | {r['form_events']} |")
    return "\n".join(out)


# ------------------------------------------------------------------------------------- labelled set (Story 3)

COLUMNS = ["clip", "volunteer", "movement", "camera_angle", "side", "rater_1", "rater_2", "rater_3",
           "consensus_reps", "goniometer_deg"]
ANGLES = ("side", "front", "45")
SIDES = ("left", "right", "bilateral")

# clip-protocol.md's convention table: goniometer degrees -> engine degrees, and which way end range lies in engine
# degrees ("max": the angle grows toward end range). Keyed by the movement without `_right`.
CONVERT: Dict[str, Tuple[Callable[[float], float], str]] = {
    "knee_extension": (lambda g: 180 - g, "max"),
    "squat": (lambda g: 180 - g, "min"),
    "partial_squat": (lambda g: 180 - g, "min"),
    "pushup": (lambda g: 180 - g, "min"),
    "elbow_flexion": (lambda g: 180 - g, "min"),
    "shoulder_flexion": (lambda g: g, "max"),
    "seated_hip_flexion": (lambda g: 180 - g, "min"),
    "hip_abduction": (lambda g: 90 + g, "max"),
    "trunk_flexion": (lambda g: 90 - g, "min"),
}
# Issue #119: these can never count a rep with their current thresholds, so their rep rows carry no weight in the
# decision (analysis-plan.md, Amendment 1). Their end-range angles still count.
REPS_UNUSABLE = ("seated_hip_flexion", "hip_abduction", "trunk_flexion")


def base(movement: str) -> str:
    return movement[:-len("_right")] if movement.endswith("_right") else movement


class LabelError(ValueError):
    pass


def load_labels(path: Path) -> List[dict]:
    """The label rows, checked. Refuses a column the protocol does not list (no names can get in), an unknown
    movement, camera angle or side, a volunteer code not like `V-01`, or a rep count that is not a whole number.
    Each row gains `consensus` (the median of the raters' counts) and `needs_third` (raters 1 and 2 more than one
    rep apart, with no third count)."""
    from src.clinic import video
    known = dict(video.exercises())
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        header = reader.fieldnames or []
        if header != COLUMNS:
            extra = [c for c in header if c not in COLUMNS]
            raise LabelError(f"labels.csv must have exactly the protocol's columns {COLUMNS}"
                             + (f"; not allowed: {extra}" if extra else ""))
        rows = []
        for n, raw in enumerate(reader, 2):
            row = {k: (raw[k] or "").strip() for k in COLUMNS}
            where = f"labels.csv line {n}"
            if not re.fullmatch(r"V-\d{2}", row["volunteer"]):
                raise LabelError(f"{where}: volunteer must be a code like V-01")
            if row["movement"] not in known or row["camera_angle"] not in ANGLES or row["side"] not in SIDES:
                raise LabelError(f"{where}: unknown movement, camera angle or side")
            if not re.fullmatch(r"[\w.-]+\.(mp4|mov|m4v)", row["clip"], re.I):
                raise LabelError(f"{where}: clip must be a file name")
            counts = []
            for k in ("rater_1", "rater_2", "rater_3"):
                if row[k] and not row[k].isdigit():
                    raise LabelError(f"{where}: {k} must be a whole number")
                counts.append(int(row[k]) if row[k] else None)
            given = [c for c in counts if c is not None]
            consensus = statistics.median(given) if given else None
            if row["consensus_reps"] and consensus is not None and float(row["consensus_reps"]) != consensus:
                raise LabelError(f"{where}: consensus_reps is not the median of the raters' counts")
            gonio = None
            if row["goniometer_deg"]:
                try:
                    gonio = float(row["goniometer_deg"])
                except ValueError:
                    raise LabelError(f"{where}: goniometer_deg must be a number")
            row.update(consensus=consensus, goniometer=gonio,
                       needs_third=(counts[0] is not None and counts[1] is not None
                                    and abs(counts[0] - counts[1]) > 1 and counts[2] is None))
            rows.append(row)
    return rows


HOLD = 2 * FPS              # the protocol's 2-second hold
HOLD_MIN_FRAMES = 20        # a window needs this many measured frames
HOLD_SPAN = 10.0            # degrees: the middle 80% of a window's angles within this is a hold


def end_range(angles: Sequence[Optional[float]], direction: str) -> Optional[float]:
    """The engine's median angle over the clip's end-range hold (analysis-plan.md, Amendment 2): of the 2-second
    windows in the second half of the clip with at least 20 measured frames whose middle 80% spans 10 degrees or
    less, the one furthest toward end range."""
    best = None
    for start in range(len(angles) // 2, len(angles) - HOLD + 1):
        window = sorted(a for a in angles[start:start + HOLD] if a is not None)
        if len(window) < HOLD_MIN_FRAMES:
            continue
        cut = len(window) // 10
        middle = window[cut:len(window) - cut]
        if middle[-1] - middle[0] > HOLD_SPAN:
            continue
        median = statistics.median(window)
        if best is None or (median > best if direction == "max" else median < best):
            best = median
    return best


def measure(points: dict, label: dict, engine: Engine) -> dict:
    """One labelled clip through `video.analyze_points` (a throwaway store), and its end-range angle."""
    from analyze import get_angle_from_keypoints, load_config
    from src.clinic import video
    from src.ptlog.store import SessionStore
    payload = {"w": points["w"], "h": points["h"], "frames": points["frames"], "pose_model": engine.name}
    with tempfile.TemporaryDirectory() as tmp:
        with SessionStore(Path(tmp) / "bench.db").open() as store:
            store.add_patient("P-999")
            source = "browser" if engine.browser else engine.kind
            result = video.analyze_points(store, "P-999", label["movement"], None, payload, pose_source=source,
                                          camera_id="benchmark")
    frames, _model = video.frames_from(payload)
    key, _side = video.choose_side(frames, label["movement"])
    idx = load_config("config.yaml")[key].keypoints
    angles = [None if kp is None else get_angle_from_keypoints(kp, idx) for kp in frames]
    convert, direction = CONVERT[base(label["movement"])]
    engine_end = end_range(angles, direction)
    target = convert(label["goniometer"]) if label["goniometer"] is not None else None
    reps = result["reps"]
    consensus = label["consensus"]
    return {"clip": label["clip"], "volunteer": label["volunteer"], "movement": label["movement"],
            "camera_angle": label["camera_angle"], "side_recorded": label["side"], "side_measured": result["side"],
            "model": engine.name, "licence": engine.licence, "browser": engine.browser, "smoke": False,
            "reps": reps, "consensus": consensus, "exact": None if consensus is None else reps == consensus,
            "rep_error": None if consensus is None else abs(reps - consensus),
            "reps_usable": base(label["movement"]) not in REPS_UNUSABLE, "needs_third": label["needs_third"],
            "raters_agree": (label["rater_1"] == label["rater_2"]) if label["rater_1"] and label["rater_2"] else None,
            "goniometer_deg": label["goniometer"], "engine_end_deg": engine_end,
            "angle_error": None if target is None or engine_end is None else abs(engine_end - target),
            "ms_per_frame": points.get("ms_per_frame")}


def labelled_rows(labels: List[dict], points_dir: Path, chosen: Sequence[Engine], clips_dir: Path,
                  log: Callable[[str], None] = print, aigym: bool = False) -> Tuple[List[dict], List[str]]:
    """(rows, clips missing on this computer). A clip with no points and no video is named, never skipped quietly."""
    missing = []
    rows = []
    for label in labels:
        have = [e for e in chosen if cached(points_dir, label["clip"], e).is_file()]
        if len(have) < len(chosen):
            missing.append(label["clip"])
        for engine in have:
            rows.append(measure(json.loads(cached(points_dir, label["clip"], engine).read_text()), label, engine))
        if aigym and (clips_dir / label["clip"]).is_file():
            from analyze import load_config
            from src.clinic import pose_engines
            cfg = load_config("config.yaml")[label["movement"]]
            reps = pose_engines.aigym_reps(clips_dir / label["clip"], cfg.keypoints, cfg.up_angle, cfg.down_angle,
                                           REPO / "models" / "yolo11m-pose.pt")
            rows.append({"clip": label["clip"], "volunteer": label["volunteer"], "movement": label["movement"],
                         "camera_angle": label["camera_angle"], "model": REFERENCE, "reference": True, "smoke": False,
                         "reps": reps, "consensus": label["consensus"]})
    for clip in missing:
        log(f"missing  {clip}: no points for every engine and no video on this computer")
    return rows, missing


# --------------------------------------------------------------------------------------------------------- cli

def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--engines", default="all", help=f"comma-separated, or all (default: {', '.join(DEFAULT_ENGINES)})")
    p.add_argument("--points", type=Path, help="points cache (smoke: tests/fixtures/pose; labelled: "
                                               "data/pose-benchmark/points)")
    p.add_argument("--videos", type=Path, help="clips (smoke: videos/; labelled: data/pose-benchmark/clips)")
    p.add_argument("--make", action="store_true", help="make any missing points file from its clip first")
    p.add_argument("--labels", type=Path, help="run the labelled set from this labels.csv instead of the smoke test")
    p.add_argument("--aigym", action="store_true", help="also count each labelled clip with Ultralytics AIGym")
    p.add_argument("--json", type=Path, help="also write the rows as JSON")
    p.add_argument("--yolo", type=Path, help=argparse.SUPPRESS)       # G2's flag: same as --make --engines yolo11m-pose
    args = p.parse_args(argv)
    chosen = engines(args.engines)
    if args.yolo:
        chosen, args.make = [ENGINES["yolo11m-pose"]], True
    if args.labels:
        points_dir = args.points or BENCH / "points"
        clips_dir = args.videos or BENCH / "clips"
        try:
            labels = load_labels(args.labels)
        except LabelError as err:
            print(f"Refused: {err}", file=sys.stderr)
            return 1
        if args.make:
            ensure_points(points_dir, clips_dir, [r["clip"] for r in labels], chosen)
        rows, missing = labelled_rows(labels, points_dir, chosen, clips_dir, aigym=args.aigym)
        flagged = [r["clip"] for r in labels if r["needs_third"]]
        print(f"{len(rows)} rows from {len(labels) - len(set(missing))} of {len(labels)} clips"
              + (f"; {len(set(missing))} missing" if missing else "")
              + (f"; needs a third count: {', '.join(flagged)}" if flagged else ""))
    else:
        points_dir = args.points or REPO / "tests" / "fixtures" / "pose"
        if args.make:
            missing = ensure_points(points_dir, args.videos or REPO / "videos", list(CLIPS), chosen)
            for clip in missing:
                print(f"missing  {clip}: no video to make points from", file=sys.stderr)
        rows = compare(points_dir, chosen)
        print(table(rows))
    if args.json:
        args.json.write_text(json.dumps(rows, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
