# Analysis plan: which pose engine, where (spec 022)

Written 30 December 2026, before any clip in the labelled set exists and before any engine has run on one
(FR-009). The only results seen so far are G2's three Ultralytics demo clips, which do not count toward this
decision (FR-010). A change to this page after the first engine run is a new dated amendment below it; this
version is never edited.

## 1. Decision

The owner decides: (a) the hosted demo's engine (MoveNet Lightning stays, or another browser-capable engine
replaces it); (b) the clinic computer's engine (YOLO11m-pose stays, or another replaces it); (c) whether to pay for
an Ultralytics licence. Switching to an engine that is not better costs a licence fee, recalibration risk and a
break in every patient's trend (a new origin). Keeping a worse engine shows therapists wrong rep counts and angles.

## 2. Quantity

Per clip and engine, with the app's existing thresholds and no tuning: (i) the rep count equals the consensus hand
count (yes or no); (ii) the absolute rep error; (iii) where a goniometer reading was taken, the absolute difference
in degrees between the goniometer and the engine's median angle over the 2-second end-range hold, after the
convention conversion fixed in `clip-protocol.md`. The decision needs each engine's **paired difference from MoveNet
Lightning on the same clips**, averaged within volunteer and then across volunteers. Every clip goes through every
engine by the same code (`analyze_points`, 15 fps), so the pose model is the only difference.

## 3. How the units got here

Volunteers are healthy adults the owner recruits (people they know, and PT students through the professor), not a
random sample and not patients. Each volunteer records every movement from every camera angle, so movement and
angle are balanced by design, and no unit chooses its engine. The consensus count is the median of the raters;
inter-rater agreement is reported first, and a clip whose raters differ by more than one rep gets a third rater.
No engine setting is tuned on these clips. If tuning turns out to be needed, that is an amendment, and the first
volunteer recorded becomes the tuning set, excluded from the decision.

## 4. Routes

**Plain:** per engine, the exact-match rate over all clips and the mean end-range error. Expected: every engine at
90% or more on side-view squats and push-ups (as in G2), lower on front views and knee extension (G2: YOLO counted
1 and 2 of 3).
**Careful:** the paired per-clip difference from MoveNet Lightning, averaged within volunteer, with a range from
2,000 bootstrap draws that resample volunteers, also reported by camera angle. Expected: smaller gaps than the
plain route shows, overlapping ranges for most movements, and the YOLO models ahead on front and 45° views.

## 5. What would change the call

- **Hosted demo:** switch from MoveNet Lightning only if a browser-capable engine beats it by **10 percentage
  points or more in exact-match**, or by **5° or more in end-range error**, with the careful route's range
  excluding zero, **and** runs at 15 fps or more in Chrome on the owner's phone. Example that triggers it: Thunder
  at 92% against Lightning at 78%, range +6 to +22 points.
- **Clinic computer:** switch from YOLO11m only by the same margins, at no more than twice its milliseconds per
  frame.
- **Licence:** if the best Apache-licensed engine is within 5 points of exact-match and 3° of the best YOLO
  engine, choose it and buy nothing; otherwise ask Ultralytics for a quote.
- **Check on the careful route:** leave one volunteer out at a time. If dropping any single volunteer flips a
  decision above, the decision is recorded as unsettled and more volunteers are recorded before it is made.

## 6. Limits known now

Healthy adults only: nothing here speaks to patients with limited range, braces or walkers. With 3 to 5 volunteers
the ranges will be wide. One phone. A goniometer reading is itself about ±5°, so angle differences under 5° are
inside measurement noise. Hand counts can disagree on partial reps.

## Amendment 1 — 30 December 2026, before any clip exists

**What was seen:** no outcome. While filling in the convention table in `clip-protocol.md`, ideal body points for
each movement, measured with the engine's own angle function, showed that hip abduction, seated hip flexion and
seated trunk flexion can never count a rep with their current thresholds, whichever engine measures them (issue
#119). Every engine would score 0 reps on them, so their rep rows cannot tell the engines apart.

**Change:** for quantities (i) and (ii), these three movements and their `_right` variants are reported but left
out of the exact-match rate and the decision until #119 is fixed. Their end-range angles, quantity (iii), do not
depend on the thresholds and stay in. If #119 is fixed by setting thresholds from recorded clips, the first
volunteer recorded is the tuning set, as section 3 already says, and is left out of the decision for every
movement.

## Amendment 2 — 30 December 2026, before any clip exists

**What was seen:** no outcome. Writing the benchmark code needed an exact rule for "the engine's median angle over
the 2-second end-range hold" in section 2 (iii), which the first version left in words.

**Change, fixed now, before any clip exists:**
- **The hold** is a 2-second window (30 frames) in the second half of the clip with at least 20 measured frames,
  whose middle 80% of angles spans 10° or less. Of the windows that qualify, the one furthest toward end range is
  used. "Toward end range" is fixed per movement in engine degrees, from the convention table: larger for knee
  extension, shoulder flexion and hip abduction; smaller for the rest.
- A clip with no qualifying window has no end-range angle for that engine. That counts against the engine in the
  coverage figure, and the plain and careful routes report coverage beside the error.
- **Ranges:** the 2.5th to 97.5th percentiles of 2,000 bootstrap draws (seed 22) that resample volunteers.
- **"Beats by a margin with the range excluding zero":**
  - for exact-match, the candidate's paired gain is at least 10 points and the lower end of its range is above 0;
  - for end-range error, the paired reduction is at least 5° and its range excludes 0.
- **If more than one engine qualifies,** the largest exact-match gain is chosen, then the largest error reduction.
- **The licence check** compares the best Apache-licensed engine with the best YOLO engine on the same paired
  differences: within 5 points of exact-match and within 3° of end-range error.
