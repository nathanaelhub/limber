"""Pose engines that run on this computer (spec 022, FR-001).

Each engine turns a clip into the same body points the therapist's browser sends: one frame every 1/15 s, each
frame the 17 COCO points as 51 numbers (x, y in pixels, then confidence), or None when no person was found. The
points then go through `video.analyze_points`, the one pipeline every engine shares, so the pose model is the only
difference between two sessions of the same clip.

Ultralytics and OpenCV are imported only when an engine runs: the hosted demo never runs one.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

FPS = 15


def model_name(weights) -> str:
    """The name a session records for a weights file: `models/yolo11m-pose.pt` -> `yolo11m-pose`."""
    return Path(str(weights)).stem


def sampled_frames(path, fps: int = FPS) -> Iterator[Tuple[Any, int, int]]:
    """(image, width, height) for one frame every 1/fps s of the clip, by its own timestamps."""
    import cv2
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise ValueError("The clip could not be opened.")
    src_fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    w, h = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    i, next_t = 0, 0.0
    try:
        while True:
            ok, img = cap.read()
            if not ok:
                break
            t = i / src_fps
            i += 1
            if t + 1e-9 < next_t:
                continue
            next_t += 1 / fps
            yield img, w, h
    finally:
        cap.release()


def flat(rows) -> List[float]:
    """17 rows of (x, y, confidence) as the 51 rounded numbers the browser sends."""
    return [round(float(v), 2) for row in rows for v in row]


OTHERS_SHARE = 0.10        # someone else in view for at least this share of the clip gets the note


def pick_track(detections: List[List[Tuple[int, float]]]) -> Tuple[set, bool]:
    """(the patient's track ids, whether someone else was in view) from each frame's (track id, box area) pairs.

    The patient is the track with the largest box area summed over the clip: nearest the camera, for longest (spec
    022, FR-004). A tracker can give one person a new id after they are hidden for a moment; a track that is never
    in the same frame as the patient's is taken as the patient's too, largest first. Anyone else seen beside the
    patient in at least 10% of the frames is "someone else in view"; a brief walk-past is not."""
    total: Dict[int, float] = {}
    frames_of: Dict[int, set] = {}
    for n, frame in enumerate(detections):
        for tid, area in frame:
            total[tid] = total.get(tid, 0.0) + area
            frames_of.setdefault(tid, set()).add(n)
    if not total:
        return set(), False
    order = sorted(total, key=lambda t: (-total[t], t))
    patient, covered = {order[0]}, set(frames_of[order[0]])
    for tid in order[1:]:
        if not frames_of[tid] & covered:
            patient.add(tid)
            covered |= frames_of[tid]
    beside = sum(1 for frame in detections
                 if any(t in patient for t, _ in frame) and any(t not in patient for t, _ in frame))
    return patient, beside >= OTHERS_SHARE * len(detections)


def yolo_frames(path, weights, fps: int = FPS) -> Dict[str, Any]:
    """YOLO body points at 15 frames a second, for one person followed through the clip (Ultralytics tracking,
    ByteTrack). In a frame where the tracker has not given anyone an id yet, the most confident person is used."""
    from ultralytics import YOLO
    model = YOLO(str(weights))
    per_frame: List[List[Tuple[Optional[int], float, List[float], float]]] = []
    w = h = 0
    ms: List[float] = []
    for img, w, h in sampled_frames(path, fps):
        t0 = time.perf_counter()
        result = model.track(img, persist=True, tracker="bytetrack.yaml", verbose=False)[0]
        ms.append((time.perf_counter() - t0) * 1000)
        kp, boxes = result.keypoints, result.boxes
        people = []
        if kp is not None and kp.data.shape[0] and boxes is not None and len(boxes):
            ids = boxes.id.int().tolist() if boxes.id is not None else [None] * len(boxes)
            for i, (bw, bh) in enumerate(boxes.xywh[:, 2:4].tolist()):
                people.append((ids[i], bw * bh, flat(kp.data[i].tolist()), float(boxes.conf[i])))
        per_frame.append(people)
    patient, others = pick_track([[(t, a) for t, a, _, _ in people if t is not None] for people in per_frame])
    frames: List[Optional[List[float]]] = []
    for people in per_frame:
        mine = [p for p in people if p[0] in patient]
        untracked = [p for p in people if p[0] is None]
        pool = mine or (untracked if not any(p[0] is not None for p in people) else [])
        frames.append(max(pool, key=lambda p: p[3])[2] if pool else None)
    ms.sort()
    return {"w": w, "h": h, "frames": frames, "pose_model": model_name(weights), "fps": fps,
            "person_lock": "tracked", "others_in_view": others, "ms_per_frame": ms[len(ms) // 2] if ms else None}


def rtmpose_frames(path, mode: str = "balanced", fps: int = FPS) -> Dict[str, Any]:
    """RTMPose body points (rtmlib, Apache-2.0; benchmark only, spec 022 D1) at 15 frames a second: the person with
    the largest body-point box in each frame, since rtmlib does not track. Its scores are SimCC confidences, which
    can exceed 1; the frame check clamps them to 0-1, as for every engine."""
    import numpy as np
    from rtmlib import Body
    body = Body(mode=mode, backend="onnxruntime", device="cpu", to_openpose=False)
    frames: List[Optional[List[float]]] = []
    ms: List[float] = []
    w = h = 0
    for img, w, h in sampled_frames(path, fps):
        t0 = time.perf_counter()
        keypoints, scores = body(img)
        ms.append((time.perf_counter() - t0) * 1000)
        if keypoints is None or len(keypoints) == 0:
            frames.append(None)
            continue
        areas = [float(np.ptp(k[:, 0]) * np.ptp(k[:, 1])) for k in keypoints]
        i = int(np.argmax(areas))
        frames.append(flat(np.column_stack([keypoints[i], scores[i]]).tolist()))
    ms.sort()
    return {"w": w, "h": h, "frames": frames, "pose_model": f"rtmpose-{mode}", "fps": fps,
            "person_lock": "unavailable", "ms_per_frame": ms[len(ms) // 2] if ms else None}


def aigym_reps(path, kpts, up_angle: float, down_angle: float, weights) -> Optional[int]:
    """Ultralytics' own rep counter (`solutions.AIGym`) over the whole clip: a second opinion on counting, reported
    beside the engines, never a candidate (spec 022 D1). Its angles are its own, not the engine's."""
    import cv2
    from ultralytics import solutions
    gym = solutions.AIGym(model=str(weights), kpts=list(kpts), up_angle=float(up_angle), down_angle=float(down_angle),
                          show=False, verbose=False)
    cap = cv2.VideoCapture(str(path))
    count = None
    try:
        while True:
            ok, img = cap.read()
            if not ok:
                break
            result = gym(img)
            counts = getattr(result, "workout_count", None)
            if counts:
                count = max(int(c) for c in (counts if isinstance(counts, (list, tuple)) else [counts]))
    finally:
        cap.release()
    return count
