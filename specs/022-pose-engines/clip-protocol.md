# Clip protocol: the labelled clip set (spec 022, FR-006)

Fixed before the first recording. `tests/fixtures/DEMO_VIDEO_GUIDE.md` covers camera setup in general; this page
covers what the benchmark needs.

## What to record

- **Movements:** the 9 in `config.yaml`: `knee_extension`, `shoulder_flexion`, `seated_hip_flexion`,
  `hip_abduction`, `squat`, `partial_squat`, `pushup`, `elbow_flexion`, `trunk_flexion`. For a left/right pair,
  record the side named in the label (`_right` keys for the right).
- **Camera angles:** side (perpendicular to the movement), front, and 45°. Phone on a stand at hip height, 2 to
  3 m away.
- **Each clip:** 5 reps at a normal pace, then hold end range for 2 seconds. Mix daylight and lamp light across
  volunteers.
- **Volunteers:** 3 (owner's decision D3), each recording every movement from every angle: at least 81 clips.

## Labels

- Two people count the reps independently from the video, not live. If they differ by more than one rep, a third
  person counts. The consensus is the median.
- For at least one camera angle per movement per volunteer, a PT or PT student takes a goniometer reading during
  the hold and writes it down.
- **Convention table.** A goniometer reads in anatomical degrees (knee straight = 0°). The engine measures the
  angle at the middle of three COCO-17 points (knee straight ≈ 180°). Before the first recording, one row per
  movement is filled in here from its keypoint triple in `config.yaml`, giving the formula from goniometer to
  engine degrees. The table is not changed after the first engine run.

Filled in 2026-12-30 from each keypoint triple, and checked by building ideal body points for each movement and
measuring them with the engine's own `calculate_angle`. The goniometer reading is the usual clinical one: 0° at the
anatomical start position.

| Movement (and `_right`) | Engine keypoints | Measured from | Goniometer → engine | `config.yaml` up / down, as goniometer |
|---|---|---|---|---|
| `knee_extension` | hip, knee, ankle | side | engine = 180 − knee flexion | 170 / 90 = 10° / 90° flexion |
| `squat`, `partial_squat` | hip, knee, ankle | side | engine = 180 − knee flexion | 170 / 90 (partial: 120) = 10° / 90° (60°) |
| `pushup` | shoulder, elbow, wrist | side | engine = 180 − elbow flexion | 170 / 90 = 10° / 90° flexion |
| `elbow_flexion` | shoulder, elbow, wrist | side | engine = 180 − elbow flexion | 40 / 170 = 140° / 10° flexion |
| `shoulder_flexion` | hip, shoulder, elbow | side | engine = shoulder flexion | 170 / 20 = 170° / 20° |
| `seated_hip_flexion` | shoulder, hip, knee | side | engine = 180 − hip flexion (trunk upright) | 120 / 90 = 60° / 90°: **unreachable, #119** |
| `hip_abduction` | other hip, hip, knee | front | engine = 90 + hip abduction | 45 / 10: **unreachable, #119** |
| `trunk_flexion` | shoulder, hip, knee | side | engine = 90 − trunk flexion from vertical (seated, thigh level) | 170 / 90: **unreachable, #119** |

Trunk flexion is read with an inclinometer or a goniometer at the hip against vertical, and the reading is written
in `goniometer_deg` like the others.

## Files

- Clips: `data/pose-benchmark/clips/<volunteer>_<movement>_<angle>_<side>.mp4`, under the git-ignored `data/`
  folder, on the owner's machine only.
- Labels: `specs/022-pose-engines/labels.csv`, committed, with the columns `clip`, `volunteer` (`V-01`…),
  `movement`, `camera_angle`, `side`, `rater_1`, `rater_2`, `rater_3`, `consensus_reps`, `goniometer_deg`. No
  names, faces or dates of birth.

## Running the benchmark

Once the clips are in `data/pose-benchmark/clips/` and `labels.csv` is filled in:

```bash
.venv/bin/python -m pip install -r requirements.txt -r requirements-bench.txt
.venv/bin/python -m playwright install chromium
.venv/bin/python scripts/fetch_portal_assets.py --thunder        # MoveNet Lightning and Thunder weights
.venv/bin/python scripts/compare_pose.py --labels specs/022-pose-engines/labels.csv --make --aigym \
    --json data/pose-benchmark/rows.json                         # every engine, every clip; points cached
.venv/bin/python scripts/pose_results.py data/pose-benchmark/rows.json --out specs/022-pose-engines/results.md
```

- `compare_pose.py` refuses a `labels.csv` with any column the protocol does not list, names every clip it cannot
  find, and lists clips whose two raters are more than one rep apart with no third count.
- The YOLO26 weights download into `models/` the first time they are used.
- Making every engine's points for the three demo clips took about 4 minutes on the owner's laptop, so the full
  set of 81 clips should take about 2 hours. A second run reuses the cached points.
