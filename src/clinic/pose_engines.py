"""Pose engines that run on this computer (spec 022, FR-001).

Each engine turns a clip into the same body points the therapist's browser sends: one frame every 1/15 s, each
frame the 17 COCO points as 51 numbers (x, y in pixels, then confidence), or None when no person was found. The
points then go through `video.analyze_points`, the one pipeline every engine shares, so the pose model is the only
difference between two sessions of the same clip.

Ultralytics and OpenCV are imported only when an engine runs: the hosted demo never runs one.
"""

from __future__ import annotations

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


def yolo_frames(path, weights, fps: int = FPS) -> Dict[str, Any]:
    """YOLO body points at 15 frames a second: the most confident person in each frame."""
    from ultralytics import YOLO
    model = YOLO(str(weights))
    frames: List[Optional[List[float]]] = []
    w = h = 0
    for img, w, h in sampled_frames(path, fps):
        result = model(img, verbose=False)[0]
        kp = result.keypoints
        if kp is None or kp.data.shape[0] == 0:
            frames.append(None)
            continue
        best = int(result.boxes.conf.argmax()) if result.boxes is not None and len(result.boxes) else 0
        frames.append(flat(kp.data[best].tolist()))
    return {"w": w, "h": h, "frames": frames, "pose_model": model_name(weights), "fps": fps}
