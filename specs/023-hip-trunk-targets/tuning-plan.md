# Tuning plan: hip and trunk targets (spec 023)

Written 31 December 2026, before any of the owner's clips exists on this computer. The only data seen so far is
geometry: ideal body points measured with the engine's own angle function (issue #119). A change to this page
after a clip is opened is a new dated amendment below it; this version is never edited.

## 1. Decision

The owner decides the `up_angle`, `down_angle` and `form_tolerance` of three movements (five exercise keys).
Targets too far out: real reps are not counted, which is today's defect. Targets too close in: half reps and
fidgeting count as reps, and a therapist reads a count the patient did not earn.

## 2. Quantity

Per setting, engine and clip: the number of reps the engine's own tracker (`analyze.ExerciseTracker`, 15 frames a
second, smoothing as configured) counts over the whole clip. Each exercise clip holds exactly 5 full reps and 3
half reps, so the right count is 5. The still clip holds none, so the right count is 0. Nothing else is
estimated: this is a calibration on one person, not a comparison of engines.

## 3. How the units got here

One volunteer, V-01: the owner, a healthy adult, filming themself on one phone in one room, following
`filming.md`. Not a patient, and not chosen at random. The clips are made for this purpose, so no clip is picked
by its result: every clip named in `filming.md` is used, and a clip that was filmed wrongly is re-filmed whole,
for a stated reason, before its count is looked at.

## 4. Routes

**Plain:** the geometry targets, which keep the clinical meaning the old numbers were aiming for (45° of hip
abduction, a knee lift to 120° of hip flexion, a 45° forward bend). Expected: the knee lift and the forward bend
count 5; the leg raise may count fewer, because it needs 35° and a comfortable raise is often 30° to 40°.

**Careful:** every setting on this grid, in engine degrees, with the tolerance shown:

| Movement | `up_angle` | `down_angle` | `form_tolerance` | Geometry start |
|---|---|---|---|---|
| `hip_abduction` | 120, 125, 130, 135, 140, 145 | 95, 100, 105 | 10 | 135 / 100 |
| `seated_hip_flexion` | 55, 60, 65, 70, 75 | 85, 90, 95 | 10 | 60 / 90 |
| `trunk_flexion` | 85, 90, 95 | 40, 45, 50, 55, 60 | 10 | 90 / 45 |

- **A setting passes** when, with both MoveNet Lightning and YOLO11m, every exercise clip of the movement (both
  sides where there are two) counts exactly 5, and the still clip in the matching posture counts exactly 0.
- **The choice:** of the passing settings, take the median passing value of the target the rep has to reach
  (`up_angle` for the two hip movements, `down_angle` for the forward bend); then, with that fixed, the median
  passing value of the other. With an even number of values, the one nearer the geometry start.
- The body points are each engine's own (022's points makers), scaled as the app scales them.

## 5. What would change the call

- **The plain route fails and the careful one passes** (for example the leg raise counts 3 of 5 at 135 / 100 and 5
  of 5 at 125 / 100): the careful route's choice ships.
- **No setting passes** (for example the best setting counts 5, 5, 4, 5 across the four leg-raise runs, or the
  half reps reach within 5° of the full ones): nothing ships from the clips. The counts for the nearest setting
  go to the owner, and the geometry targets ship as the fallback (FR-003).
- **The two engines need different settings** (no setting passes for both, but each has one that passes alone):
  the setting that passes for MoveNet Lightning ships, because patients use it, and the gap is reported.
- **Check on the careful route:** the chosen setting is then run through the app's own video analysis
  (`video.analyze_points`), which must also count 5 and 0 and measure the side filmed. If it does not, the two
  paths differ and that is fixed before anything ships.
- **Known-answer gate before any clip:** ideal body points built from the geometry (5 reps to the geometry
  target, then 3 to half of it) must count 5 at the geometry start of each movement, and 0 with today's values.

## 6. Limits known now

One healthy adult on one phone: the result says these targets count that person's reps, not that they suit a
patient ten weeks after a hip replacement, whose comfortable raise may be 20°. A patient who does not reach the
target gets partial reps, by the engine's design. The values stay provisional until a physical therapist
confirms them. Clothing, lighting and camera height are not varied.

## Gate result, 31 December 2026 (no clip involved)

The known-answer gate in section 5 was run on ideal body points: 5 full reps with a hold on the fifth, then 3
half reps, and a still stretch.

| Movement | Today's values | Geometry start | Geometry start with 4° of noise (3 runs) | Still |
|---|---|---|---|---|
| `hip_abduction` | 0 | 5 | 5, 5, 5 | 0 |
| `seated_hip_flexion` | 0 | 5 | 5, 5, 5 | 0 |
| `trunk_flexion` | 0 | 5 | 5, 5, 5 | 0 |
