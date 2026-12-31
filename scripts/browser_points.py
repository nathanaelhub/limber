#!/usr/bin/env python3
"""MoveNet body points from a clip, in headless Chrome, as the therapist's browser finds them (spec 022, FR-005).

The clip plays slowly and MoveNet runs on the frame shown every 1/15 s of clip time, with no flip and no smoothing:
the clinic page's method (`interfaces/clinic_static/video.js`) and G2's. Seeking a paused video is not used: G2
found it reads the same frame over and over.

When the model is slower than the player, a 1/15 s step can be skipped and filled with the last pose: on this
laptop, Lightning at quarter speed skipped up to 38 of 111 steps and Thunder skipped 12 even at 0.1x. So the page
pauses on the frame shown while the model reads it, then plays on; the clip is never seeked. The page still counts
every filled step; any at all, and the clip is read again at half the speed, down to Chrome's slowest (0.0625x),
after which the script stops rather than write points with gaps.

    .venv/bin/python scripts/fetch_portal_assets.py --thunder        # once: Lightning and Thunder weights
    .venv/bin/python scripts/browser_points.py --model lightning clip.mp4 --out clip.mp4.movenet.json
    .venv/bin/python scripts/browser_points.py --model thunder clip.mp4 --out clip.mp4.movenet-thunder.json

Needs `requirements-bench.txt` (Playwright) and `playwright install chromium`. Runs only on this computer: the
page, the clip and the weights are served from 127.0.0.1 and nothing is sent anywhere.
"""

from __future__ import annotations

import argparse
import functools
import http.server
import json
import shutil
import sys
import tempfile
import threading
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
LIGHTNING = REPO / "interfaces" / "portal_static" / "vendor"
THUNDER = REPO / "data" / "pose-benchmark" / "vendor" / "thunder"
MODELS = {"lightning": ("SINGLEPOSE_LIGHTNING", "movenet-lightning-4"),
          "thunder": ("SINGLEPOSE_THUNDER", "movenet-thunder-4")}
STEP = 1 / 15

PAGE = """<!doctype html><meta charset="utf-8"><title>browser points</title>
<script src="vendor/tf-core.min.js"></script><script src="vendor/tf-converter.min.js"></script>
<script src="vendor/tf-backend-webgl.min.js"></script><script src="vendor/pose-detection.min.js"></script>
<video id="v" muted playsinline></video><canvas id="c"></canvas>
<script>
window.run = async (modelType, modelUrl, rate, step) => {
  await tf.setBackend("webgl"); await tf.ready();
  const det = await poseDetection.createDetector(poseDetection.SupportedModels.MoveNet,
    { modelType: poseDetection.movenet.modelType[modelType], modelUrl, enableSmoothing: false });
  const video = document.getElementById("v"), canvas = document.getElementById("c");
  video.src = "clip.mp4";
  await new Promise((ok, bad) => { video.addEventListener("loadeddata", ok, { once: true });
    video.addEventListener("error", () => bad(new Error("this browser can't play the clip")), { once: true }); });
  canvas.width = video.videoWidth; canvas.height = video.videoHeight;
  const ctx = canvas.getContext("2d");
  const compact = (kps) => kps.flatMap(k => [Math.round(k.x * 10) / 10, Math.round(k.y * 10) / 10,
                                             Math.round(k.score * 100) / 100]);
  const frames = []; const ms = []; let next = 0; let filled = 0;
  video.playbackRate = rate;
  await new Promise((resolve) => {
    const onFrame = async (_now, meta) => {
      if (meta.mediaTime + 1e-6 >= next) {
        video.pause();                  // hold the frame shown while the model reads it (no seeking: see above)
        ctx.drawImage(video, 0, 0);
        const t0 = performance.now();
        const poses = await det.estimatePoses(canvas, { flipHorizontal: false });
        ms.push(performance.now() - t0);
        if (!video.ended) video.play();
        const k = poses.length ? compact(poses[0].keypoints) : null;
        let pushed = 0;
        while (next <= meta.mediaTime + 1e-6) { frames.push(k); next += step; pushed += 1; }
        filled += Math.max(0, pushed - 1);
      }
      if (!video.ended) video.requestVideoFrameCallback(onFrame);
    };
    video.addEventListener("ended", resolve, { once: true });
    video.requestVideoFrameCallback(onFrame);
    video.play();
  });
  ms.sort((a, b) => a - b);
  return { w: video.videoWidth, h: video.videoHeight, frames, ms_per_frame: ms[Math.floor(ms.length / 2)] || null,
           duration: video.duration, filled };
};
</script>"""


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args) -> None:
        pass


def serve(root: Path):
    handler = functools.partial(Quiet, directory=str(root))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


RATE = 0.25
SLOWEST = 0.0625            # Chrome's slowest playback rate


def points(clip: Path, model: str = "lightning", rate: float = RATE) -> dict:
    """{w, h, fps, model, frames, ms_per_frame, rate} for the clip, MoveNet `model` in headless Chrome, with no
    skipped step (see the module note)."""
    while True:
        result = read(clip, model, rate)
        if not result["filled"]:
            return result
        if rate / 2 < SLOWEST:
            raise SystemExit(f"{clip.name}: {result['filled']} steps were skipped even at {rate}x; not written.")
        print(f"{clip.name}: {result['filled']} steps skipped at {rate}x, reading again at {rate / 2}x", file=sys.stderr)
        rate /= 2


def read(clip: Path, model: str, rate: float) -> dict:
    from playwright.sync_api import sync_playwright
    model_type, name = MODELS[model]
    weights = LIGHTNING / "lightning" if model == "lightning" else THUNDER
    if not (LIGHTNING / "pose-detection.min.js").is_file() or not (weights / "model.json").is_file():
        raise SystemExit("The pose files are missing: run scripts/fetch_portal_assets.py --thunder first.")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "vendor").symlink_to(LIGHTNING, target_is_directory=True)
        (root / "weights").symlink_to(weights, target_is_directory=True)
        shutil.copyfile(clip, root / "clip.mp4")
        (root / "index.html").write_text(PAGE)
        server = serve(root)
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(headless=True, args=["--autoplay-policy=no-user-gesture-required",
                                                                  "--use-angle=metal", "--enable-gpu"])
                page = browser.new_page()
                page.goto(f"http://127.0.0.1:{server.server_port}/index.html")
                result = page.evaluate("([t, u, r, s]) => window.run(t, u, r, s)",
                                       [model_type, "weights/model.json", rate, STEP])
                browser.close()
        finally:
            server.shutdown()
    return {"clip": clip.name, "w": result["w"], "h": result["h"], "fps": 15, "model": name,
            "frames": result["frames"], "ms_per_frame": result["ms_per_frame"], "rate": rate,
            "filled": result["filled"]}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("clip", type=Path)
    p.add_argument("--model", choices=sorted(MODELS), default="lightning")
    p.add_argument("--rate", type=float, default=RATE, help="playback speed to start at (default 0.25)")
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args(argv)
    if not args.clip.is_file():
        print(f"No clip at {args.clip}", file=sys.stderr)
        return 1
    args.out.write_text(json.dumps(points(args.clip, args.model, args.rate)))
    print(f"{args.out}: {args.model}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
