# Feature Specification: Pose Engines — One Pipeline and a Real Benchmark

**Feature Branch**: `022-pose-engines`

**Created**: 2026-12-30

**Status**: Approved 2026-12-30 with decisions D1 to D3 (below); D4 waits for the results. Depends on 007 (browser pose, origin
D2), 019 (the clinic app's video analysis, gate G2) and 020 (the hosted demo).

**Input**: On 30 December 2026 the owner asked how Ultralytics YOLO can make Limber good enough to sell to a real
physical therapist, and chose **test first, decide later** for the YOLO licence question. Today:
- The clinic computer runs YOLO11m-pose on the server (`analyze.main`). The hosted demo runs MoveNet Lightning in
  the therapist's browser (019 G2, `specs/019-clinic-app/research-g2.md`).
- The two paths do not produce the same session. The YOLO path skips side choice, form checks, target reps and the
  camera notes, runs at the clip's own frame rate, and saves no `pose_model` (`src/clinic/video.py:186-223`,
  `analyze.py:897-936`). So the G2 "YOLO" figures, which replayed YOLO points through the browser path, are not
  what a therapist using the clinic computer actually gets.
- The YOLO path follows the first person detected (`analyze.py:917-925`). In a home video, a family member
  walking past can take over the count.
- The only accuracy evidence is three Ultralytics demo clips with hand-counted reps (4, 4, 3) and no angle
  labels. The two models already disagree by up to 21° on push-up range of motion, and nothing says which is
  right.
- Two form checks can never fire: knee hyperextension above 185° (`src/form_assessment.py:97`, `:646`) and push-up
  hip sag above 190° (`:971`), because the angle function returns 0–180°. The `settings:` block in `config.yaml`
  (confidence, smoothing, model) is never read; 0.3 and 5 are hardcoded.

This feature makes every pose engine produce the same session, measures the engines on a labelled clip set, and
records which engine Limber should use where. Analysing the clips patients upload is a follow-up spec that uses
the engine this one chooses.

## Constitution Check (v1.5.2)

| Rule | This feature |
|------|--------------|
| I. Engine is a dependency | `analyze.py`'s control flow is not edited. The clinic computer's YOLO analysis gets a small adapter in `src/clinic/` that produces 17-point frames and hands them to the existing `analyze_points`. The two dead form checks and the unread settings are named here as engine changes, and each fix (D2) gets a regression test that fails before it and passes after it. Thresholds do not change. |
| II. One canonical record | No schema change. Each session already carries `source_extras`; it gains the same `pose_model` and `pose_source` fields on both paths. `SessionStore` stays the only writer. |
| III. Privacy | Volunteer clips show people, so they never leave the owner's machine and are never committed. Only the label file (volunteer codes like `V-01`, no names) and the derived numbers are committed. No new network flow: the benchmark runs locally, and the hosted demo is unchanged until D4. |
| IV. Test-first | Each user story starts with a failing test: the YOLO path's session fields, the person lock on a two-person fixture, the benchmark's engine list, and each D2 fix. |
| V. Simplicity | No new runtime dependency for the hosted demo. The benchmark's extra engines (YOLO26, RTMPose) are development-only, listed in a separate requirements file. `docs/UPDATES.md` gets one entry per story. |
| Logic in `src/` | The adapter and the person lock live in `src/clinic/`; `scripts/compare_pose.py` only drives them. |

## User Scenarios & Testing *(mandatory)*

### User Story 1 - The Same Clip Gives the Same Kind of Session on Either Engine (Priority: P1)

A therapist analyses a push-up clip on the clinic computer (YOLO) and the same clip on the hosted demo (MoveNet).
Both sessions show the side measured and why, the form notes, reps against the prescribed target, the camera
notes, and which pose model measured them.

**Why this priority**: Today the clinic computer's analysis is the less informative one, although its model is
the larger one. A buyer comparing the two would see two different products.

**Independent Test**: Run one fixture clip through both paths; the two sessions carry the same set of fields and
both record their `pose_model`.

**Acceptance Scenarios**:
1. **Given** a clip and the exercise "Push-Up (Right Arm)", **When** the clinic computer analyses it with YOLO,
   **Then** the session shows "Side measured: …", the form notes, reps against target, the camera notes, and
   `pose_model: yolo11m-pose`.
2. **Given** sessions measured by two different pose models for one patient and exercise, **When** the patient or
   the therapist views the trend, **Then** they are never drawn as one series (007 D2 still holds).

### User Story 2 - Limber Follows the Patient, Not Whoever Walks Past (Priority: P1)

A patient's partner walks behind them halfway through a clip. The analysis keeps counting the patient and notes
that someone else was in view.

**Why this priority**: Home clips are the next feature, and they rarely have an empty room.

**Independent Test**: A two-person fixture clip gives one continuous track for the person nearest the camera.

**Acceptance Scenarios**:
1. **Given** a clip with two people, **When** YOLO analyses it, **Then** one tracked person is measured for the
   whole clip (Ultralytics tracking), chosen as the largest person over the clip, and the session notes
   "Someone else was in the video; Limber followed the person nearest the camera."
2. **Given** a clip with one person, **Then** nothing changes and no note is added.

### User Story 3 - A Labelled Clip Set and a Benchmark Anyone Can Rerun (Priority: P1)

The owner records volunteers doing the catalog's movements, two people count the reps, and for a subset a
goniometer reading is taken at end range. One command reruns every engine on every clip and writes the results.

**Why this priority**: Without labels no engine choice, licence purchase or accuracy claim can be justified to a
clinic.

