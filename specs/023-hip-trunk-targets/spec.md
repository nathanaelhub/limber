# Feature Specification: Hip and Trunk Movements That Count

**Feature Branch**: `023-hip-trunk-targets`

**Created**: 2026-12-31

**Status**: Approved 2026-12-31 (the owner approved the plan that sets this spec's scope, its rule and its
fallback). Depends on 022 (pose engines: the shared pipeline and `analysis-plan.md`).

**Input**: Issue #119. Three movements can never count a rep, whichever pose engine measures them, because their
`config.yaml` targets lie outside the angles the engine measures for the movement:

| Exercise (and `_right`) | Engine angle for the movement | `config.yaml` up / down today | Reps counted of 5 |
|---|---|---|---|
| `hip_abduction` | legs together 90°, 45° out 135° (engine = 90 + abduction) | 45 / 10 | 0 |
| `seated_hip_flexion` | thigh level 90°, knee lifted 60° (engine = 180 − hip flexion) | 120 / 90 | 0 |
| `trunk_flexion` | sitting upright 90°, bent forward 45° (engine = 90 − forward bend) | 170 / 90 | 0 |

Hip abduction is the only exercise in the lead demo patient's program (P-021), so a patient who tries it sees
0 reps. The owner chose to film the three movements so the new targets are set on real movement, with targets
from the geometry as the fallback.

A second defect was found while writing this spec. For a left/right exercise, video analysis measures "the side
the camera saw better" (019, issue #24). From the front both legs are seen equally well, so the choice is close
to a coin flip: on the G2 clips the two sides' visibility differs by 0.001 to 0.017, against 0.05 to 0.23 on the
side-on push-up clip the rule was written for. A hip abduction clip is filmed from the front, so the standing leg
can be the one measured.

## Constitution Check (v1.5.2)

| Rule | This feature |
|------|--------------|
| I. Engine is a dependency | This is the approved spec Principle I asks for before a threshold changes. It names the change: `up_angle`, `down_angle` and `form_tolerance` of five exercise keys, and nothing else in `config.yaml`. The state machine, smoothing and form checks are untouched. Each change ships with a regression test that fails before it. |
| II. One canonical record | No schema change. Sets already recorded keep the targets stored with them. |
| III. Privacy | The owner's clips show a person, so they stay in the git-ignored `data/pose-benchmark/tuning/` on the owner's computer and are never committed. Only the chosen numbers and the counts are. |
| IV. Test-first | Ideal and noisy body points for each movement must count 5 of 5 (today 0 of 5); half reps must not count; a front-view pair must measure the moving side. |
| V. Simplicity | No new dependency. The tuning script reuses 022's points makers. |

## User Scenarios & Testing *(mandatory)*

### User Story 1 - A Side Leg Raise Counts (Priority: P1)

A patient with hip abduction in their program stands in front of the phone and raises the leg to the side five
times. Limber counts five.

**Independent Test**: Ideal body points for five leg raises to 45° count 5 for `hip_abduction` and
`hip_abduction_right`; the same for a knee lift (`seated_hip_flexion`, both sides) and a seated forward bend
(`trunk_flexion`).

**Acceptance Scenarios**:
1. **Given** a full rep of each of the three movements, **When** it is measured, **Then** it counts as one rep.
2. **Given** a half rep (about half the height), **Then** it does not count as a rep. It may be recorded as a
   partial rep.
3. **Given** someone standing or sitting still, **Then** no rep is counted.
4. **Given** any other exercise, **Then** its counts, range of motion and form score are unchanged.

### User Story 2 - The Leg That Moved Is the Leg Measured (Priority: P1)

A therapist analyses a front-view clip of a left leg raise. Limber measures the left leg, whichever side was
chosen in the form, and says so.

**Independent Test**: Body points where one leg moves through 40° and the other stays still measure the moving
leg for either chosen side; the side-on push-up clip still swaps to the visible arm as in 019.

**Acceptance Scenarios**:
1. **Given** a left/right exercise where one side's angle moved at least twice as far as the other's, **When**
   the clip is analysed, **Then** the side that moved is measured, and the session says "Measured the left side,
   which moved; the right side you chose stayed still."
2. **Given** both sides moved alike (push-ups, both legs extending), **Then** the side the camera saw better is
   measured, as today.

## Requirements *(mandatory)*

- **FR-001**: `config.yaml` gets new `up_angle`, `down_angle` and `form_tolerance` for `hip_abduction`,
  `hip_abduction_right`, `seated_hip_flexion`, `seated_hip_flexion_right` and `trunk_flexion`, chosen by the rule
  in `tuning-plan.md`. A left/right pair shares one set of values. The comments beside them give the goniometer
  meaning (for example "135 = 45° out to the side").
- **FR-002**: The rule in `tuning-plan.md` is committed before any of the owner's clips is opened. A change after
  that is a dated amendment; the first version is never edited.
- **FR-003**: If the clips are not on the owner's computer five days before the showing, or no setting passes the
  rule, the geometry targets ship instead: 135 / 100, 60 / 90 and 90 / 45, each with a tolerance of 10. Either
  way the values are marked in `config.yaml` as provisional until a physical therapist confirms them.
- **FR-004**: `scripts/seed_demo.py` takes each exercise's targets from the catalogue instead of its own copy, so
  the demo's seeded sets carry the new values.
- **FR-005**: Side choice (`src/clinic/video.py`, `choose_side`): of a left/right pair, the side whose angle
  moved at least twice as far is measured (the middle 90% of its angle over the clip, with at least 10° of
  movement); otherwise the side the camera saw better, as today. The session records why the side was chosen.
- **FR-006**: 022's benchmark stops leaving these movements' rep counts out: `REPS_UNUSABLE` becomes empty, with
  a dated Amendment 3 in `specs/022-pose-engines/analysis-plan.md`. V-01, the owner, is the tuning volunteer and
  stays out of every engine decision, as that plan's section 3 already says.
- **FR-007**: The How it works page and `docs/UPDATES.md` show the new targets. Nothing else a patient or
  therapist sees changes.

## Success Criteria *(mandatory)*

- **SC-001**: Ideal body points for each of the five keys count 5 of 5 reps (today 0 of 5), 0 of 3 half reps, and
  0 reps while still.
- **SC-002**: On the owner's clips, both MoveNet Lightning and YOLO11m count exactly 5 on every exercise clip and
  0 on the still clip, through the app's own video analysis, and measure the side that was filmed.
- **SC-003**: `scripts/compare_pose.py --json` on the G2 clips is identical before and after.
- **SC-004**: On the hosted demo, a patient camera session of P-021's hip abduction counts the reps and reaches
  the therapist.

## Out of Scope

- A physical therapist's confirmation of the values (needed before a real patient; tracked in #119's follow-up).
- Any other exercise's targets, the form checks for these movements, and standing trunk flexion.
- The engine comparison itself (022), which needs its own three volunteers.
