# PT Assist — Project Updates

---

## Update 33 — 2027-01-01 — Two-Step Sign-In for Staff

Feature spec: `specs/024-clinic-security/` (Story 5, FR-015 to FR-019). Uses the v20 upgrade from Update 30.

- **A staff member turns it on in My settings → Two-step sign-in**: scan the QR code with an authenticator app
  (or type the key), enter the six digits it shows, and keep the ten recovery codes, which are shown once.
- **From then on, signing in asks for the password and then the code**, at the clinic sign-in page and through the
  front page's Therapist door. The right password alone opens only the code page, for five minutes.
- **The QR code belongs to one sign-in and lasts 15 minutes.** A key seen in another sign-in is never the one
  that gets turned on, and turning two-step on signs the account out everywhere else.
- **A code works once.** Five wrong codes wait as wrong passwords do. **Twenty wrong in a row switch six-digit
  codes off for that account** until a recovery code signs in or an admin resets it. That many wrong codes after
  a right password means someone else has the password.
- **A recovery code signs in once** when the phone is not there. New ones can be made in My settings with a code.
- **An admin can require it for all staff** (People → "Require two-step sign-in for all staff", off by default).
  A staff member without it is then taken to set it up before anything else. Patients are not affected.
- **A lost phone**: an admin resets a colleague in People (never themselves). With no other admin, run
  `portal admin reset-two-step <username>` on the clinic computer. The person is signed out, signs in with the
  password, and sets it up again.
- **Recorded in People → History**: turned on or off, new recovery codes, a reset, a wrong code, codes switched off.
- **How it is kept**: codes follow RFC 6238. The key is stored encrypted with a key made from the server key,
  which is not in the database. Recovery codes are stored as keyed hashes.
- **Two new packages**: `segno` (draws the QR code), and `cryptography` joins the hosted list. Run
  `pip install -r requirements.txt` after updating.
- **Switched off on the hosted demo.** Its sign-ins are shared, so anyone could turn it on and shut others out.

---

## Update 32 — 2026-12-31 — Delete Is Now Archive, and Erase Keeps the Trail

Feature spec: `specs/024-clinic-security/` (Story 4, FR-010 to FR-014). Uses the v20 upgrade from Update 30.

- **A therapist's "Delete" is now "Archive"** (the patient's Details tab, with the code typed to confirm). The
  patient disappears from every list, page, count, export and AI request, their access code stops, and they are
  signed out of the app. **Nothing is removed.**
- **An admin restores** in People → Archived patients. The patient goes back to the same therapist with every
  record. They need a new access code.
- **An admin erases**, also there, with the code typed to confirm. That removes the sessions, entries, messages,
  files, plans, programs, exports and the patient's own account for good. It keeps the record of who opened the
  record, the patient's access history, the AI call log (sizes, never content) and the account history.
- **A patient code is never used again** after an erase.
- **Only an archived patient can be erased**, and nothing is ever erased automatically.
- **Each of the three is recorded** with who did it, in People → History.
- **On the command line**: `patients delete` now archives. `patients archived`, `patients restore P-017` and
  `patients erase P-017` are new.

---

## Update 31 — 2026-12-31 — Who Opened Which Record

Feature spec: `specs/024-clinic-security/` (Story 3, FR-007 to FR-009). Uses the v20 upgrade from Update 30.

- **What is recorded**: each time a staff member opens or changes one patient's record, exports from it, or runs a
  live session. One row: the time, the staff member, the patient code, the area (Overview, Exercises, Session log,
  Conversation, and so on), and whether it was a view, a change, an export or a live session. Nothing clinical.
- **Lists too**: opening the Dashboard, Patients, Inbox, Schedule, Tracker, Review or Sessions writes one row
  that says the person opened that list, with no patient.
- **Where to read it**:
  - a therapist: the patient's Details tab, under "Who has opened this record";
  - an admin: People → History, with "Record access" chosen. Patients appear by code only.
- **It cannot be edited**, and the rows stay when the patient or the staff account is removed.
- **The same view is written once a minute** at most for the same person, patient and area, so a page reload does
  not fill the record. Every change and every export is written.
- **For developers**: every clinic route is classified in `src/clinic/access_log.py`. The app will not start if a
  route it registers is missing from that table, so add the line when you add a route.

---

## Update 30 — 2026-12-31 — Staff Are Signed Out After 30 Minutes Without Activity

Feature spec: `specs/024-clinic-security/` (Story 2, FR-005, FR-006, and the one upgrade, FR-020).

**This is schema v20.** A local record upgrades by itself the next time Limber starts, and every staff member signs
in once more. The hosted demo needs `deploy demo-reset` when it moves to this version; until then it stays on the
`release/showing` branch.

- **The idle limit**: a staff sign-in ends after 30 minutes with no page opened and nothing saved. It still ends 8
  hours after it began, whatever happens.
- **An open page does not keep you signed in.** The page checks the Needs-you count once a minute; that check no
  longer counts as activity. When it finds the 30 minutes are up, the page goes to the sign-in screen by itself,
  so a laptop left open stops showing the caseload.
- **A live session does count**, for as long as it runs.
- **Signing in again** says "You were signed out after 30 minutes without activity" and returns you to the page
  you were on. People → History records it.
- **One upgrade for the rest of spec 024**: v20 also adds what the next three changes need (who opened which
  record, archive and erase, two-step sign-in), so the record is upgraded once.
- **History events** are no longer limited by the database to a fixed list; the list lives in the code
  (`ACCOUNT_EVENTS` and `SIGNIN_EVENTS` in `src/ptlog/store.py`), and an unknown name is refused there.

---

## Update 29 — 2026-12-31 — Nobody Can Lock the Clinic Out of Signing In

Feature spec: `specs/024-clinic-security/` (Story 1, FR-001 to FR-004). No reset needed.

- **What was wrong**: 15 failed password attempts in a minute, from anywhere, made everyone wait to sign in.
  Five wrong passwords for a username locked that username on every device.
- **Now a wrong password is counted three ways**:
  - for that username from that address: 5 in 15 minutes, then a wait of a minute that doubles;
  - for that address, whatever the username: 30 in 15 minutes;
  - for that username from every address together: 20 in 15 minutes.
- **A device you have signed in from is only held back by its own wrong passwords.** After a correct sign-in the
  browser keeps a "known device" cookie (`limber_known`, 90 days). It holds account numbers and a signature,
  nothing about the person, and opens nothing without the password. So someone guessing at `therapist` from
  elsewhere cannot lock the therapist out of the clinic laptop.
- **No wrong password makes anyone else wait.** The wait for everyone is kept only for access-code guessing
  (30 wrong codes in a minute), and only holds back access-code sign-ins.
- **Each door has its own limit**: wrong passwords from an address no longer hold back access codes from it.

---

## Update 28 — 2026-12-31 — A Security Policy and a Dependency Audit

Issue #133. Nothing changes in the app.

- **`SECURITY.md`**: what Limber may be used for today (demonstration and consented study use, not real clinic
  patients), how to report a vulnerability privately, and what is in scope.
- **Every CI run audits the dependencies** against known vulnerabilities, both everything installed for the tests
  and the hosted demo's own list. The first audit came back clear, so a finding now blocks the merge until the
  package is updated or the advisory is listed with the reason it does not apply.
- **Pillow's minimum version is now 13.0.0.** Pillow decodes the photos patients upload, and 12.x has about 40
  advisories fixed in 13.0.0. **Local installs: run `pip install -r requirements.txt` once** to pick it up.