**Independent Test**: With the committed label file and the local clips, `scripts/compare_pose.py` reproduces
every number in `results.md`.

**Acceptance Scenarios**:
1. **Given** the clip folder and `labels.csv`, **When** the benchmark runs, **Then** each engine × clip row
   reports reps against the consensus count, the end-range angle against the goniometer reading where taken,
   the side chosen against the side recorded, and milliseconds per frame.
2. **Given** a clip folder missing on the machine, **Then** the benchmark says which clips are missing and runs
   on the rest, never silently on fewer.

### User Story 4 - The Engine Decision Is Written Down With Its Numbers (Priority: P2)

The owner reads one page saying which engine the hosted demo and the clinic computer should use, with the figures
and ranges behind it and the licence cost it implies.

**Independent Test**: `results.md` names a decision for each place and the pre-registered rule it followed.

## Requirements *(mandatory)*

- **FR-001**: An adapter in `src/clinic/` turns a clip into COCO-17 frames at 15 fps with any supported engine,
  and the clinic computer's video analysis passes them to `analyze_points`. `analyze.main` keeps working for the
  command line.
- **FR-002**: `analyze_points` takes the pose source and model as parameters (today `video.py:140-141` hardcodes
  the browser); every analysed session records both.
- **FR-003**: Sessions measured by different pose models are never compared in one trend. Existing sessions keep
  their origin.
- **FR-004**: Person lock: with more than one person detected, YOLO analysis uses Ultralytics tracking and keeps
  the largest track over the clip; the session gets the note in Story 2. Engines without tracking report that the
  lock is unavailable instead of guessing.
- **FR-005**: `scripts/compare_pose.py` takes a list of engines instead of its two hardcoded models
  (`compare_pose.py:100-101`). The default list is D1. Each row records the engine's licence.
- **FR-006**: The labelled clip set follows `clip-protocol.md` (in this folder): the 9 movements in `config.yaml`,
  each from the side, the front and 45°, by 3 volunteers (D3; at least 81 clips), with one 2-second hold at
  end range per clip. Clips live in a git-ignored folder on the owner's machine.
- **FR-007**: `labels.csv` (committed) holds per clip: volunteer code, movement, camera angle, side, each rater's
  rep count, the consensus count, and the goniometer reading at the hold where one was taken. No names, no faces,
  no dates of birth.
- **FR-008**: Each volunteer signs the one-page consent in `consent.md` before recording: what is recorded, that
  the clips stay on the owner's machine, what they are used for, and that they are deleted on request.
- **FR-009**: `analysis-plan.md` is committed before any engine runs on the new clips. A change after that is a
  new dated amendment that says what was seen and why; the first version is never edited.
- **FR-010**: The three Ultralytics demo clips stay as a smoke test only; they were seen in G2 and do not count
  toward the decision.
- **FR-011**: The two form checks that cannot fire and the unread `settings:` block are fixed as D2 decides, each
  with a regression test that fails before the fix.
- **FR-012**: The hosted demo is unchanged by this feature. Changing its engine is a separate, spec'd step after
  D4.

## Owner Decisions

- **D1 — Engines compared. Decided 2026-12-30: the full list.** MoveNet Lightning (hosted today), MoveNet Thunder
  (same browser runtime, Apache-2.0), YOLO11m-pose (clinic today), YOLO26-pose n/s/m (Ultralytics, January 2026,
  AGPL-3.0), and RTMPose through `rtmlib` (Apache-2.0) as the free-licence comparator. Ultralytics' `AIGym` rep
  counter (`analyze.py:1314`) is reported beside them as a second opinion on counting, not as a candidate.
- **D2 — The two dead form checks. Decided 2026-12-30: (a) remove them now.** A signed knee and hip angle, which
  would let hyperextension and hip sag be seen, is a later spec if a PT asks for it.
- **D3 — Labels. Decided 2026-12-30:** a PT or PT student from the professor's contacts takes the goniometer
  readings; 3 volunteers (at least 81 clips).
- **D4 — After the results.** The licence route: an Ultralytics Enterprise licence (price on request), a licensed
  reseller, or the best Apache-licensed engine if it is within the decision margin of YOLO.

## Found While Writing the Convention Table

Three movements can never count a rep with their current `config.yaml` thresholds, whichever engine measures them:
hip abduction, seated hip flexion and seated trunk flexion (issue #119, with the geometry check). This does not
change this feature: their clips are still recorded, since the labels are ground truth either way, and their
thresholds are fixed in #119's own change, not here (thresholds are out of scope below). Until then their rep
counts are reported but left out of the engine decision; their end-range angles still count (`analysis-plan.md`,
Amendment 1).

## Success Criteria *(mandatory)*

- **SC-001**: One clip analysed by both paths gives sessions with the same fields, each naming its pose model.
- **SC-002**: The two-person fixture is tracked as one person for at least 95% of its frames.
- **SC-003**: The benchmark reproduces every figure in `results.md` with one command.
- **SC-004**: `results.md` records a decision for the hosted demo and the clinic computer, with the figures,
  ranges and the pre-registered rule that produced it.

## Out of Scope

- Analysing the clips patients upload (the follow-up spec, using the engine chosen here).
- YOLO in the browser or on Vercel (rejected in 007 and 020: AGPL weights in browsers, the 4.5 MB request limit,
  cold starts), unless D4 buys a licence and a later spec reopens it.
- Changing any threshold in `config.yaml`.
- Real patients. Volunteers are healthy adults recorded with consent; the hosted demo stays simulated-only.
