# Limber

*Physical therapy, between visits.* (Formerly "PT Assist"; the repository folder keeps that name.)

<img src="interfaces/assets/limber-lockup.svg" alt="Limber" width="220">

An intelligent exercise monitoring system using YOLO11 pose estimation to provide real-time feedback on physical therapy exercises.

## Features

- **Real-time pose detection** using YOLO11 pose estimation
- **Rep counting** with state machine logic
- **Form assessment** with biomechanical checks
- **One canonical session record** (local SQLite) with pseudonymous patients, crash-safe logging, and exports in the legacy PTA-Log, JSON, CSV, and text formats
- **Review over time**: trends per exercise, attention flags with evidence, side-by-side comparison, session reviews with notes and next steps, goals, and review summary exports
- **Multi-patient tracker**: caseload roster, program assignment from the pre-built programs, week-by-week adherence, a cross-patient queue, discharge, and a roster export
- **Multiple interfaces**: CLI, the clinic app for therapists, the patient portal, and a programmatic API

## Installation

```bash
# Clone the repository
git clone https://github.com/nathanaelhub/pt-assist.git
cd pt-assist

# Create and activate a virtual environment (Python 3.11-3.13; 3.14 lacks torch wheels)
python3.13 -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt

# Download YOLO11 pose model (required, ~40MB)
mkdir -p models
wget -O models/yolo11m-pose.pt https://github.com/ultralytics/assets/releases/download/v8.3.0/yolo11m-pose.pt
# Or download manually from: https://docs.ultralytics.com/models/yolo11/
```

## Camera Setup

Camera indices (0, 1, 2, etc.) are assigned by your operating system and vary per machine.

**Find your cameras:**
```bash
# List available cameras (macOS)
system_profiler SPCameraDataType

# Or use the built-in scanner
python -c "
import cv2
for i in range(5):
    cap = cv2.VideoCapture(i)
    if cap.isOpened():
        w, h = int(cap.get(3)), int(cap.get(4))
        print(f'Camera {i}: {w}x{h}')
        cap.release()
"
```

**Common camera indices:**
- `0` - Usually the built-in webcam (FaceTime, etc.)
- `1`, `2` - External cameras (USB webcams, DJI Osmo, etc.)

## Quick Start

```bash
# Register a patient (pseudonymous ID only: letters, digits, hyphens)
python interfaces/cli.py patients add P-017 --label "Post-op knee"

# Analyze a video file for that patient
python analyze.py video --input your_video.mp4 --exercise knee_extension --patient P-017

# Start webcam session (default camera 0); without --patient it is recorded under "unassigned"
python analyze.py webcam --exercise shoulder_flexion --patient P-017

# Use a specific camera
python analyze.py webcam --exercise squat --camera 2

# Browse and export what was recorded
python interfaces/cli.py sessions list --patient P-017
python interfaces/cli.py sessions show 3
python interfaces/cli.py export 3 --format all

# Bring pre-existing files in sessions/ and observation_logs/ into the record (once)
python interfaces/cli.py import-legacy --dry-run

# Review a patient's course of care: trends, flags, comparison, session reviews, goals, exports
python interfaces/cli.py review trends P-017 --exercise "Knee Extension" --period 30d
python interfaces/cli.py review flags P-017
python interfaces/cli.py review mark 3 --next-step progress --notes "post-op week 3"
python interfaces/cli.py review export P-017 --format all

# Manage the caseload: programs, adherence, and a cross-patient work queue
python interfaces/cli.py tracker assign P-017 --program knee_rehab --per-week 3
python interfaces/cli.py tracker roster --needs-attention
python interfaces/cli.py tracker queue

# Tune when a patient needs attention (per patient, or --installation)
python interfaces/cli.py review thresholds P-017 --set rom_regression=5
python interfaces/cli.py review thresholds P-017 --exercise "Knee Extension" --set rom_regression=5
python interfaces/cli.py review thresholds P-017 --history

# The clinic app (the therapist side) on http://127.0.0.1:8501/therapist/
python interfaces/cli.py clinic
```