- **On GitHub**: dependency alerts and private vulnerability reporting are on. Secret scanning and push protection
  already were.
## Update 27 — 2026-12-31 — Identifying Details Stay Out of the AI

Feature spec: `specs/018-ai-assistant/` (FR-006, issue #130). No reset needed.

- **What was wrong**: Limber warns before saving text that looks identifying, and the writer can send it anyway.
  That text still went to the AI in the weekly summary and in a draft reply. A coach question was never checked.
- **Now**: a message, voice-note transcript, check-in note, logged-session note or plan title that trips the check
  is replaced in every AI request by "[left out: may identify the patient]". The record keeps its date and
  scores, and the therapist still reads the text in Limber.
- **Draft a reply** answers only the messages it could read, and says "1 record was left out of this draft
  because it may identify the patient." If it could read none of the waiting messages, it makes no draft and
  says why.
- **Weekly summary** shows the same line under the summary.
- **The coach** does not send a question that looks identifying, and does not keep it. The patient is asked to
  ask again without the detail, and the question stays in the box to be changed.
- **Not treated as names**: the catalogue's exercise and program names, weekdays, and most months, so "On Monday
  my Hip Abduction felt easier" is still read.
- **Limit**: the check finds a full name (two capitalised words), a phone number, an email address, a date or a
  long number. A first name on its own is not found.

---

## Update 26 — 2026-12-30 — A Benchmark Every Pose Engine Goes Through

Feature spec: `specs/022-pose-engines/` (Story 3, FR-005 to FR-010). Development only: nothing changes in the app
or on the hosted demo.

- **One command, every engine**: `scripts/compare_pose.py` now takes a list of engines, by default the owner's
  decision D1:
  - MoveNet Lightning and Thunder;
  - YOLO11m;
  - YOLO26 n, s and m;
  - RTMPose.

  It makes each engine's body points once, caches them, and runs every clip through the same pipeline. Each row
  records the engine's licence and its milliseconds per frame. Ultralytics AIGym's count is reported beside them
  as a second opinion.
- **Browser engines** run in headless Chrome (`scripts/browser_points.py`). The page pauses on each frame shown
  while the model reads it, so no step is skipped. The script counts skipped steps and refuses points with gaps.
  MoveNet Thunder's weights (Apache-2.0) download, hash-checked, into `data/pose-benchmark/vendor/`, and the app
  never serves them.
- **Labels**: `specs/022-pose-engines/labels.csv` is the empty template. The loader refuses any column the protocol
  does not list, so no names can get in.
- **The analysis**: `scripts/pose_results.py` applies `analysis-plan.md` and its two amendments, unchanged, and
  writes `results.md`, decision first. It is tested on made-up data with known answers and has not been run on any
  real clip.
- **Smoke run** on the three G2 demo clips: every engine ran, and G2's own rows came out identical. These clips
  never count toward the decision.
- **Install for the benchmark**: `pip install -r requirements-bench.txt`, then `playwright install chromium`.

---

## Update 25 — 2026-12-30 — The Clinic Model Follows the Patient

Feature spec: `specs/022-pose-engines/` (Story 2, FR-004). Local installs only. No reset needed. Reinstall the
requirements once (`pip install -r requirements.txt`) for the new `lap` package that tracking needs.

- **One person, the whole clip**: video analysis with the clinic model now follows one person with Ultralytics
  tracking (ByteTrack). The patient is the person nearest the camera for longest (the largest box over the clip),
  so someone walking past, even close to the camera, does not take over the count.
- **The note**: if someone else is in view for at least a tenth of the clip, the session says "Someone else was in
  the video; Limber followed the person nearest the camera."
- **Browser pose** finds one person and cannot tell whether anyone else was there; its sessions record the lock as
  unavailable and never show the note.
- **Checked** on a made-up two-person clip (the squat demo with a push-up clip pasted in for the middle third): the
  patient was followed in 111 of 111 frames, 4 reps. Single-person clips give the same numbers as before.

---

## Update 24 — 2026-12-30 — The Clinic Model Gives the Full Video Session

Feature spec: `specs/022-pose-engines/` (Story 1, FR-001 to FR-003). Local installs only; the hosted demo is
unchanged. No reset needed.

- **Video analysis with the clinic model (YOLO)** now goes through the same pipeline as browser pose. The session
  shows the side measured and why, reps against the target (the page now sends it), form scores, the camera notes,
  and the pose model, at 15 frames a second.
- **Side choice**: for a left/right exercise the clinic model now measures the side the camera saw better, as
  browser pose does (#24). On the G2 leg-extension clip it measures the right leg: 2 of 3 reps, where the left
  counted 1.
- **Same numbers**: on the G2 clips the clinic model's reps, range of motion and form scores are unchanged.
- **Trends**: clinic-model videos keep the clinic's origin, so they stay in the same trend as before; browser pose
  keeps its own.

---

## Update 23 — 2026-12-30 — Two Form Checks That Could Never Fire Are Gone

Feature spec: `specs/022-pose-engines/` (FR-011, owner's decision D2). No reset needed; no score changes.

- **Removed**: the knee hyperextension warning (above 185°) and the push-up "hips sag" warning (above 190°). The
  engine's joint angle runs from 0° to 180°, so neither could ever appear. Seeing hyperextension or a sagging hip
  needs a signed angle, which is a later spec if a PT asks for it.
- **Unchanged**: every form score. The passing checks beside them stay, so the average comes out the same (checked
  on the G2 clips: identical numbers).
- **Settings**: `confidence_threshold` and `smoothing_window` in `config.yaml` are now read (they were ignored).
  The defaults are the values the engine always used, 0.3 and 5.

---

## Update 22 — 2026-11-16 — Admins See Who Did What

Feature spec: `specs/021-therapist-extras/` (Story N4). Uses the v19 column added in Update 20, so no reset is needed.

- **Where**: People → **History** (admins only; anyone else gets 403, like the rest of People).
- **What it shows**, newest first, 200 rows at a time with **Show older**: account changes (created, invite created,
  used or revoked, disabled or re-enabled, patient moved, settings changed) and staff sign-in events (signed in,
  failed, locked out, signed out). Each row gives the time, what happened, who did it, and to whom or what, as names;
  a patient appears only by code. A filter shows everything, account changes only, or sign-ins only.
- **Sign-in events now record the account.** A failed attempt with a username no account has reads "unknown
  username", and the typed name is never stored, as it could be a mistyped password. Events from before v19 read
  "account not recorded".
- **No clinical fields**: no session data, messages, notes, or patient access history (that stays on the patient's
  page).

## Update 21 — 2026-11-16 — The Patient Proposes a New Time

Feature spec: `specs/021-therapist-extras/` (Story N2). Uses the v19 column added in Update 20, so no reset is needed.

- **The patient**: Visits → **Ask to reschedule** now has an optional day and time. It must be in the future, within
  90 days, and on a 5-minute step; the visit stays booked until the therapist answers. A second request replaces the
  first. While it is open, Visits shows "You asked for Wed 18 Nov, 16:15".
- **The therapist** sees "Asks for Wed 18 Nov, 16:15" on the Inbox, the Schedule, the Dashboard and the patient's
  Overview, with **Accept** (one click: the visit moves there with its length kept), **Offer another time** and
  **Keep**. The patient's Visits then shows the new time with "Moved at your request."
- **Checks**: once the proposed time has passed, Accept isn't offered and the request says so. If the time overlaps
  another visit on the caseload, Accept first says which one ("This overlaps P-023's visit at 16:00") and asks.
- A request without a proposed time works exactly as before.

## Update 20 — 2026-11-16 — Sets, Reps, Hold and a Note for Each Exercise

Feature spec: `specs/021-therapist-extras/` (Story N1). **Schema v19**, so the hosted demo needs one reset
(`deploy demo-reset`), which issues new patient access codes.

- **Where**: Patients → a patient → **Exercises** → **Current program**. Each exercise has **Change details**: sets
  (1–10), reps (1–100), hold in seconds (0–120), how often (every day, or a number of days a week), and a note to the
  patient of up to 200 characters. Every box is optional; an empty one falls back to the usual target.
- **Changing a number** edits the current program in place, so adherence history is unchanged.
- **Adding or removing an exercise** starts a new program today with the details carried over, and past weeks keep
  the list they had (owner's decision D2). A program that started today is changed in place.
- **The note** goes through the same privacy check as replies: a note that looks like it holds a phone number or
  similar asks before it is saved.
- **The patient** reads "3 sets of 10 · 5-second hold · Every day" and the note on Today and in the live session.
  The live session's target is the prescribed reps, else the goal's, else the exercise's default (owner's decision
  D1).
- **The AI**: the draft-reply and weekly-summary extracts carry the prescription, and the draft prompt says not to
  contradict it. The exercise coach answers with the prescription when there is one. The progress report's Program
  table shows it too.
- **v19** also adds the two columns the next stories need (`appointments.requested_starts_at` for N2,
  `admin_audit.account_id` for N4), so there is only one reset.

## Update 19 — 2026-11-13 — A Progress Report to Print or Save as PDF

Feature spec: `specs/021-therapist-extras/` (Story N3). No schema change.

- **Where**: Review → **Progress report** (`/therapist/review/<patient>/report`). Choose the last 4 weeks, the last
  12 weeks, this plan of care, or everything, then press **Print or save as PDF**. The browser makes the PDF, so it
  works the same locally and on the hosted demo, with nothing installed.
- **What it shows**:
  - the plan of care and the program;
  - range of motion and form by exercise (charts with their table, first to latest, kept apart by how they were
    measured);
  - pain at check-in;
  - goals and progress;
  - adherence by week;
  - questionnaire scores with the change;
  - saved notes, with AI-drafted ones labelled.

  A section with nothing in it says so in one line.
- **What it leaves out**: anything the patient wrote in their own words (check-in notes, messages, transcripts,
  captions). Patients appear by code only. The printed title carries no "needs you" count.
- **Also fixed**: on a chart with many points, the last date label no longer overlaps the one before it.

---

## Update 18 — 2026-11-13 — The Clinic App Replaces Streamlit

Feature spec: `specs/019-clinic-app/` (slice 8, the cutover). No schema change.

- **One therapist side, everywhere.** The clinic app (`interfaces/clinic.py`, rules in `src/clinic/`) is now the
  only therapist interface, locally and on the hosted demo. Run it with `python interfaces/cli.py clinic`; it
  takes the old port, **8501**, under `/therapist/`. The Docker image starts it in place of Streamlit, with the
  health check at `/therapist/api/health`, and the portal's Therapist door points at `http://localhost:8501/therapist`.
- **Removed:** `interfaces/app.py`, `interfaces/app_theme.py`, `interfaces/assets/`, `.streamlit/`, and the
  `streamlit`, `streamlit-webrtc`, `pyarrow` and `pandas` dependencies. `python-multipart` (form uploads), which
  used to arrive through Streamlit, is now pinned on its own.
- **Video analysis keeps the clinic model locally** (owner's G2 decision): with `models/yolo11m-pose.pt` installed,
  *Tools → Video analysis* sends the clip to this computer and analyses it with YOLO, as before; the clip is
  deleted afterwards and only the measurements are kept. The hosted demo analyses in the browser instead.
- **Nothing the old tests pinned was lost without a decision.** Every Streamlit UI test is mapped to the clinic
  test that now covers it, or to the retired list agreed in SC-003 (the screenshot saved on the server, the app
  opening without a staff password, the placeholder pictures): `specs/019-clinic-app/cutover-map.md`. Voice-note
  behaviours gained clinic tests, and the rep-CSV export is checked byte for byte against a file the old pandas
  export wrote.
- **Constitution 1.5.2**: the transition wording is gone (wording only, no new obligation).

---

## Update 17 — 2026-09-29 — Writing Voice Notes Out, Built but Not Installed

Feature spec: `specs/014-voice-notes/` (User Story 3). No schema change; `transcriptions` arrived with
Update 16.

- **The owner's decision (2026-09-28)**: build the whole transcript half against a **fake** transcriber
  and install nothing. So no dependency was added, no model files were downloaded, and the suite still
  contains no model weights and makes no network call.
- **What exists now**: a queue in the record, worked one job at a time by a separate process with a
  ten-minute limit (the same shape as the media probe, so a model that hangs or dies cannot take the
  service down); every ending written down as a reason word (`timeout`, `unreadable`, `not_installed`,
  `missing`, `error`); two attempts at most; a transcript that is privacy-checked, marked as written out
  automatically and possibly wrong, shown to the therapist only, removable by them, and deleted with its
  recording.
- **`scripts/fetch_speech_model.py`** installs a model only against hashes: it refuses the whole install
  if one file does not match, and refuses a file whose pin is blank — which includes the pins shipped in
  the script, because a hash nobody has verified would only look like provenance. The owner fills them in
  from a download they checked themselves.
- **Optional, and visible as optional**: `deploy preflight` gained optional checks, so a missing speech
  model is reported (`note  speech_model: …`) without refusing to start; `/api/health` answers
  `"voice_transcripts": false`; the therapist sees one plain line; and `media transcribe` says what is
  missing rather than failing.
- **One thing this check found**: the worker's "nothing is installed" exit was being reported to the
  therapist as an unreadable recording — blaming the patient's audio for the host's missing setup. It now
  says `not_installed`.
- **Not verified, and stated plainly in the runbook**: no transcript has ever been produced by this code
  from real audio. Whoever installs the model will be the first, and how good the text is on accented or
  pained speech is unknown.

---

## Update 16 — 2026-09-27 — Voice Notes (the Recording; the Transcript Is Separate)

Feature spec: `specs/014-voice-notes/`. Schema moved to version 13 (`transcriptions`). This is the
**first of two slices**: a spoken note that arrives, plays, and can be reviewed. Writing it out
automatically needs a new dependency and model files on the host, so it is a separate decision and is
not installed.

- **Patient**: "Send a voice note" on Today. The notice comes before the microphone opens. The patient
  records (or picks a recording the phone already has), listens back, re-records if they want, and sends;
  the upload goes in parts and resumes after a dropped connection. They see their own notes with a player
  and can delete one.
- **It arrives as a message.** A voice note is a message from the patient carrying the recording, so the
  unread count, the inbox, the conversation, and message removal all work without knowing anything about
  audio. Whether it is offered is the conversation's rule: messaging on, not discharged, and the hourly
  message limit — all checked before a single byte is stored.
- **What the service accepts**: M4A/AAC, MP3, Ogg/Opus, WAV, and WebM/Opus, up to about three minutes and
  10 MB, decided by inspecting the file in a separate process. A file carrying a picture is refused as a
  clip's business; silence is accepted, because whether a recording says anything is the patient's
  business. Retention, backups, restore, reconciliation, and deletion with the patient are feature 011's,
  unchanged.
- **Therapist**: the inbox thread plays the note with its length, "Mark heard", and "Delete" (which takes
  the recording, anything written out from it, and the message together, leaving the marker). Voice notes
  are counted apart from clips on the roster and in a queue of their own.
- **Three things the browser run found that the suite had not**: the patient's media list was clips only,
  so the voice page showed nothing; the conversation page never drew a player; and the service's
  permissions policy still blocked the microphone. All three are fixed and covered by tests.
- Verified on an emulated iPhone in Chrome with a fake microphone, against the demo record: the notice
  before the microphone, a recording made and listened back, sent as WebM/Opus and stored with its length,
  the patient's own list and their conversation both playing it, and the therapist hearing it in the
  inbox, being told plainly that writing out is not available on this installation, and marking it heard.
  Not verified: a real phone (iOS Safari's recording support is the open question), and a real voice.

---

## Update 15 — 2026-09-24 — Questionnaires: an Engine, Not a Form

Feature spec: `specs/013-questionnaires/`. Schema moved to version 12 (`instrument_assignments`);
nothing was rebuilt, because `entries.kind` has allowed `questionnaire` since version 9.

- **An instrument is a file, not code.** Each questionnaire is one YAML file in `instruments/` beside
  `config.yaml`: its name, what its score means, the unit, whether higher is better or worse, the items
  with their choices and values, which items are reversed, the subscales, `sum` or `mean`, and the rule
  for missing answers. Adding one needs no code change and no restart. A file with a mistake in it is
  named in the therapist's view with the problem and skipped; the other instruments still work, and so
  does the app with no instruments at all. Definitions are parsed safely and never executed, and an
  instrument may not ask for a name, a date of birth, or a record number.
- **Therapist**: assign an instrument to a patient once, weekly, fortnightly, or monthly; see the next
  due date; end an assignment (the answers stay). Review → From the patient shows each instrument's
  scores over time with its unit, direction, meaning, and subscale scores, the change from first to
  latest, and the item answers of any one questionnaire, marking a reversed question as such. More than
  a week past due reaches the work queue and marks the roster.
- **Patient**: what is due appears on Today. The questions are answered on one page, each with its own
  words rather than bare numbers; a half-finished questionnaire is kept on the phone, so an interruption
  costs nothing; and a finished one goes through the same offline queue as a check-in. On sending, the
  patient sees their total, its unit, and which direction is better.
- **A stored score never moves.** Each answer set is stored with a snapshot of the values, ranges,
  reversals, subscales, and rules that produced its total, so any score can be reproduced years later
  even if the file has since been edited or deleted. When the installed definition differs, the
  therapist is told which version each score came from rather than being shown a new number.
- **Scoring is arithmetic, not judgement.** No attention flag or threshold is derived from a
  questionnaire score, and the sentence saying what a score means comes from the file.
- **The one shipped instrument is a demonstration.** "Demo Knee Function" (ten questions, two reversed,
  two subscales) was written for this project and says so wherever its score appears. Real instruments
  and their licences are the owner's to source; each is then one more file.
- Verified on an emulated iPhone in Chrome against the demo record, and in the therapist app. Not
  verified: a real phone, a real instrument, and how long a twenty-item questionnaire feels to answer.

---

## Update 14 — 2026-09-24 — Exercise Logged Without the Camera, Medication and Sleep

Feature spec: `specs/012-diary-logs/`. Schema moved to version 11: the `sessions` table was rebuilt so
its source may be `diary`, `exercise_sets` gained reported reps, sets, and effort, and
`patient_settings` holds the per-patient switch and medication list. A test upgrades a realistic
version 10 record and compares every table's row count; only `schema_version` grows.

- **A third capture origin.** Sessions are now recorded in the clinic, at home, or **self-reported**.
  Self-reported sessions count everywhere "did they practise" is the question — done today, sessions
  this week, the streak, adherence, the practice gap, the roster, the patient's history — and are
  excluded everywhere a measurement is compared: trends, first-to-latest change, goal progress,
  session comparison, and every attention rule. They carry no angles, so they have no range of motion,
  no form score, and no duration. A trend with nothing to show now says how many sessions were logged
  rather than that nothing happened.
- **Patient**: "I did this without the camera" on Today. Exercise (their program first, then the rest
  of the configuration), reps 1-200, sets 1-20, effort 1-5 with words at both ends, an optional note
  through the privacy warning, and when they did it — up to seven days back, refused rather than
  quietly moved if the time is in the future or older.
- **Medication and sleep**: the therapist writes the medication list; the patient only ticks from it
  and can never type a medicine name. Sleep is hours 0-14 in halves and quality 1-5, one row per
  night, where logging the same night again replaces the earlier entry in the therapist's view and
  both stay in the record. Both go through the offline queue, so they survive a lost connection.
- **Therapist**: Patients gains the switch and the medication list (with the privacy check on what the
  therapist types); Review → From the patient gains a logged-session table stating plainly that it
  counts for practice but enters no trend, a medication table, and a sleep table and chart.
- **Two bugs the browser run found**: the per-patient controls shared one widget key, so switching
  patients showed — and would have saved — the previous patient's medication list; and an entry saved
  to the phone while offline did not raise the offline banner. Both fixed, both now covered by a test.
- Verified on an emulated iPhone in Chrome against the demo record: the notice, the exercise list with
  the program first, the privacy warning and edit, "Logged: Squat, 3 × 15 reps, felt hard.
  Self-reported.", the week count rising from 1 to 2 and the exercise turning green when the session
  is logged for today, a session logged for yesterday counting in that week instead, medication and
  sleep saved and corrected, a sleep entry queued offline and sent on reconnecting, the therapist
  seeing all three tables, and turning the switch off making the option disappear from the phone.
  Not verified: a real phone, and a real person logging what they actually did.

---

## Update 13 — 2026-09-24 — Video Clips from the Phone, Reviewed by the PT

Feature spec: `specs/011-video-clips/`. Schema moved to version 10 (`media`, `media_uploads`; the
access-history table rebuilt again for the media events).

- **Patient**: "Send a video" on Today. A notice comes first (stored on the Limber host, seen by the
  therapist, kept 90 days after review or 180 unreviewed, deletable). The clip is recorded with the
  phone camera or picked from the phone, uploaded in parts with progress, and resumed after a dropped
  connection. About 65 s and 80 MB at most; 10 clips a day. The caption goes through the privacy
  warning. Patients see, play, and delete their own clips; a marker stays.
- **The file decides what it is.** The service inspects every upload with the media library in a
  separate process with a timeout, never trusting the name or the declared type: MP4, MOV, and WebM
  with one video stream are accepted; images, audio-only, damaged, over-long, and unreadable files are
  refused with a reason, and nothing is stored. A file that crashes the library cannot take the
  service down.
- **Therapist**: Review → From the patient plays the clip with its caption and length, "Mark
  reviewed", "Delete". Clips awaiting review appear on the roster and in a new "New uploads" section
  of the work queue, without captions.
- **Kept safely**: files live under `data/media/<patient id>/` with private permissions and no original
  filename; deleting a patient removes them; `media retention` deletes files past their period (rows
  stay as markers); `media reconcile` removes expired uploads and files without rows. Backups now copy
  each clip once, encrypted, and `deploy restore` brings them back with the record.
- Verified on an emulated iPhone in Chrome: notice, preview, caption warning and edit, upload in
  parts, the patient's list, the therapist playing and reviewing the clip, and the patient seeing
  "seen by your therapist". Not verified: a real phone's camera capture and Safari playback of WebM.

---

## Update 12 — 2026-09-23 — Limber on the Phone: Installable App and Pain Check-ins

Feature spec: `specs/010-installable-app-checkins/`; the first of the phone features planned on
2026-09-23 (video clips, diary and logs, questionnaires, voice notes follow). Constitution 1.2.0. Schema
moved to version 9 (`entries`; the access-history table was rebuilt for new events, and a test
upgrades a real v8 record without losing a row).

- **Installable**: Limber offers "Add to Home Screen" (with iPhone steps, where the browser has no
  prompt), serves its own manifest and icons, and its shell opens without a connection. The API is
  never cached; Today's plan is kept as a per-patient snapshot on the phone, wiped on sign-out.
- **Stays signed in**: a sign-in from the installed app lasts 30 days on that device (three devices at
  most), and ends at once when the therapist revokes or reissues the code. Browser sign-ins keep the
  30-minute idle and 12-hour limits.
- **Check-ins**: pain 0-10, body area, stiffness, swelling, optional note; offered before and after a
  guided session and from Today. Made offline, they are queued on the phone and sent once, at their
  recorded time, when the connection returns. Notes go through the messages privacy warning.
- **For the PT**: Review has a "From the patient" tab (pain trend, check-in table, definitions, note
  removal). Two whole-patient thresholds, `pain_rise` (3 points over the mean of the previous three) and
  `pain_high` (7), drive `pain_rising` and `pain_high` flags in flags, the queue, and the roster.
- **Patient progress** shows pain over time beside the exercise trends.
- Verified on an emulated iPhone in Chrome: install hint, service worker, online check-in, offline
  shell with a queued check-in replayed exactly once, sign-out wiping local storage.

---

## Update 11 — 2026-09-21 — Ready to Host (nothing has been hosted yet)

Feature spec: `specs/009-cloud-deployment/`; runbook: `docs/DEPLOYMENT.md`. Limber can now be run on one
host behind HTTPS, provider-neutral: one application container (patient service plus the therapist app
under `/therapist`), a Caddy proxy that obtains the certificate and is the only thing exposed, and one
volume for the record, the server key, exports, and backups. **No cloud resource was created**, and the
container image has not been built yet because Docker is not installed on the development machine.

- `deploy preflight`: refuses to start without a therapist password, a server key, a writable record,
  the pose files, and an https public address, and says what to fix.
- `deploy init`: first boot; creates the server key and sets the therapist password from a secret file.
- `deploy backup` / `deploy restore`: online backup of the live record, authenticated encryption,
  verification, fourteen kept; a wrong key or damaged file is refused before anything changes.
- `/api/health` now proves the record can be read and written (503 otherwise).
- `cryptography` (already installed through aiortc) is now a direct, pinned dependency for backups.
- The clinic's camera features stay on the clinic machine; the hosted therapist app is for review,
  tracker, inbox, and home access. Exactly one instance may run against the record.

---

## Update 10 — 2026-09-21 — Messages: the Therapist's Inbox and the Patient's Conversation

Feature spec: `specs/008-messages/`. Schema moved to version 8 (`conversations`, `messages`,
`message_events`), applied automatically. For demo and study use, like the patient view.

- **Therapist**: a new **Inbox** page lists one conversation per patient, newest first, with the first
  line and an unread count; the sidebar shows the total unread on every page. Opening a thread marks
  the patient's messages read. Beside the thread: the latest session and open flags. Replies are plain
  text; a message can be removed (a marker stays). Patients waiting for a reply also appear on the
  roster and in a new "Unread messages" section of the work queue, without any message text.
- **Patient**: a **Messages** page in Limber, shown only when the therapist has turned messaging on
  for that patient. It always states that it is not for emergencies.
- **Privacy**: messaging is off by default per patient. Free text is the first place someone can type
  identifying details, so text that looks like a name, date, record number, phone number, or email
  address triggers a warning before sending; the writer can edit or send anyway, and that choice is
  recorded. Message text is never written to logs or to the event history, and is always displayed as
  plain text, never as markup. One shared therapist inbox; no notifications outside the app.
- **Limits**: 1 to 2,000 characters; 20 messages an hour per patient; closed for discharged patients.
- **Command line**: `messages inbox | show <patient> | send <patient> "text" [--confirm] | on | off | remove <id>`.
- **Found by testing in a browser and fixed**: styles that set `display` overrode the HTML `hidden`
  attribute on the patient pages, so an empty unread badge still showed; one global rule now keeps
  hidden elements hidden.

---

## Update 9 — 2026-09-21 — Limber for Patients (home use) and One Front Page

Feature spec: `specs/007-online-patient-view/`. For demo and consented study participants only; not
for real clinic patients until a compliance review approves it. The constitution moved to 1.1.0 for
this (what a networked feature must guarantee; the patient portal as the one patient-facing
interface). Schema moved to version 7, applied automatically.

### 1. What a patient gets

One address. On the front page they choose "I'm a patient" and enter the access code their therapist
gave them. They see **Today's plan** (assigned exercises, target reps, what is done today, sessions
this week, weekly streak), run a **guided session** with their own camera (rep count, form status,
feedback, next exercise, summary), and see **Your progress** (range of motion and form per session,
change since the first session, progress toward the goal, all with units and plain meanings).

### 2. Privacy by construction

The camera video never leaves the patient's device. Their browser finds 17 body points (MoveNet,
served by Limber itself after `python scripts/fetch_portal_assets.py`, which checks every file's
SHA-256) and sends only those numbers, fifteen times a second. The service runs the clinic's own
engine on them through the existing `LiveSession` adapter and records through the existing
recorder, so no rep or form logic was written twice. A patient only ever receives their own data:
no request names a patient, and tests search every response for other patients' IDs, labels, notes,
reviews, flags, and thresholds. Access codes are stored as keyed hashes, shown once, expire after 90
days, and can be revoked at once. Failed sign-ins are limited and every refusal reads the same.

### 3. Home and clinic numbers are kept apart

Measured on the sample clips, the browser's pose model and the clinic's agree on rep counts and form
scores but differ on range of motion by 3° to 24° (details in `research.md`). Every session now has a
capture origin, `clinic` or `home`, and trends, changes, goal progress, session comparison, and every
attention rule that compares sessions run within one origin only, for therapist and patient alike.
Session lists, trend tables, the review report, and the review CSV (new last column `recorded`) say
where each session was recorded. Adherence, pending reviews, and practice gaps count all sessions.

### 4. One front page, therapist sign-in

The front page also has a **Therapist sign-in** door. Set the password on the machine itself:

```bash
python interfaces/cli.py portal admin set-password      # asked for; 12 characters or more
python interfaces/cli.py portal code create P-017        # prints the patient's code once
python interfaces/cli.py portal serve                    # http://127.0.0.1:8600
streamlit run interfaces/app.py                          # the therapist app the door hands over to
```

With a password set, the therapist app shows nothing but a sign-in until it receives a single-use,
one-minute pass from the front page or the password itself; sign-ins last eight hours. With no
password set (a private machine) it opens as before. The Patients page has a **Home access** block
(issue a code, shown once; revoke; access history), and `portal audit` lists the history without
codes or addresses.

### 5. Other changes

- Two people can now exercise at once: starting a session supersedes only the same patient's running
  session (feature 004's rule was one per installation).
- `requirements.txt` pins starlette, uvicorn, websockets, and httpx, which already came with
  Streamlit and are now used directly. No new package is installed.
- Known: reaching the service from a phone needs HTTPS (browsers only allow the camera on HTTPS or
  localhost); see `specs/007-online-patient-view/quickstart.md`. The engine's message "Shoulders
  uneven by 178°" appears in side-on views, at home as in the clinic; it is an engine matter and was
  not changed here.

---

## Brand — 2026-09-21 — The app is now Limber

The product name is **Limber** ("physical therapy, between visits"). The brand sheets supplied by
the owner spell the wordmark "Limbr"; the owner confirmed the name is Limber, so the wordmark here
uses that spelling in the sheets' style. The sheets set the palette (teal `#0E6B64`, coral `#F2684A`, ink `#16302C`, warm off-white `#FAF8F4`)
and the mark: a bending limb with a coral joint on a rounded teal square.

- `interfaces/assets/`: the mark and lockup as SVG, and PNG icons rendered from the same geometry.
- Therapist app: Limber lockup in the sidebar, page icon, titles, and a theme in `.streamlit/config.toml`.
- Patient portal: logo header, "Today's plan" with a progress bar and check-circle exercise cards,
  after the "Inside Limber" design. Fonts fall back to the system's rounded sans, because the portal
  loads nothing from other sites.
- Code, database, environment variables (`PTASSIST_DB`), and folder names keep their existing names.

---

## Update 8 — 2026-09-21 — Per-Exercise Thresholds and Change History

Feature spec: `specs/006-threshold-refinements/`. Schema moved to version 5 (`exercise_thresholds`,
`threshold_changes`), applied automatically; existing values are kept and the history starts empty.

### 1. Thresholds for one exercise

Six thresholds (form drop, ROM regression, ROM plateau, sessions below target, partial-rep share
and rise) can be set for one exercise of one patient. The value in use is the exercise's, else
the patient's, else the installation's, else the built-in default. Practice gap and adherence
describe the whole patient and are rejected at exercise level. Flags, the roster, the queue, and
the review exports use the exercise's values; the report lists them as
`Knee Extension: ROM regression 5 degrees (exercise override)`.

### 2. Change history

Every change of a stored threshold (patient, exercise, or installation; set, reset, reset all,
restore defaults) is recorded with its time, old value, and new value. Saving an unchanged value
records nothing. A patient's history also shows installation changes, because they alter the
patient's effective values. History holds keys and whole numbers only and is removed with its
patient. There are no user accounts, so it records when and what, not who.

### 3. How to use it

```bash
python interfaces/cli.py review thresholds P-017 --exercise "Knee Extension" --set rom_regression=5
python interfaces/cli.py review thresholds P-017 --exercise "Knee Extension" --reset-all
python interfaces/cli.py review thresholds P-017 --history
python interfaces/cli.py review thresholds --installation --history
```

Web: Review → Goals & settings → Attention thresholds → "Applies to" (Whole patient or one
exercise), with "Change history" below it; Tracker → Settings shows the installation history.

---

## Update 7 — 2026-09-20 — Configurable Attention Thresholds

Feature spec: `specs/005-attention-thresholds/`. The numbers that decide when a patient needs
attention can now be tuned per patient and per installation. Schema moved to version 4
(`patient_thresholds`, `installation_thresholds`), applied automatically on first open; existing
practice-gap overrides and a changed installation adherence value are carried over.

### 1. Eight thresholds, one definition

`src/ptlog/thresholds.py` defines each threshold once, with unit, meaning, default, and range:

| Threshold | Unit | Default | Range |
|-----------|------|---------|-------|
| Practice gap | days | 7 | 1-90 |
| Form drop | points | 10 | 1-50 |
| ROM regression | degrees | 10 | 1-60 |
| ROM plateau | degrees | 3 | 1-30 |
| Sessions below target | sessions | 3 | 2-10 |
| Partial-rep share | percent | 25 | 1-100 |
| Partial-rep rise | percentage points | 10 | 1-100 |
| Adherence | percent | 60 | 1-100 |

The value in use for a patient is the patient's override, else the installation value, else the
built-in default. How many sessions a rule looks at is part of the rule and stays fixed.

### 2. Where it shows

- Every threshold-driven flag now ends with the threshold that applied, for example
  `(threshold 5 degrees)`. With no overrides the flags themselves are unchanged.
- The roster and queue use each patient's adherence and practice-gap thresholds; the adherence
  view prints `Attention threshold: 50% (patient)`.
- The review report has a `THRESHOLDS IN USE` section that marks overrides; the review CSV has a
  new last column `thresholds_in_use`.

### 3. How to change them

```bash
python interfaces/cli.py review thresholds P-017
python interfaces/cli.py review thresholds P-017 --set rom_regression=5 form_drop=8
python interfaces/cli.py review thresholds P-017 --reset rom_regression      # or --reset-all
python interfaces/cli.py review thresholds --installation --set adherence=50
python interfaces/cli.py review thresholds --installation --restore-defaults
```

Web: Review → Goals & settings → Attention thresholds (per patient); Tracker → Settings
(installation). The adherence control that sat on the Queue section moved to Tracker → Settings.
`review settings --gap-days` and `tracker settings --adherence-threshold` still work. Invalid
values are rejected with the allowed range and unit, and nothing is written.

---

## Update 6 — 2026-09-20 — Live Web Session Recording

Feature spec: `specs/004-live-session-recording/`. The web app's Live Session page now runs the
real exercise engine and records every session into the canonical record, exactly like the
command-line webcam session. No schema change.

### 1. One engine, one record

The page's private rep counter (no smoothing, no form assessment, nothing saved) is removed.
`src/live_session.py` adds `LiveSession`, a small adapter that performs the same per-frame
steps as the command-line webcam loop (pose → joint angle → `ExerciseTracker` →
`FormAnalyzer` → `SessionRecorder` → angle and panel drawing) for frames delivered by the
browser stream. `analyze.py` is not edited. `LiveVideoProcessor` in `interfaces/app.py` feeds
the stream to it. The on-video panel is the engine's own: exercise, reps against target,
angle (degrees), phase, form status, and up to two feedback messages.

Browser streams are often smaller than 720p (WebRTC lowers the resolution under load), and the
engine's panel is laid out in fixed pixels for 720p. `LiveSession` therefore draws the panel on a
720p-scaled copy of smaller frames and scales back, so the panel keeps its share of the picture
and no line is cut off. Frames of 720p or more are drawn exactly as the engine draws them.

### 2. What the PT does

Select the patient in the sidebar, choose the exercise (the list now comes from `config.yaml`),
target reps, and camera, then press START. The session is recorded under that patient from the
first processed frame, with source "webcam" and the camera choice as its reference. While
streaming: **Switch exercise** closes the set and opens a new one, **Reset reps** records a
reset, **Save Screenshot** writes `exports/<patient id>_<YYYYMMDD_HHMMSS>.png`. STOP ends the
session and the page shows the stored summary (reps, average form score 0-100, average ROM in
degrees, duration) with **Open in Sessions**. The placeholder "Save Session" button is gone;
sessions save themselves.

### 3. Interruptions

A killed app leaves the session marked interrupted with every recorded rep. A second stream
ends an earlier running session as interrupted. A session whose stream was lost (closed tab)
is marked interrupted with reason `stream_lost` when the page next finds it with no activity
for 10 seconds.

Behaviour change in the record: opening the record no longer interrupts a running session
whose recording process is still alive (the web app opens the record on every page render).
Every recorded session (web, command-line webcam, and video) stores its process id in the
session extras for this, so running `sessions list` in another terminal during a session no
longer interrupts it. Sessions from a dead process recover as before. `SessionStore` also gained `check_same_thread`, `interrupt_session()`, and
`last_activity_time()`.

### 4. Tests

Synthetic 17-keypoint poses drive the real tracker with no camera or model
(`tests/test_live_session.py`, `test_live_processor.py`, `test_live_interrupt.py`,
`test_store_live.py`, live-page tests in `test_app_pages.py`). Recording adds under 2 ms per
frame over 300 frames. Opt-in clip parity against the command-line runner:
`PTASSIST_E2E=1 .venv/bin/python -m pytest tests/test_live_parity_e2e.py`.

---

## Update 5 — 2026-09-20 — Multi-Patient PT Tracker

Feature spec: `specs/003-pt-tracker/`. Reads from the canonical record and the review feature;
nothing about recording changed. Schema moved to version 3 (`assignments`, `discharges`,
`tracker_settings`), applied automatically on first open.

### 1. Roster

`tracker roster [--sort attention|id] [--program ID] [--needs-attention]` lists every active
patient with: program and its status, days since the last session, sessions in the last 7 and 30
days, adherence over the last four complete assignment weeks, pending reviews, open attention
flags (last 30 days), a practice-gap marker, and the next step from the most recent review. The
attention sort puts more flags, then more pending reviews, then lower adherence, then the longest
absence first.

### 2. Programs and assignment

`tracker programs` lists the four pre-built programs from `config.yaml`; `tracker assign
<patient> --program knee_rehab | --exercises k1,k2 [--per-week 3] [--start DATE] [--end DATE]`
assigns one (or a custom list of exercise keys). A patient has one active assignment; a new one
ends the previous one the day before it starts, and `tracker assignments <patient>` shows the
history with statuses (scheduled, active, completed, superseded).

### 3. Adherence

`tracker adherence <patient>` shows seven-day assignment weeks from the start date: sessions
recorded against planned (a session counts once, and only with a counted rep), which assigned
exercises were performed, missed weeks, the current week in progress, and the percentage over
the last four complete weeks, capped per week.

### 4. Queue and threshold

`tracker queue` lists everything needing action across active patients, oldest first within each
kind: pending reviews, attention flags, practice gaps, and adherence below the threshold
(`tracker settings --adherence-threshold 60`). There is no acknowledgement state; items leave
when the underlying condition is resolved.

### 5. Discharge and export

`tracker discharge <patient> [--on DATE] [--reason …]` removes a patient from the roster and queue
while keeping every session, review, goal, and assignment; `tracker reactivate` brings them back;
`tracker discharged` lists them. `tracker export-roster` writes `roster_<time>.csv`.

### 6. Web app

A Tracker page (Roster, Queue, Adherence, Discharged, Export) and, on the Patients page, a
program assignment form with history and a discharge control.

---

## Update 4 — 2026-09-19 — Review Over Time

Feature spec: `specs/002-review-over-time/`. Everything reads from the canonical session record;
nothing about recording changed.

### 1. Per-session measures

For every session and exercise: reps completed against target, average range of motion (°),
average form score (0-100), average rep duration (s), tempo consistency (population standard
deviation of rep durations, s), partial-rep share (%), safety stops, and an interrupted marker.
Several sets of one exercise in a session combine into one point. Measures are derived on request
and never stored.

### 2. Trends, comparison, goals

```
python interfaces/cli.py review trends P-017 --exercise "Knee Extension" --period 30d
python interfaces/cli.py review compare 12 15
python interfaces/cli.py review goal set P-017 --exercise "Knee Extension" --rom 120 --reps 10
python interfaces/cli.py review goals P-017 | review goal clear ...
```

Periods: `14d`, `30d`, `90d`, `all`. A trend shows first → latest → change per measure and the
progress toward a range-of-motion goal (capped at 100%). A comparison shows both values, the change,
the percentage change for reps, form, and ROM, and which direction counts as improvement.

### 3. Attention flags with evidence

`review flags P-017 [--period …]` evaluates seven explicit rules and shows the sessions and values
behind each flag: form declining (over the last four sessions), range-of-motion regression (≥ 10°
below the best of the previous three), range-of-motion plateau (< 3° change while below a goal),
target reps not reached (three sessions in a row), rising partial reps (≥ 25% and ≥ 10 points above
the previous three), safety stop (any stop-severity form event), and practice gap (more than the
patient's threshold, `review settings P-017 --gap-days 7`). Rules without enough sessions are listed
as "not evaluated yet".

### 4. Session reviews

```
python interfaces/cli.py review pending P-017
python interfaces/cli.py review session 12
python interfaces/cli.py review mark 12 --next-step progress --notes "post-op week 3"
```

One review per session (edits replace it): reviewed time, free-text notes (names, dates of birth, and
record numbers are rejected), and a next step of continue, progress, regress, or hold. The session view
includes the per-session summary flags from the existing single-session analysis.

### 5. Review summary exports

`review export P-017 --period all --format all` writes a text report and a CSV named
`{patient}_review_{period}_{time}` under `exports/`, covering trends per exercise, flags with evidence,
goals with progress, and every session's review status, notes, and next step. Both are removed when the
patient is deleted.

### 6. Web app and retired code

The Review page (Trends, Flags, Compare, Session review, Goals & settings, Export) replaces the
Progress Report and PT Summary pages. The `progress` CLI command and `src/session_tracker.py` were
retired; the schema moved to version 2 (`reviews`, `goals`, `review_settings`, `review_exports`),
applied automatically on first open.

---

## Update 3 — 2026-09-14 — Unified PT Session Log

Feature spec: `specs/001-unified-session-log/` (built with GitHub Spec Kit under the project
constitution in `.specify/memory/constitution.md`).

### 1. One canonical session record (`src/ptlog/`)

Every session is now written once, by one writer, into a local SQLite file at
`data/ptassist.db` (override with the `PTASSIST_DB` environment variable). The record holds
patients, sessions, exercise sets, completed reps, partial reps, form feedback events,
exercise switches, counter resets, and downsampled angle samples. Every event is committed
as it happens, so a crash or camera loss loses at most the last second; a session left
open by an interruption is marked `interrupted` on the next start and its summary is
computed from the events that were recorded.

- `SessionStore` — schema, forward-only migrations, single writer, all reads
- `SessionRecorder` — the only engine-facing adapter; reads the tracker's public outputs and
  never touches thresholds, the state machine, or form checks
- `views` — unit-labelled rendering shared by the CLI and web app, plus the bridge that
  feeds the existing trend math in `src/session_tracker.py`
- Every metric has a unit and a plain-language definition (`METRIC_DEFINITIONS`)

### 2. Retired writers

The four legacy loggers and the per-session report writer no longer run:
`SessionLogger` (numbered text logs), `PTARawLogger` (PTA-Log pipe text),
`ObservationLogger` (observation JSON), `SessionTracker` file persistence, and
`generate_session_report`. A session run now creates **no files** in `logs/`, `pta_logs/`,
`observation_logs/`, or `sessions/`. `SessionTracker` keeps only its analysis methods.

### 3. Exports (legacy formats, byte for byte)

Any session can be exported in the four legacy layouts, each generated from the record and
verified against golden files produced by the original writers:
PTA-Log text (`.txt`), observation JSON (`.json`), CSV report (`.csv`), and the plain-text
session log (`.log`, 50-line files). Files are named `{patient_id}_{start}.{ext}` under
`exports/` and are removed when their patient is deleted.

### 4. Pseudonymous patients

```
python interfaces/cli.py patients add P-017 --label "Post-op knee"
python interfaces/cli.py patients list | edit | delete | reassign
python analyze.py video --input clip.mp4 --exercise squat --patient P-017
python analyze.py webcam --exercise squat --patient P-017
```

IDs are 1-32 letters, digits, or hyphens. IDs and labels that look like a name, a date, or
a record number are rejected. Sessions recorded without `--patient` go to the built-in
`unassigned` patient and can be reassigned later. Deleting a patient removes every session,
event, and export file tied to it.

### 5. Browsing and exporting

```
python interfaces/cli.py sessions list [--patient P-017] [--json]
python interfaces/cli.py sessions show 3 [--json]
python interfaces/cli.py export 3 --format all|pta_log|observation_json|csv_report|text_log [--out DIR]
```

Web app: new **Patients** and **Sessions** pages, a real patient selector in the sidebar,
export download buttons on the session detail, and the Dashboard, Observation Logs,
PT Summary, and Progress Report pages now read from the record. The file-based
Session Logs page was removed. The `report` and `history` CLI commands were replaced by
`sessions list` / `sessions show`.

### 6. One-time import of old files

```
python interfaces/cli.py import-legacy [--sessions-dir sessions] [--obs-dir observation_logs] [--dry-run]
```

Reads the three legacy JSON shapes (per-session report, observation log, session-tracker
record), skips CSV/text files, reports malformed files by name, and never creates
duplicates: a SHA-256 ledger makes repeat runs no-ops, and the same session saved in both
folders is imported once. Files are left in place.

### 7. Tests

`tests/test_ptlog_*.py`, `tests/test_cli_ptlog.py`, and `tests/test_app_pages.py` (headless
Streamlit) cover the record, recorder, crash recovery (including a SIGKILL test), patients,
views, exports, import, CLI, and web pages. Run `.venv/bin/python -m pytest tests`.

---

## Update 2 — 2026-02-21

### 1. Timestamped Session Log Files (`analyze.py`)

Added a `SessionLogger` class that writes structured, timestamped text logs to a `logs/` directory.

- **Auto-numbered files**: `logfile-01.log`, `logfile-02.log`, etc. Each new session always gets the next available number.
- **50-line cap per file**: When a file reaches 50 lines, the logger automatically rolls over to the next numbered file and writes a continuation header.
- **Timestamps on every entry**: Each line is prefixed with `[HH:MM:SS]`. The file header records the full `YYYY-MM-DD HH:MM:SS` creation time.
- **Session lifecycle events logged**:
  - `SESSION START` — exercise name, camera ID, imgsz, frame_skip
  - `REP N` — ROM, form score, duration, angle range per completed rep
  - `FORM WARNING/POOR/STOP` — form analyzer feedback (throttled to ~every 2 s)
  - `SWITCH` — exercise transitions via `n` key
  - `RESET` — rep counter reset via `r` key
  - `SESSION END` — written automatically on quit (`q`) or app exit, with total reps, avg form, avg ROM

**Usage:**
```
logs/
  logfile-01.log
  logfile-02.log
  ...
```

**Log entry examples:**
```
# logfile created: 2026-02-21 12:34:56
[12:34:56] SESSION START | Exercise: Elbow Flexion | Camera: 0 | imgsz: 320 | skip: 1
[12:35:02] REP 1 | ROM: 79.3° | Form: 88% | Duration: 2.1s | Angle: 91°-170°
[12:35:15] FORM WARNING | Keep your back straight against the chair
[12:35:30] SESSION END | Total Reps: 5 | Avg Form: 85% | Avg ROM: 76.4°
```

---

### 2. Camera FPS Improvement (`analyze.py`)

- **`imgsz` parameter** (default `320`): YOLO inference image size. Reduced from 640 → 320 gives ~4× throughput improvement with minimal accuracy loss for PT tracking distances.
- **`frame_skip` parameter** (default `1`): Run YOLO every Nth frame. On skipped frames the raw camera image is shown with the last known pose/angle overlaid. Motion stays smooth; YOLO skeleton updates at the reduced rate.
- **CLI flags added:**
  ```
  python analyze.py webcam --exercise elbow_flexion --camera 0 --imgsz 320 --skip-frames 2
  ```

---

### 3. Annotated Video Download — Web App (`interfaces/app.py`)

The **🎬 Video Analysis** page now runs real YOLO pose analysis instead of a fake progress simulation:

- Calls `analyze_video()` (the `main()` function from `analyze.py`) with `show_video=False`
- Annotated output video is saved to a temp file, displayed inline with `st.video()`, and available for download
- Results (reps, form score, ROM, per-rep table) come from the real `ExerciseSession` object
- Report JSON download reflects actual analysis data

---

### 4. Session Log Analysis Page — Web App (`interfaces/app.py`)

New **📋 Session Logs** page added to the sidebar:

- Dropdown to select any saved session JSON from `sessions/`
- Summary metrics: reps completed, avg form score, avg ROM, tempo consistency σ
- Charts: ROM per rep (bar), form score per rep (line), angle range per rep (area)
- Rep details table
- Recommendations from session analysis
- **Raw Logs viewer**: browse `logfile-XX.log` files from the `logs/` directory, view content inline, download individual log files

---

### 5. Idle/Mid-Movement Phase Detection (`analyze.py`)

Added a fourth exercise phase state to the `ExerciseTracker` state machine:

| State | Condition | Panel Color |
|-------|-----------|-------------|
| `UP` | Angle reached the up threshold ± tolerance | Green |
| `DOWN` | Angle reached the down threshold ± tolerance | Yellow |
| `IDLE` | Angle is between both thresholds (mid-movement) | Orange |
| `NEUTRAL` | Initial state, no movement detected yet | White |

- Rep counting uses a `last_peak_state` tracker so idle frames do not interfere with rep detection — a rep still counts when transitioning `UP → (IDLE) → DOWN` or `DOWN → (IDLE) → UP`
- The panel "Phase:" indicator displays `IDLE` in orange for easy identification

---

### 6. FormAnalyzer Wired into Webcam + Improved Panel (`analyze.py`)

- `FormAnalyzer` (from `src/form_assessment.py`) now runs on every inference frame in `analyze_webcam()`
- Right panel additions:
  - **Status** line: `EXCELLENT` / `GOOD` / `WARNING` / `POOR` / `STOP` with matching color
  - **Feedback messages**: up to 2 exercise-specific cues (trunk lean, hip hike, shoulder shrug, knee valgus, etc.)
- `r` key resets the FormAnalyzer alongside the tracker
- `n` key reinitializes FormAnalyzer for the new exercise type

---

## Update 1 — Initial Build

- YOLO11 pose estimation with `yolo11m-pose.pt`
- Rep counting state machine (UP / DOWN)
- Per-rep form scoring: ROM achievement (40%), smoothness (30%), phase symmetry (30%)
- Exercise configs in `config.yaml` (knee extension, shoulder flexion, squat, hip abduction, elbow flexion, push-up, trunk flexion, hip abduction, seated hip flexion)
- CLI: `python analyze.py webcam / video / image / aigym`
- Streamlit web app: Dashboard, Live Session (WebRTC), Video Analysis, Progress Report, How It Works
- Session export: JSON + CSV to `sessions/`
- `FormAnalyzer` in `src/form_assessment.py`: alignment, compensation detection, symmetry, fatigue tracking, exercise-specific checks
