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
- **Volunteers:** at least 3 (5 is better), each recording every movement from every angle: at least 81 clips.

## Labels

- Two people count the reps independently from the video, not live. If they differ by more than one rep, a third
  person counts. The consensus is the median.
- For at least one camera angle per movement per volunteer, a PT or PT student takes a goniometer reading during
  the hold and writes it down.
- **Convention table.** A goniometer reads in anatomical degrees (knee straight = 0°). The engine measures the
  angle at the middle of three COCO-17 points (knee straight ≈ 180°). Before the first recording, one row per
  movement is filled in here from its keypoint triple in `config.yaml`, giving the formula from goniometer to
  engine degrees. The table is not changed after the first engine run.

| Movement | Engine keypoints (from `config.yaml`) | Goniometer → engine |
|---|---|---|
| *(filled in before the first recording)* | | |

## Files

- Clips: `data/pose-benchmark/clips/<volunteer>_<movement>_<angle>_<side>.mp4`, under the git-ignored `data/`
  folder, on the owner's machine only.
- Labels: `specs/022-pose-engines/labels.csv`, committed, with the columns `clip`, `volunteer` (`V-01`…),
  `movement`, `camera_angle`, `side`, `rater_1`, `rater_2`, `rater_3`, `consensus_reps`, `goniometer_deg`. No
  names, faces or dates of birth.