**Live sessions in the browser:** in the clinic app open *Tools → Live session*, pick the patient, the
exercise, the target reps and the camera, and press Start. The browser finds the body points (the video never
leaves it); the same engine counts and records the session as it happens. Stop shows the stored summary with a
link to the session. Switch exercise, Reset reps and Screenshot (a download) work while it runs.
*Tools → Video analysis* analyses a recorded clip: with the clinic model installed (`models/yolo11m-pose.pt`)
on this computer, or in the browser on the hosted demo.

**Limber for patients (home use, demo and study only):** one front page with two doors.

```bash
python scripts/fetch_portal_assets.py                    # once: pose model for patients' browsers, hash-checked
python interfaces/cli.py portal admin set-password       # therapist sign-in (optional on a private machine)
python interfaces/cli.py portal code create P-017        # the patient's access code, shown once
python interfaces/cli.py portal serve                    # front page on http://127.0.0.1:8600
```

Therapists get an **Inbox** for conversations with patients (`python interfaces/cli.py messages inbox`);
messaging is off until turned on per patient. Patients see today's plan, run a guided camera session (their video never leaves their device; only
body-point positions are sent), and see their progress. Details: `specs/007-online-patient-view/`.

### Try the hosted demo

A copy with simulated patients only runs at **<https://limber-demo.vercel.app>**:

- **Patients:** the front page. Sign in with `patient017` (password below) or an access code.
- **Therapists:** the front page's Therapist door, or **<https://limber-demo.vercel.app/therapist>** directly.
  Every page is online: Dashboard, Inbox, Patients, Schedule, the Tools pages (sessions, review, tracker,
  video analysis, live session, how it works), People and My settings.

It uses the same demo sign-ins as below. Access codes are not listed here: they change every time the hosted demo
is reset, and are given out with the demo. The record is invented and reset often, so nothing entered there is
kept. While it is being reset the site answers "The demo is being reset" for a few minutes.

### Try the demo (simulated data)

`scripts/seed_demo.py` writes an invented caseload (pseudonymous IDs only) to `data/demo.db`, with dates
counted back from today. It refuses to write into the real record. Rebuild it on the day you show it:

```bash
python scripts/seed_demo.py                                                        # writes data/demo.db
PTASSIST_DB=data/demo.db python interfaces/cli.py portal serve                     # front page, :8600
PTASSIST_DB=data/demo.db python interfaces/cli.py clinic                          # therapist side, :8501
```

Open **http://127.0.0.1:8600**. These sign-ins exist only in the demo database. Never create them on a real
installation.

| Door | Username | Password | Sees |
|---|---|---|---|
| Therapist sign-in | `therapist` | `limber-demo-2026` | Admin and therapist: every demo patient except P-018, P-022, P-024 |
| Therapist sign-in | `rivera` | `limber-demo-2026` | Therapist: only P-018, P-022, P-024 (caseload separation) |
| Therapist sign-in | `admin` | `limber-demo-2026` | Admin only: People and My settings, no clinical pages |
| Patient, "I have a username and password" | `patient017` | `limber-demo-2026` | P-017 |

Patients can also sign in with an **access code**. New codes are made every time the demo is rebuilt, so they
aren't listed here: `seed_demo.py` prints them and saves them, with the sign-ins above, to `data/demo-logins.txt`
(git-ignored). There's one each for P-017 (knee, steady progress), P-021 (hip, pain rising) and P-023 (shoulder,
has a red-flag message).

For the AI features (an Anthropic key in `.env` as `LIMBER_ANTHROPIC_API_KEY`; a personal `sk-ant-usr-` key also
needs `LIMBER_ANTHROPIC_WORKSPACE_ID`), use **P-021**, which has
summaries, drafts and the coach turned on: Inbox → Draft a reply, Patients → Weekly summary, and the patient's
Coach page. P-023's message shows a draft withheld for a red flag. The user cases, tried by hand in this demo,
are in [`docs/user-cases/Limber-User-Cases.pdf`](docs/user-cases/Limber-User-Cases.pdf) (updated 13 November 2026:
the therapist cases re-run in the clinic app).

**Where data lives:** every session is written to one local SQLite file, `data/ptassist.db`
(set `PTASSIST_DB=/path/to/file.db` to use another location). Exports default to `exports/`.
Both folders are ignored by git. Patients are identified only by a pseudonymous ID; names,
dates of birth, and record numbers are rejected.
**Performance tip:** on older machines run `webcam` with
`--skip-frames 2 --imgsz 320` — YOLO infers every other frame at a
smaller size, which roughly doubles FPS for a small accuracy cost.

**Webcam Controls:**
- `q` - Quit
- `r` - Reset rep count
- `p` - Pause/Resume
- `n` - Next exercise
- `s` - Save frame

## Supported Exercises

| Exercise | Command | Description |
|----------|---------|-------------|
| Knee Extension | `knee_extension` / `knee_extension_right` | Seated leg extension |
| Shoulder Flexion | `shoulder_flexion` / `shoulder_flexion_right` | Standing arm raise |
| Squat | `squat` / `partial_squat` | Bodyweight squat |
| Hip Abduction | `hip_abduction` / `hip_abduction_right` | Side leg raise |
| Hip Flexion | `seated_hip_flexion` / `seated_hip_flexion_right` | Seated knee lift |
| Push-up | `pushup` / `pushup_right` | Upper body exercise |
| Elbow Flexion | `elbow_flexion` / `elbow_flexion_right` | Bicep curl |
| Trunk Flexion | `trunk_flexion` | Seated forward bend |

**Pre-built Programs:** `knee_rehab`, `shoulder_mobility`, `hip_strengthening`, `general_conditioning`

## Running the Tests

```bash
pytest tests/ -v
```

Covers angle math, the rep-counting state machine, form assessment, and
log serialization (`tests/fixtures/` has sample keypoint data).

## Project Structure

```
ai-pt-assistant/
├── analyze.py              # Core analysis engine (pose, rep counting, runner loops)
├── config.yaml             # Exercise configurations
├── requirements.txt        # Dependencies
├── src/
│   ├── utils.py            # Helper functions
│   ├── form_assessment.py  # Form checking
│   ├── session_summary.py  # Clinical summary of one session
│   └── ptlog/              # Canonical record: store, recorder, measures, flags, review, programs, adherence, tracker, views, exports, importer
├── interfaces/
│   ├── cli.py              # Command-line interface (patients, sessions, review, tracker, export, import-legacy)
│   ├── clinic.py           # The clinic app: the therapist side, under /therapist (rules in src/clinic/)
│   ├── patient_portal.py   # The patient service and front page
│   └── vercel_app.py       # Both, as one app for the hosted demo
├── specs/                  # Spec Kit feature specs, plans, and tasks
├── data/                   # ptassist.db (created on first run, git-ignored)
├── exports/                # Session exports (git-ignored)
└── tests/                  # Test suite (pytest)
```

## Hosting

Limber can run on one host behind HTTPS for home use by study participants. See `docs/DEPLOYMENT.md`
(start-up checks, encrypted backups, restore, runbook). Nothing is hosted by default.

## Documentation

- [docs/PROJECT_OVERVIEW.md](docs/PROJECT_OVERVIEW.md) - Detailed project documentation
- [docs/presentation/slides.md](docs/presentation/slides.md) - Classroom presentation
- [config.yaml](config.yaml) - Exercise configurations with clinical notes

## Requirements

- Python 3.8+
- Webcam (for live sessions)
- See `requirements.txt` for Python packages

## License

Educational project - see LICENSE for details.
