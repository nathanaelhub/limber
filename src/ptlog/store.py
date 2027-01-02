"""
SessionStore — the single writer (and reader) of the canonical PT session log.

One SQLite file, WAL journal, synchronous=FULL, one committed transaction per event so
that every rep, partial rep, form event, and control event is durable within a second of
the engine reporting it (FR-010). Frame samples are batched. Schema changes are forward-
only migrations recorded in `schema_version` (constitution II).
"""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable, Dict, List, Optional

from .privacy import validate_label, validate_notes, validate_patient_id
from . import backend, thresholds
from .models import (
    PTLogError,
    Media,
    Entry,
    Message,
    AccessStatus,
    AuditEntry,
    PortalError,
    PortalSignIn,
    Account,
    Invitation,
    Appointment,
    Attachment,
    Plan,
    PlanArchived,
    PlanNotFound,
    PLAN_STATUSES,
    ThresholdChange,
    ThresholdValidationError,
    ADHERENCE_THRESHOLD_DEFAULT,
    GAP_DAYS_DEFAULT,
    Assignment,
    AssignmentValidationError,
    InstrumentAssignment,
    Transcription,
    Discharge,
    NEXT_STEPS,
    UNASSIGNED_ID,
    UNASSIGNED_LABEL,
    BuiltinPatientError,
    Goal,
    GoalValidationError,
    Review,
    ReviewValidationError,
    ControlEvent,
    DeleteReport,
    DuplicatePatientError,
    ExerciseSet,
    ExerciseSetInfo,
    FormEvent,
    FrameSample,
    LedgerRow,
    LogRow,
    PartialRepEvent,
    Patient,
    PatientNotFoundError,
    RepEvent,
    Session,
    SessionNotFoundError,
    SessionSummaryRow,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
SCHEMA_VERSION = 20

SCHEMA_V1_SQL = """
CREATE TABLE IF NOT EXISTS schema_version (
    version     INTEGER PRIMARY KEY,
    applied_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS patients (
    id          TEXT PRIMARY KEY COLLATE NOCASE,
    label       TEXT,
    notes       TEXT,
    created_at  TEXT NOT NULL,
    is_builtin  INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS sessions (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id          TEXT NOT NULL REFERENCES patients(id) ON DELETE CASCADE ON UPDATE CASCADE,
    schema_version      INTEGER NOT NULL,
    source              TEXT NOT NULL CHECK (source IN ('webcam', 'video')),
    source_ref          TEXT NOT NULL DEFAULT '',
    source_extras       TEXT,
    status              TEXT NOT NULL CHECK (status IN ('running', 'completed', 'interrupted')),
    start_time          TEXT NOT NULL,
    end_time            TEXT,
    total_reps          INTEGER,
    avg_form_score      REAL,
    avg_rom             REAL,
    duration_seconds    REAL,
    interrupted_reason  TEXT
);
CREATE INDEX IF NOT EXISTS idx_sessions_patient_start ON sessions(patient_id, start_time DESC);
CREATE INDEX IF NOT EXISTS idx_sessions_status ON sessions(status);

CREATE TABLE IF NOT EXISTS exercise_sets (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id      INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    ordinal         INTEGER NOT NULL,
    exercise_key    TEXT NOT NULL,
    exercise_name   TEXT NOT NULL,
    side            TEXT NOT NULL CHECK (side IN ('left', 'right', 'bilateral')),
    target_reps     INTEGER NOT NULL,
    up_angle        REAL NOT NULL,
    down_angle      REAL NOT NULL,
    start_time      TEXT NOT NULL,
    end_time        TEXT
);
CREATE INDEX IF NOT EXISTS idx_sets_session ON exercise_sets(session_id, ordinal);

CREATE TABLE IF NOT EXISTS reps (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    set_id            INTEGER NOT NULL REFERENCES exercise_sets(id) ON DELETE CASCADE,
    rep_number        INTEGER NOT NULL,
    min_angle         REAL NOT NULL,
    max_angle         REAL NOT NULL,
    rom               REAL NOT NULL,
    duration_seconds  REAL NOT NULL,
    form_score        REAL NOT NULL,
    timestamp         TEXT NOT NULL,
    frame_num         INTEGER NOT NULL DEFAULT 0,
    out_of_range      INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_reps_set ON reps(set_id, timestamp, frame_num);

CREATE TABLE IF NOT EXISTS partial_reps (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    set_id            INTEGER NOT NULL REFERENCES exercise_sets(id) ON DELETE CASCADE,
    reason            TEXT NOT NULL CHECK (reason IN ('insufficient_rom', 'reversed_early', 'interrupted')),
    min_angle         REAL NOT NULL,
    max_angle         REAL NOT NULL,
    rom               REAL NOT NULL,
    duration_seconds  REAL NOT NULL,
    timestamp         TEXT NOT NULL,
    frame_num         INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_partials_set ON partial_reps(set_id, timestamp, frame_num);

CREATE TABLE IF NOT EXISTS form_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    set_id      INTEGER NOT NULL REFERENCES exercise_sets(id) ON DELETE CASCADE,
    severity    TEXT NOT NULL CHECK (severity IN ('suggestion', 'warning', 'stop')),
    status      TEXT NOT NULL,
    message     TEXT NOT NULL,
    body_part   TEXT,
    timestamp   TEXT NOT NULL,
    frame_num   INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_form_set ON form_events(set_id, timestamp, frame_num);

CREATE TABLE IF NOT EXISTS control_events (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id          INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    kind                TEXT NOT NULL CHECK (kind IN ('switch', 'reset')),
    from_exercise       TEXT,
    to_exercise         TEXT,
    rep_count_at_reset  INTEGER,
    timestamp           TEXT NOT NULL,
    frame_num           INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_control_session ON control_events(session_id, timestamp, frame_num);

CREATE TABLE IF NOT EXISTS frame_samples (
    set_id      INTEGER NOT NULL REFERENCES exercise_sets(id) ON DELETE CASCADE,
    frame_num   INTEGER NOT NULL,
    timestamp   TEXT NOT NULL,
    angle       REAL NOT NULL,
    state       TEXT NOT NULL,
    rep_count   INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_frame_samples_set_frame ON frame_samples(set_id, frame_num);

CREATE TABLE IF NOT EXISTS exports (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    format      TEXT NOT NULL CHECK (format IN ('pta_log', 'observation_json', 'csv_report', 'text_log')),
    path        TEXT NOT NULL,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS import_ledger (
    file_sha256  TEXT PRIMARY KEY,
    source_path  TEXT NOT NULL,
    session_id   INTEGER REFERENCES sessions(id) ON DELETE SET NULL,
    outcome      TEXT NOT NULL CHECK (outcome IN ('imported', 'duplicate', 'malformed')),
    reason       TEXT,
    imported_at  TEXT NOT NULL
);
"""

SCHEMA_V2_SQL = """
CREATE TABLE IF NOT EXISTS reviews (
    session_id   INTEGER PRIMARY KEY REFERENCES sessions(id) ON DELETE CASCADE,
    reviewed_at  TEXT NOT NULL,
    notes        TEXT,
    next_step    TEXT NOT NULL CHECK (next_step IN ('continue', 'progress', 'regress', 'hold'))
);

CREATE TABLE IF NOT EXISTS goals (
    patient_id     TEXT NOT NULL REFERENCES patients(id) ON DELETE CASCADE ON UPDATE CASCADE,
    exercise_name  TEXT NOT NULL,
    target_rom     REAL CHECK (target_rom IS NULL OR (target_rom >= 1 AND target_rom <= 180)),
    target_reps    INTEGER CHECK (target_reps IS NULL OR target_reps >= 1),
    set_at         TEXT NOT NULL,
    PRIMARY KEY (patient_id, exercise_name),
    CHECK (target_rom IS NOT NULL OR target_reps IS NOT NULL)
);

CREATE TABLE IF NOT EXISTS review_settings (
    patient_id  TEXT PRIMARY KEY REFERENCES patients(id) ON DELETE CASCADE ON UPDATE CASCADE,
    gap_days    INTEGER NOT NULL DEFAULT 7 CHECK (gap_days BETWEEN 1 AND 90)
);

CREATE TABLE IF NOT EXISTS review_exports (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id  TEXT NOT NULL REFERENCES patients(id) ON DELETE CASCADE,
    format      TEXT NOT NULL CHECK (format IN ('review_report', 'review_csv')),
    period      TEXT NOT NULL,
    path        TEXT NOT NULL,
    created_at  TEXT NOT NULL
);
"""

# Forward-only migrations: (version, sql). Applied in order on open().
SCHEMA_V3_SQL = """
CREATE TABLE IF NOT EXISTS assignments (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id         TEXT NOT NULL REFERENCES patients(id) ON DELETE CASCADE ON UPDATE CASCADE,
    program_id         TEXT NOT NULL,
    program_name       TEXT NOT NULL,
    exercise_keys      TEXT NOT NULL,
    sessions_per_week  INTEGER NOT NULL CHECK (sessions_per_week BETWEEN 1 AND 14),
    start_date         TEXT NOT NULL,
    end_date           TEXT,
    created_at         TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_assignments_patient ON assignments(patient_id, start_date);

CREATE TABLE IF NOT EXISTS discharges (
    patient_id     TEXT PRIMARY KEY REFERENCES patients(id) ON DELETE CASCADE ON UPDATE CASCADE,
    discharged_on  TEXT NOT NULL,
    reason         TEXT,
    created_at     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tracker_settings (
    id                   INTEGER PRIMARY KEY CHECK (id = 1),
    adherence_threshold  INTEGER NOT NULL DEFAULT 60 CHECK (adherence_threshold BETWEEN 1 AND 100)
);
INSERT OR IGNORE INTO tracker_settings (id, adherence_threshold) VALUES (1, 60);
"""

# v4 (feature 005): attention thresholds. The old per-patient gap and installation adherence
# settings are copied; their tables stay in place and are no longer read.
SCHEMA_V4_SQL = """
CREATE TABLE IF NOT EXISTS patient_thresholds (
    patient_id  TEXT NOT NULL REFERENCES patients(id) ON DELETE CASCADE ON UPDATE CASCADE,
    key         TEXT NOT NULL,
    value       INTEGER NOT NULL CHECK (typeof(value) = 'integer'),
    PRIMARY KEY (patient_id, key)
);
CREATE TABLE IF NOT EXISTS installation_thresholds (
    key    TEXT PRIMARY KEY,
    value  INTEGER NOT NULL CHECK (typeof(value) = 'integer')
);
INSERT OR IGNORE INTO patient_thresholds (patient_id, key, value)
    SELECT patient_id, 'practice_gap', gap_days FROM review_settings;
INSERT OR IGNORE INTO installation_thresholds (key, value)
    SELECT 'adherence', adherence_threshold FROM tracker_settings WHERE adherence_threshold <> 60;
"""

# v5 (feature 006): per-exercise threshold overrides and the history of threshold changes.
SCHEMA_V5_SQL = """
CREATE TABLE IF NOT EXISTS exercise_thresholds (
    patient_id     TEXT NOT NULL REFERENCES patients(id) ON DELETE CASCADE ON UPDATE CASCADE,
    exercise_name  TEXT NOT NULL,
    key            TEXT NOT NULL,
    value          INTEGER NOT NULL CHECK (typeof(value) = 'integer'),
    PRIMARY KEY (patient_id, exercise_name, key)
);
CREATE TABLE IF NOT EXISTS threshold_changes (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    changed_at     TEXT NOT NULL,
    scope          TEXT NOT NULL CHECK (scope IN ('patient', 'exercise', 'installation')),
    patient_id     TEXT REFERENCES patients(id) ON DELETE CASCADE ON UPDATE CASCADE,
    exercise_name  TEXT,
    key            TEXT NOT NULL,
    old_value      INTEGER,
    new_value      INTEGER
);
CREATE INDEX IF NOT EXISTS idx_threshold_changes_patient ON threshold_changes(patient_id, id);
"""

# v6 (feature 007): the patient portal's access codes, sign-ins, and access history.
SCHEMA_V6_SQL = """
CREATE TABLE IF NOT EXISTS portal_access (
    patient_id    TEXT PRIMARY KEY REFERENCES patients(id) ON DELETE CASCADE ON UPDATE CASCADE,
    code_lookup   TEXT NOT NULL UNIQUE,
    created_at    TEXT NOT NULL,
    expires_at    TEXT NOT NULL,
    revoked_at    TEXT,
    last_used_at  TEXT
);
CREATE TABLE IF NOT EXISTS portal_sessions (
    token_hash    TEXT PRIMARY KEY,
    patient_id    TEXT NOT NULL REFERENCES patients(id) ON DELETE CASCADE ON UPDATE CASCADE,
    created_at    TEXT NOT NULL,
    last_seen_at  TEXT NOT NULL,
    expires_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_portal_sessions_patient ON portal_sessions(patient_id);
CREATE TABLE IF NOT EXISTS portal_audit (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    at          TEXT NOT NULL,
    patient_id  TEXT REFERENCES patients(id) ON DELETE CASCADE ON UPDATE CASCADE,
    event       TEXT NOT NULL CHECK (event IN ('code_created', 'code_revoked', 'login_ok', 'login_failed',
                'locked_out', 'logout', 'live_start', 'live_end', 'live_interrupted', 'live_refused')),
    client      TEXT,
    detail      TEXT
);
CREATE INDEX IF NOT EXISTS idx_portal_audit_patient ON portal_audit(patient_id, id);
"""

# v7 (feature 007, US6): the therapist password, therapist sign-ins and single-use passes, and their history.
SCHEMA_V7_SQL = """
CREATE TABLE IF NOT EXISTS portal_admin (
    id             INTEGER PRIMARY KEY CHECK (id = 1),
    salt           TEXT NOT NULL,
    password_hash  TEXT NOT NULL,
    updated_at     TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS admin_signins (
    token_hash  TEXT PRIMARY KEY,
    kind        TEXT NOT NULL CHECK (kind IN ('pass', 'signin')),
    created_at  TEXT NOT NULL,
    expires_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS admin_audit (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    at      TEXT NOT NULL,
    event   TEXT NOT NULL CHECK (event IN ('password_set', 'password_cleared', 'login_ok', 'login_failed',
            'locked_out', 'logout')),
    client  TEXT
);
"""

# v8 (feature 008): one conversation per patient with the therapist.
SCHEMA_V8_SQL = """
CREATE TABLE IF NOT EXISTS conversations (
    patient_id  TEXT PRIMARY KEY REFERENCES patients(id) ON DELETE CASCADE ON UPDATE CASCADE,
    enabled     INTEGER NOT NULL DEFAULT 0 CHECK (enabled IN (0, 1)),
    updated_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id  TEXT NOT NULL REFERENCES patients(id) ON DELETE CASCADE ON UPDATE CASCADE,
    sender      TEXT NOT NULL CHECK (sender IN ('patient', 'therapist')),
    body        TEXT NOT NULL,
    sent_at     TEXT NOT NULL,
    read_at     TEXT,
    removed_at  TEXT,
    warned      INTEGER NOT NULL DEFAULT 0 CHECK (warned IN (0, 1))
);
CREATE INDEX IF NOT EXISTS idx_messages_patient ON messages(patient_id, id);
CREATE TABLE IF NOT EXISTS message_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    at          TEXT NOT NULL,
    patient_id  TEXT NOT NULL REFERENCES patients(id) ON DELETE CASCADE ON UPDATE CASCADE,
    event       TEXT NOT NULL CHECK (event IN ('enabled', 'disabled', 'sent', 'sent_despite_warning', 'read', 'removed')),
    sender      TEXT,
    message_id  INTEGER
);
"""

# v9 (feature 010): patient-reported entries, and new access-history events. SQLite cannot alter a
# CHECK constraint, so portal_audit is rebuilt by the documented recipe: foreign keys off (outside a
# transaction), copy, drop, rename, check. A test upgrades a real v8 record and counts every row.
SCHEMA_V9_SQL = """
PRAGMA foreign_keys=OFF;
BEGIN;
CREATE TABLE IF NOT EXISTS entries (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id    TEXT NOT NULL REFERENCES patients(id) ON DELETE CASCADE ON UPDATE CASCADE,
    kind          TEXT NOT NULL CHECK (kind IN ('checkin', 'questionnaire', 'medication', 'sleep')),
    schema_version INTEGER NOT NULL DEFAULT 1,
    recorded_at   TEXT NOT NULL,
    received_at   TEXT NOT NULL,
    phase         TEXT NOT NULL CHECK (phase IN ('before', 'after', 'standalone')),
    session_id    INTEGER REFERENCES sessions(id) ON DELETE SET NULL,
    score         REAL,
    payload       TEXT NOT NULL,
    client_id     TEXT NOT NULL,
    warned        INTEGER NOT NULL DEFAULT 0 CHECK (warned IN (0, 1)),
    time_adjusted INTEGER NOT NULL DEFAULT 0 CHECK (time_adjusted IN (0, 1)),
    note_removed  INTEGER NOT NULL DEFAULT 0 CHECK (note_removed IN (0, 1)),
    reviewed_at   TEXT,
    UNIQUE (patient_id, client_id)
);
CREATE INDEX IF NOT EXISTS idx_entries_patient_time ON entries(patient_id, kind, recorded_at);
CREATE TABLE portal_audit_v9 (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    at          TEXT NOT NULL,
    patient_id  TEXT REFERENCES patients(id) ON DELETE CASCADE ON UPDATE CASCADE,
    event       TEXT NOT NULL CHECK (event IN ('code_created', 'code_revoked', 'login_ok', 'login_failed',
                'locked_out', 'logout', 'live_start', 'live_end', 'live_interrupted', 'live_refused',
                'entry_stored', 'entry_note_removed')),
    client      TEXT,
    detail      TEXT
);
INSERT INTO portal_audit_v9 (id, at, patient_id, event, client, detail)
    SELECT id, at, patient_id, event, client, detail FROM portal_audit;
DROP TABLE portal_audit;
ALTER TABLE portal_audit_v9 RENAME TO portal_audit;
CREATE INDEX IF NOT EXISTS idx_portal_audit_patient ON portal_audit(patient_id, id);
COMMIT;
PRAGMA foreign_keys=ON;
"""

# v10 (feature 011): media uploads. Files live under data/media/<patient>/<id>.<ext>; these rows
# are their only index. The access-history table is rebuilt again for the media events.
SCHEMA_V10_SQL = """
PRAGMA foreign_keys=OFF;
BEGIN;
CREATE TABLE IF NOT EXISTS media (
    id            TEXT PRIMARY KEY,
    patient_id    TEXT NOT NULL REFERENCES patients(id) ON DELETE CASCADE ON UPDATE CASCADE,
    kind          TEXT NOT NULL CHECK (kind IN ('clip', 'voice')),
    ext           TEXT NOT NULL,
    container     TEXT NOT NULL,
    codec         TEXT NOT NULL,
    bytes         INTEGER NOT NULL,
    duration      REAL NOT NULL,
    width         INTEGER NOT NULL DEFAULT 0,
    height        INTEGER NOT NULL DEFAULT 0,
    sha256        TEXT NOT NULL,
    caption       TEXT NOT NULL DEFAULT '',
    warned        INTEGER NOT NULL DEFAULT 0 CHECK (warned IN (0, 1)),
    created_at    TEXT NOT NULL,
    reviewed_at   TEXT,
    deleted_at    TEXT,
    deleted_by    TEXT CHECK (deleted_by IN ('patient', 'therapist', 'retention', 'missing')),
    message_id    INTEGER REFERENCES messages(id) ON DELETE SET NULL,
    backed_up_at  TEXT
);
CREATE INDEX IF NOT EXISTS idx_media_patient ON media(patient_id, created_at);
CREATE TABLE IF NOT EXISTS media_uploads (
    id            TEXT PRIMARY KEY,
    patient_id    TEXT NOT NULL REFERENCES patients(id) ON DELETE CASCADE ON UPDATE CASCADE,
    kind          TEXT NOT NULL CHECK (kind IN ('clip', 'voice')),
    total_bytes   INTEGER NOT NULL,
    chunk_bytes   INTEGER NOT NULL,
    sha256        TEXT NOT NULL,
    started_at    TEXT NOT NULL,
    expires_at    TEXT NOT NULL
);
CREATE TABLE portal_audit_v10 (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    at          TEXT NOT NULL,
    patient_id  TEXT REFERENCES patients(id) ON DELETE CASCADE ON UPDATE CASCADE,
    event       TEXT NOT NULL CHECK (event IN ('code_created', 'code_revoked', 'login_ok', 'login_failed',
                'locked_out', 'logout', 'live_start', 'live_end', 'live_interrupted', 'live_refused',
                'entry_stored', 'entry_note_removed',
                'upload_started', 'upload_stored', 'upload_rejected', 'media_viewed', 'media_reviewed',
                'media_deleted')),
    client      TEXT,
    detail      TEXT
);
INSERT INTO portal_audit_v10 (id, at, patient_id, event, client, detail)
    SELECT id, at, patient_id, event, client, detail FROM portal_audit;
DROP TABLE portal_audit;
ALTER TABLE portal_audit_v10 RENAME TO portal_audit;
CREATE INDEX IF NOT EXISTS idx_portal_audit_patient ON portal_audit(patient_id, id);
COMMIT;
PRAGMA foreign_keys=ON;
"""

# v11 (feature 012): exercise logged without the camera. `sessions.source` must also allow 'diary',
# and SQLite cannot alter a CHECK constraint, so the table is rebuilt by the documented recipe.
# Order matters: foreign keys OFF first (outside a transaction), copy, DROP the old table, then
# RENAME. Never rename first: modern SQLite rewrites child-table references to follow a rename, and
# with foreign keys ON the DROP would cascade and delete every set, rep, review, and entry. A test
# upgrades a realistic previous-version record and compares every table's row count.
SCHEMA_V11_SQL = """
PRAGMA foreign_keys=OFF;
BEGIN;
CREATE TABLE sessions_v11 (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id          TEXT NOT NULL REFERENCES patients(id) ON DELETE CASCADE ON UPDATE CASCADE,
    schema_version      INTEGER NOT NULL,
    source              TEXT NOT NULL CHECK (source IN ('webcam', 'video', 'diary')),
    source_ref          TEXT NOT NULL DEFAULT '',
    source_extras       TEXT,
    status              TEXT NOT NULL CHECK (status IN ('running', 'completed', 'interrupted')),
    start_time          TEXT NOT NULL,
    end_time            TEXT,
    total_reps          INTEGER,
    avg_form_score      REAL,
    avg_rom             REAL,
    duration_seconds    REAL,
    interrupted_reason  TEXT
);
INSERT INTO sessions_v11 (id, patient_id, schema_version, source, source_ref, source_extras, status, start_time,
                          end_time, total_reps, avg_form_score, avg_rom, duration_seconds, interrupted_reason)
    SELECT id, patient_id, schema_version, source, source_ref, source_extras, status, start_time,
           end_time, total_reps, avg_form_score, avg_rom, duration_seconds, interrupted_reason FROM sessions;
DROP TABLE sessions;
ALTER TABLE sessions_v11 RENAME TO sessions;
CREATE INDEX IF NOT EXISTS idx_sessions_patient_start ON sessions(patient_id, start_time DESC);
CREATE INDEX IF NOT EXISTS idx_sessions_status ON sessions(status);
ALTER TABLE exercise_sets ADD COLUMN reported_reps INTEGER;
ALTER TABLE exercise_sets ADD COLUMN reported_sets INTEGER;
ALTER TABLE exercise_sets ADD COLUMN effort INTEGER;
CREATE TABLE IF NOT EXISTS patient_settings (
    patient_id     TEXT PRIMARY KEY REFERENCES patients(id) ON DELETE CASCADE ON UPDATE CASCADE,
    diary_enabled  INTEGER NOT NULL DEFAULT 1 CHECK (diary_enabled IN (0, 1)),
    medications    TEXT NOT NULL DEFAULT '[]',
    updated_at     TEXT NOT NULL
);
COMMIT;
PRAGMA foreign_keys=ON;
"""

# v12 (feature 013): which questionnaire a patient answers, how often, and from when. Nothing is
# rebuilt: `entries.kind` has allowed 'questionnaire' since v9. The partial unique index is what keeps
# one live assignment per instrument per patient while every ended one stays as history.
SCHEMA_V12_SQL = """
CREATE TABLE IF NOT EXISTS instrument_assignments (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id      TEXT NOT NULL REFERENCES patients(id) ON DELETE CASCADE ON UPDATE CASCADE,
    instrument_key  TEXT NOT NULL,
    interval        TEXT NOT NULL CHECK (interval IN ('once', 'weekly', 'fortnightly', 'monthly')),
    start_date      TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    ended_at        TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_one_live_assignment
    ON instrument_assignments(patient_id, instrument_key) WHERE ended_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_assignments_patient ON instrument_assignments(patient_id, id);
"""

# v13 (feature 014): what the host wrote out from a voice note. The link from a recording to the
# message it arrived as already exists (`media.message_id`, added in feature 011), so nothing is
# altered here: one new table, one row per recording.
SCHEMA_V13_SQL = """
CREATE TABLE IF NOT EXISTS transcriptions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    media_id    TEXT NOT NULL UNIQUE REFERENCES media(id) ON DELETE CASCADE ON UPDATE CASCADE,
    state       TEXT NOT NULL CHECK (state IN ('queued', 'running', 'done', 'failed')),
    attempts    INTEGER NOT NULL DEFAULT 0,
    model       TEXT,
    text        TEXT,
    warned      INTEGER NOT NULL DEFAULT 0 CHECK (warned IN (0, 1)),
    removed_at  TEXT,
    reason      TEXT,
    seconds     REAL,
    queued_at   TEXT NOT NULL,
    started_at  TEXT,
    finished_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_transcriptions_state ON transcriptions(state, id);
"""

# v14 (feature 016): one account per person, with a role; invitations an admin hands out; which therapist
# each patient belongs to; and the history of who changed whom. The shared therapist password of v7 becomes
# the first account, an admin who is also a therapist, and every existing patient joins its caseload.
SCHEMA_V14_SQL = """
CREATE TABLE IF NOT EXISTS accounts (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    username       TEXT NOT NULL UNIQUE COLLATE NOCASE,
    display_name   TEXT NOT NULL,
    role           TEXT NOT NULL CHECK (role IN ('admin', 'therapist', 'patient')),
    is_admin       INTEGER NOT NULL DEFAULT 0 CHECK (is_admin IN (0, 1)),
    patient_id     TEXT UNIQUE REFERENCES patients(id) ON DELETE CASCADE ON UPDATE CASCADE,
    salt           TEXT,
    password_hash  TEXT,
    status         TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'disabled')),
    prefs          TEXT NOT NULL DEFAULT '{}',
    created_at     TEXT NOT NULL,
    CHECK ((role = 'patient') = (patient_id IS NOT NULL)),
    CHECK (role <> 'admin' OR is_admin = 1),
    CHECK (role <> 'patient' OR is_admin = 0)
);
CREATE TABLE IF NOT EXISTS caseloads (
    patient_id    TEXT PRIMARY KEY REFERENCES patients(id) ON DELETE CASCADE ON UPDATE CASCADE,
    therapist_id  INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_caseloads_therapist ON caseloads(therapist_id);
CREATE TABLE IF NOT EXISTS invitations (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    token_hash    TEXT NOT NULL UNIQUE,
    role          TEXT NOT NULL CHECK (role IN ('admin', 'therapist', 'patient')),
    make_admin    INTEGER NOT NULL DEFAULT 0 CHECK (make_admin IN (0, 1)),
    therapist_id  INTEGER REFERENCES accounts(id) ON DELETE CASCADE,
    patient_id    TEXT REFERENCES patients(id) ON DELETE CASCADE ON UPDATE CASCADE,
    created_by    INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
    created_at    TEXT NOT NULL,
    expires_at    TEXT NOT NULL,
    used_at       TEXT,
    used_by       INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
    revoked_at    TEXT
);
CREATE TABLE IF NOT EXISTS account_audit (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    at       TEXT NOT NULL,
    event    TEXT NOT NULL CHECK (event IN ('account_created', 'invite_created', 'invite_used', 'invite_revoked',
             'account_disabled', 'account_enabled', 'patient_reassigned', 'prefs_changed')),
    actor    INTEGER,
    subject  TEXT
);
INSERT INTO accounts (username, display_name, role, is_admin, salt, password_hash, status, prefs, created_at)
    SELECT 'therapist', 'Therapist', 'therapist', 1, salt, password_hash, 'active', '{}', updated_at FROM portal_admin;
INSERT INTO caseloads (patient_id, therapist_id)
    SELECT p.id, a.id FROM patients p JOIN accounts a ON a.username = 'therapist' WHERE p.is_builtin = 0;
DROP TABLE admin_signins;
CREATE TABLE admin_signins (
    token_hash  TEXT PRIMARY KEY,
    kind        TEXT NOT NULL CHECK (kind IN ('pass', 'signin')),
    account_id  INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    created_at  TEXT NOT NULL,
    expires_at  TEXT NOT NULL
);
DROP TABLE portal_admin;
ALTER TABLE patient_settings ADD COLUMN prefs TEXT NOT NULL DEFAULT '{}';
"""

# v15 (feature 017): plans of care. Every patient gets one active plan and every existing row that
# belongs to an episode is assigned to it, so nothing reads differently after the upgrade. The new
# `plan_id` columns carry no foreign key: SQLite cannot add one to an existing table without a rebuild,
# and the plans go with the patient anyway (ON DELETE CASCADE from patients). Attachments live in their
# own table because `media.kind` is a CHECK constraint, and a rebuild of media is not worth it.
SCHEMA_V15_SQL = """
CREATE TABLE IF NOT EXISTS plans_of_care (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id         TEXT NOT NULL REFERENCES patients(id) ON DELETE CASCADE ON UPDATE CASCADE,
    title              TEXT NOT NULL,
    diagnosis          TEXT NOT NULL DEFAULT '',
    diagnosis_visible  INTEGER NOT NULL DEFAULT 0 CHECK (diagnosis_visible IN (0, 1)),
    start_date         TEXT NOT NULL,
    end_date           TEXT,
    status             TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'completed', 'archived')),
    created_at         TEXT NOT NULL,
    archived_at        TEXT
);
CREATE INDEX IF NOT EXISTS idx_plans_patient ON plans_of_care(patient_id, id);
INSERT INTO plans_of_care (patient_id, title, start_date, created_at)
    SELECT id, 'Plan of care', substr(created_at, 1, 10), created_at FROM patients;
ALTER TABLE messages ADD COLUMN plan_id INTEGER;
ALTER TABLE sessions ADD COLUMN plan_id INTEGER;
ALTER TABLE entries ADD COLUMN plan_id INTEGER;
ALTER TABLE media ADD COLUMN plan_id INTEGER;
ALTER TABLE assignments ADD COLUMN plan_id INTEGER;
ALTER TABLE instrument_assignments ADD COLUMN plan_id INTEGER;
UPDATE messages SET plan_id = (SELECT id FROM plans_of_care p WHERE p.patient_id = messages.patient_id);
UPDATE sessions SET plan_id = (SELECT id FROM plans_of_care p WHERE p.patient_id = sessions.patient_id);
UPDATE entries SET plan_id = (SELECT id FROM plans_of_care p WHERE p.patient_id = entries.patient_id);
UPDATE media SET plan_id = (SELECT id FROM plans_of_care p WHERE p.patient_id = media.patient_id);
UPDATE assignments SET plan_id = (SELECT id FROM plans_of_care p WHERE p.patient_id = assignments.patient_id);
UPDATE instrument_assignments SET plan_id =
    (SELECT id FROM plans_of_care p WHERE p.patient_id = instrument_assignments.patient_id);
CREATE INDEX IF NOT EXISTS idx_messages_plan ON messages(plan_id, id);
CREATE TABLE IF NOT EXISTS appointments (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_id               INTEGER NOT NULL REFERENCES plans_of_care(id) ON DELETE CASCADE,
    patient_id            TEXT NOT NULL REFERENCES patients(id) ON DELETE CASCADE ON UPDATE CASCADE,
    starts_at             TEXT NOT NULL,
    minutes               INTEGER NOT NULL CHECK (minutes BETWEEN 5 AND 480),
    note                  TEXT NOT NULL DEFAULT '',
    status                TEXT NOT NULL DEFAULT 'scheduled' CHECK (status IN ('scheduled', 'cancelled')),
    reschedule_requested  INTEGER NOT NULL DEFAULT 0 CHECK (reschedule_requested IN (0, 1)),
    request_note          TEXT NOT NULL DEFAULT '',
    response_note         TEXT NOT NULL DEFAULT '',
    created_at            TEXT NOT NULL,
    updated_at            TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_appointments_patient ON appointments(patient_id, starts_at);
CREATE TABLE IF NOT EXISTS attachments (
    id          TEXT PRIMARY KEY,
    patient_id  TEXT NOT NULL REFERENCES patients(id) ON DELETE CASCADE ON UPDATE CASCADE,
    message_id  INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    plan_id     INTEGER NOT NULL,
    kind        TEXT NOT NULL CHECK (kind IN ('photo', 'document')),
    ext         TEXT NOT NULL,
    mime        TEXT NOT NULL,
    bytes       INTEGER NOT NULL,
    width       INTEGER NOT NULL DEFAULT 0,
    height      INTEGER NOT NULL DEFAULT 0,
    sha256      TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    deleted_at  TEXT,
    deleted_by  TEXT CHECK (deleted_by IN ('patient', 'therapist', 'retention'))
);
CREATE INDEX IF NOT EXISTS idx_attachments_message ON attachments(message_id);
CREATE TABLE IF NOT EXISTS clinic_settings (
    key    TEXT PRIMARY KEY,
    value  TEXT NOT NULL
);
"""

SCHEMA_V16_SQL = """
CREATE TABLE IF NOT EXISTS assist_switches (
    patient_id     TEXT PRIMARY KEY REFERENCES patients(id) ON DELETE CASCADE ON UPDATE CASCADE,
    summaries      INTEGER NOT NULL DEFAULT 0 CHECK (summaries IN (0, 1)),
    coach          INTEGER NOT NULL DEFAULT 0 CHECK (coach IN (0, 1)),
    summaries_at   TEXT,
    coach_at       TEXT,
    updated_by     INTEGER
);
CREATE TABLE IF NOT EXISTS assist_calls (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    at             TEXT NOT NULL,
    patient_id     TEXT NOT NULL,
    account_id     INTEGER,
    purpose        TEXT NOT NULL CHECK (purpose IN ('summary', 'draft', 'coach')),
    model          TEXT NOT NULL,
    input_tokens   INTEGER NOT NULL DEFAULT 0,
    output_tokens  INTEGER NOT NULL DEFAULT 0,
    outcome        TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_assist_calls_account ON assist_calls(account_id, at);
CREATE TABLE IF NOT EXISTS therapist_notes (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id   TEXT NOT NULL REFERENCES patients(id) ON DELETE CASCADE ON UPDATE CASCADE,
    plan_id      INTEGER,
    body         TEXT NOT NULL,
    ai_drafted   INTEGER NOT NULL DEFAULT 0 CHECK (ai_drafted IN (0, 1)),
    edited       INTEGER NOT NULL DEFAULT 0 CHECK (edited IN (0, 1)),
    account_id   INTEGER,
    created_at   TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS message_handled (
    message_id   INTEGER PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,
    how          TEXT NOT NULL CHECK (how IN ('phone')),
    account_id   INTEGER,
    at           TEXT NOT NULL
);
ALTER TABLE messages ADD COLUMN from_draft INTEGER NOT NULL DEFAULT 0;
"""

# v18 (feature 020): the sign-in limiter's counts, so every hosted instance sees the same failures. Clients are
# stored only as a hash, so no address or username is kept.
SCHEMA_V18_SQL = """
CREATE TABLE IF NOT EXISTS login_failures (
    client  TEXT NOT NULL,
    at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS login_failures_client ON login_failures (client, at);
CREATE INDEX IF NOT EXISTS login_failures_at ON login_failures (at);
CREATE TABLE IF NOT EXISTS login_lockouts (
    client  TEXT PRIMARY KEY,
    until   TEXT NOT NULL
);
"""

# v19 (feature 021): one upgrade for three stories, so the hosted demo is reset once. Per-exercise details of a
# program (N1), a time the patient proposes when asking to move a visit (N2), and which staff account a sign-in event
# belongs to (N4).
SCHEMA_V19_SQL = """
ALTER TABLE assignments ADD COLUMN exercise_details TEXT NOT NULL DEFAULT '{}';
ALTER TABLE appointments ADD COLUMN requested_starts_at TEXT;
ALTER TABLE admin_audit ADD COLUMN account_id INTEGER;
"""

SCHEMA_V17_SQL = """
CREATE TABLE IF NOT EXISTS coach_turns (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id   TEXT NOT NULL REFERENCES patients(id) ON DELETE CASCADE ON UPDATE CASCADE,
    plan_id      INTEGER,
    asked_at     TEXT NOT NULL,
    question     TEXT NOT NULL,
    kind         TEXT NOT NULL CHECK (kind IN ('answer', 'referral', 'refusal', 'emergency', 'off', 'limit',
                                               'no_program', 'unavailable')),
    answer       TEXT,
    exercise     TEXT,
    called       INTEGER NOT NULL DEFAULT 0 CHECK (called IN (0, 1))
);
CREATE INDEX IF NOT EXISTS idx_coach_turns_patient ON coach_turns(patient_id, asked_at);
"""

# v20 (spec 024): one upgrade for the whole feature, so the hosted demo is reset once.
# - Staff sign-ins gain the time of last activity (the idle limit) and a `second_step` kind (two-step sign-in). The
#   table holds only sign-ins, so it is dropped and made again: everyone signs in once more after the upgrade.
# - `record_views`: who opened which patient's record. No foreign keys on purpose: a row outlives the account and
#   the patient.
# - Patients can be archived and erased; accounts can hold an encrypted two-step key; recovery codes are hashes.
# - The two history tables lose their fixed list of event names (SQLite cannot add to a CHECK): the list now lives
#   in ACCOUNT_EVENTS and SIGNIN_EVENTS below. Nothing refers to either table, so each is copied and renamed.
SCHEMA_V20_SQL = """
DROP TABLE admin_signins;
CREATE TABLE admin_signins (
    token_hash    TEXT PRIMARY KEY,
    kind          TEXT NOT NULL CHECK (kind IN ('pass', 'signin', 'second_step')),
    account_id    INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    created_at    TEXT NOT NULL,
    expires_at    TEXT NOT NULL,
    last_seen_at  TEXT
);
CREATE TABLE IF NOT EXISTS record_views (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    at          TEXT NOT NULL,
    account_id  INTEGER NOT NULL,
    patient_id  TEXT,
    area        TEXT NOT NULL,
    how         TEXT NOT NULL CHECK (how IN ('view', 'change', 'export', 'live'))
);
CREATE INDEX IF NOT EXISTS idx_record_views_patient ON record_views(patient_id, id);
CREATE INDEX IF NOT EXISTS idx_record_views_account ON record_views(account_id, id);
ALTER TABLE patients ADD COLUMN archived_at TEXT;
ALTER TABLE patients ADD COLUMN archived_by INTEGER;
ALTER TABLE patients ADD COLUMN erased_at TEXT;
ALTER TABLE patients ADD COLUMN erased_by INTEGER;
ALTER TABLE accounts ADD COLUMN totp_secret TEXT;
ALTER TABLE accounts ADD COLUMN totp_confirmed_at TEXT;
ALTER TABLE accounts ADD COLUMN totp_last_step INTEGER;
CREATE TABLE IF NOT EXISTS recovery_codes (
    account_id  INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    code_hash   TEXT NOT NULL,
    used_at     TEXT,
    PRIMARY KEY (account_id, code_hash)
);
CREATE TABLE account_audit_v20 (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    at       TEXT NOT NULL,
    event    TEXT NOT NULL,
    actor    INTEGER,
    subject  TEXT
);
INSERT INTO account_audit_v20 (id, at, event, actor, subject) SELECT id, at, event, actor, subject FROM account_audit;
DROP TABLE account_audit;
ALTER TABLE account_audit_v20 RENAME TO account_audit;
CREATE TABLE admin_audit_v20 (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    at          TEXT NOT NULL,
    event       TEXT NOT NULL,
    client      TEXT,
    account_id  INTEGER
);
INSERT INTO admin_audit_v20 (id, at, event, client, account_id) SELECT id, at, event, client, account_id FROM admin_audit;
DROP TABLE admin_audit;
ALTER TABLE admin_audit_v20 RENAME TO admin_audit;
"""

# The events each history table takes (spec 024, FR-020). An unknown name is a mistake in the code, so it raises.
ACCOUNT_EVENTS = ("account_created", "invite_created", "invite_used", "invite_revoked", "account_disabled",
                  "account_enabled", "patient_reassigned", "prefs_changed",
                  "patient_archived", "patient_restored", "patient_erased",
                  "two_step_on", "two_step_off", "two_step_reset", "two_step_required", "two_step_optional",
                  "two_step_codes")
SIGNIN_EVENTS = ("password_set", "password_cleared", "login_ok", "login_failed", "locked_out", "logout",
                 "idle_signout", "second_step_ok", "second_step_failed", "second_step_closed")

# What an erase keeps (spec 024, FR-012): the trail of who did what, never clinical content.
AUDIT_TABLES = ("portal_audit", "record_views", "assist_calls", "account_audit", "admin_audit")

MIGRATIONS: List[tuple] = [
    (1, SCHEMA_V1_SQL),
    (2, SCHEMA_V2_SQL),
    (3, SCHEMA_V3_SQL),
    (4, SCHEMA_V4_SQL),
    (5, SCHEMA_V5_SQL),
    (6, SCHEMA_V6_SQL),
    (7, SCHEMA_V7_SQL),
    (8, SCHEMA_V8_SQL),
    (9, SCHEMA_V9_SQL),
    (10, SCHEMA_V10_SQL),
    (11, SCHEMA_V11_SQL),
    (12, SCHEMA_V12_SQL),
    (13, SCHEMA_V13_SQL),
    (14, SCHEMA_V14_SQL),
    (15, SCHEMA_V15_SQL),
    (16, SCHEMA_V16_SQL),
    (17, SCHEMA_V17_SQL),
    (18, SCHEMA_V18_SQL),
    (19, SCHEMA_V19_SQL),
    (20, SCHEMA_V20_SQL),
]


def default_db_path() -> Path:
    """Database location: $PTASSIST_DB if set, else <repo>/data/ptassist.db."""
    env = os.environ.get("PTASSIST_DB")
    if env:
        return Path(env)
    return REPO_ROOT / "data" / "ptassist.db"


class SessionStore:
    """The single writer and reader of the canonical record."""

    def __init__(self, db_path: Path | str, clock: Callable[[], datetime] = datetime.now,
                 check_same_thread: bool = True, media_dir: Optional[Path] = None):
        self.db_path = Path(db_path)
        self.media_dir = Path(media_dir) if media_dir else self.db_path.parent / "media"     # uploaded clips (feature 011)
        self.clock = clock
        # False only for the live web session, whose callbacks run on worker threads (the caller locks).
        self.check_same_thread = check_same_thread
        self.conn: Optional[sqlite3.Connection] = None
        # Feature 016: when set, the patients this store may show. Reads of anyone else behave as if the patient
        # did not exist, so a therapist cannot reach another therapist's patient by any path through the record.
        self.visible: Optional[set] = None
        # Spec 024: archived and erased patients, hidden from every read whoever asks. Read once per store, and
        # again after an archive, a restore or an erase.
        self._gone: Optional[set] = None

    # ---------------------------------------------------------------- lifecycle

    def open(self) -> "SessionStore":
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        # Feature 020: a local SQLite file, or the hosted demo's libSQL copy (src/ptlog/backend.py)
        self.conn = backend.connect(self.db_path, timeout=5.0, check_same_thread=self.check_same_thread)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=FULL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self._migrate()
        if backend.hosted():
            backend.check_hosted_record(self)       # simulated data only (constitution 1.5.0, Principle III)
        self._ensure_builtin_patient()
        self._recover_running_sessions()
        return self

    def close(self) -> None:
        if self.conn is not None:
            self.conn.close()
            self.conn = None

    def __enter__(self) -> "SessionStore":
        if self.conn is None:
            self.open()
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    def _now(self) -> str:
        return self.clock().isoformat()

    def restrict(self, patient_ids) -> "SessionStore":
        """Limit every read to these patients (and the built-in one); None lifts the limit."""
        self.visible = None if patient_ids is None else set(patient_ids) | {UNASSIGNED_ID}
        return self

    def _vis(self, patient_id: Optional[str]) -> bool:
        if self._gone is None:
            self._gone = {r[0] for r in self.conn.execute(
                "SELECT id FROM patients WHERE archived_at IS NOT NULL OR erased_at IS NOT NULL")}
        if patient_id in self._gone:
            return False
        return self.visible is None or patient_id in self.visible

    # ---------------------------------------------------------------- schema

    def _migrate(self) -> None:
        if backend.hosted():
            # The hosted demo is never migrated in place: its schema comes only from `deploy demo-reset`. A live
            # instance that met a half-reset record once migrated it mid-reset (feature 020).
            has_table = self.conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_version'").fetchone()
            current = self.conn.execute("SELECT MAX(version) FROM schema_version").fetchone()[0] if has_table else 0
            if (current or 0) != MIGRATIONS[-1][0]:
                raise backend.HostedRecordRefused("The demo is being reset, or needs a reset (deploy demo-reset). "
                                                  "Please try again in a few minutes.")
            return
        # Checked with a read first: on the hosted demo even a no-op CREATE is a round trip to Turso (feature 020).
        if self.conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_version'").fetchone() is None:
            self.conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_version (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
            )
        row = self.conn.execute("SELECT MAX(version) FROM schema_version").fetchone()
        current = row[0] or 0
        for version, sql in MIGRATIONS:
            if version <= current:
                continue
            self.conn.executescript(sql)
            self.conn.execute(
                "INSERT INTO schema_version (version, applied_at) VALUES (?, ?)",
                (version, self._now()),
            )
            self.conn.commit()

    def _ensure_builtin_patient(self) -> None:
        exists = self.conn.execute(
            "SELECT 1 FROM patients WHERE id = ?", (UNASSIGNED_ID,)
        ).fetchone()
        if not exists:
            self.conn.execute(
                "INSERT INTO patients (id, label, notes, created_at, is_builtin) VALUES (?, ?, ?, ?, 1)",
                (UNASSIGNED_ID, UNASSIGNED_LABEL, "Sessions recorded without a chosen patient.", self._now()),
            )
            self.plan_add(UNASSIGNED_ID, commit=False)
            self.conn.commit()

    def _recover_running_sessions(self) -> None:
        """Mark sessions left 'running' by an interruption (FR-011)."""
        self._interrupt_running("recovered_on_open", skip_living_owner=True)

    def _interrupt_running(self, reason: str, skip_living_owner: bool = False,
                           patient_id: Optional[str] = None) -> None:
        """Mark running sessions interrupted: all of them (recovery on open), or one patient's."""
        sql, args = "SELECT id, start_time, source_extras FROM sessions WHERE status = 'running'", ()
        if patient_id is not None:
            sql, args = sql + " AND patient_id = ?", (patient_id,)
        rows = self.conn.execute(sql, args).fetchall()
        now = self._now()
        for row in rows:
            if skip_living_owner and _owner_alive(row["source_extras"], now):
                continue   # still being recorded: by a living process here, or under a lease held elsewhere
            end_time = self._last_activity_time(row["id"]) or row["start_time"]
            self._finish_session(row["id"], status="interrupted", end_time=end_time, reason=reason)

    # ---------------------------------------------------------------- patients (reads)

    @staticmethod
    def _row_to_patient(row: sqlite3.Row) -> Patient:
        keys = row.keys()
        return Patient(
            id=row["id"],
            label=row["label"],
            notes=row["notes"],
            created_at=row["created_at"],
            is_builtin=bool(row["is_builtin"]),
            session_count=row["session_count"] if "session_count" in keys else 0,
            last_session_at=row["last_session_at"] if "last_session_at" in keys else None,
        )

    def get_patient(self, patient_id: str) -> Optional[Patient]:
        row = self.conn.execute(
            """
            SELECT p.*, COUNT(s.id) AS session_count, MAX(s.start_time) AS last_session_at
            FROM patients p LEFT JOIN sessions s ON s.patient_id = p.id
            WHERE p.id = ? GROUP BY p.id
            """,
            (patient_id,),
        ).fetchone()
        return self._row_to_patient(row) if row and self._vis(row["id"]) else None

    def list_patients(self) -> List[Patient]:
        rows = self.conn.execute(
            """
            SELECT p.*, COUNT(s.id) AS session_count, MAX(s.start_time) AS last_session_at
            FROM patients p LEFT JOIN sessions s ON s.patient_id = p.id
            GROUP BY p.id
            ORDER BY p.is_builtin DESC, p.id COLLATE NOCASE ASC
            """
        ).fetchall()
        return [self._row_to_patient(r) for r in rows if self._vis(r["id"])]

    # ---------------------------------------------------------------- sessions (write)

    def start_session(self, patient_id: str, source: str, source_ref: str,
                      extras: Optional[dict] = None) -> int:
        """Open a new running session. The same patient's running sessions are marked interrupted
        first; other patients' sessions are left alone, so two people can exercise at once
        (feature 007 changed feature 004's one-per-installation rule to one per patient)."""
        if self.get_patient(patient_id) is None:
            raise PatientNotFoundError(f"Patient '{patient_id}' not found")
        plan = self._plan_for_write(patient_id)
        self._interrupt_running("superseded_by_new_session", patient_id=patient_id)
        cur = self.conn.execute(
            """
            INSERT INTO sessions (patient_id, schema_version, source, source_ref, source_extras, status, start_time, plan_id)
            VALUES (?, ?, ?, ?, ?, 'running', ?, ?)
            """,
            (patient_id, SCHEMA_VERSION, source, str(source_ref),
             json.dumps(extras) if extras else None, self._now(), plan),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def open_set(self, session_id: int, info: ExerciseSetInfo) -> int:
        ordinal = self.conn.execute(
            "SELECT COALESCE(MAX(ordinal), 0) + 1 FROM exercise_sets WHERE session_id = ?", (session_id,)
        ).fetchone()[0]
        cur = self.conn.execute(
            """
            INSERT INTO exercise_sets (session_id, ordinal, exercise_key, exercise_name, side, target_reps,
                                       up_angle, down_angle, start_time)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (session_id, ordinal, info.exercise_key, info.exercise_name, info.side, int(info.target_reps),
             float(info.up_angle), float(info.down_angle), self._now()),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def close_set(self, set_id: int, end_time: Optional[str] = None) -> None:
        self.conn.execute(
            "UPDATE exercise_sets SET end_time = ? WHERE id = ? AND end_time IS NULL",
            (end_time or self._now(), set_id),
        )
        self.conn.commit()

    def add_rep(self, set_id: int, rep: RepEvent) -> int:
        cur = self.conn.execute(
            """
            INSERT INTO reps (set_id, rep_number, min_angle, max_angle, rom, duration_seconds, form_score,
                              timestamp, frame_num, out_of_range)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (set_id, int(rep.rep_number), float(rep.min_angle), float(rep.max_angle), float(rep.rom),
             float(rep.duration_seconds), float(rep.form_score), rep.timestamp, int(rep.frame_num),
             int(rep.out_of_range)),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def add_partial_rep(self, set_id: int, partial: PartialRepEvent) -> int:
        cur = self.conn.execute(
            """
            INSERT INTO partial_reps (set_id, reason, min_angle, max_angle, rom, duration_seconds, timestamp, frame_num)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (set_id, partial.reason, float(partial.min_angle), float(partial.max_angle), float(partial.rom),
             float(partial.duration_seconds), partial.timestamp, int(partial.frame_num)),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def add_form_event(self, set_id: int, event: FormEvent) -> int:
        cur = self.conn.execute(
            """
            INSERT INTO form_events (set_id, severity, status, message, body_part, timestamp, frame_num)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (set_id, event.severity, event.status, event.message, event.body_part, event.timestamp,
             int(event.frame_num)),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def add_control_event(self, session_id: int, event: ControlEvent) -> int:
        cur = self.conn.execute(
            """
            INSERT INTO control_events (session_id, kind, from_exercise, to_exercise, rep_count_at_reset, timestamp, frame_num)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (session_id, event.kind, event.from_exercise, event.to_exercise, event.rep_count_at_reset,
             event.timestamp, int(event.frame_num)),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def add_frame_samples(self, set_id: int, samples: List[FrameSample]) -> None:
        """Write a batch of downsampled angle observations in one transaction."""
        if not samples:
            return
        self.conn.executemany(
            "INSERT INTO frame_samples (set_id, frame_num, timestamp, angle, state, rep_count) VALUES (?, ?, ?, ?, ?, ?)",
            [(set_id, int(x.frame_num), x.timestamp, float(x.angle), x.state, int(x.rep_count)) for x in samples],
        )
        self.conn.commit()

    def end_session(self, session_id: int) -> Session:
        """Close a running session normally, computing its summary from stored events (FR-009)."""
        row = self.conn.execute("SELECT status FROM sessions WHERE id = ?", (session_id,)).fetchone()
        if row is None:
            raise SessionNotFoundError(f"Session {session_id} not found")
        if row["status"] == "running":
            now = self._now()
            last = self._last_activity_time(session_id)
            end_time = last if (last and _ts_key(last) > _ts_key(now)) else now   # never before the last event
            self._finish_session(session_id, status="completed", end_time=end_time)
        return self.load_session(session_id)

    def last_activity_time(self, session_id: int) -> Optional[str]:
        """Timestamp of the latest stored event or sample of a session (None when it has none)."""
        return self._last_activity_time(session_id)

    def interrupt_session(self, session_id: int, reason: str) -> None:
        """Mark one running session interrupted; a no-op for a session already finished."""
        row = self.conn.execute("SELECT status, start_time FROM sessions WHERE id = ?", (session_id,)).fetchone()
        if row is None:
            raise SessionNotFoundError(f"Session {session_id} not found")
        if row["status"] == "running":
            end_time = self._last_activity_time(session_id) or row["start_time"]
            self._finish_session(session_id, status="interrupted", end_time=end_time, reason=reason)

    def record_export(self, session_id: int, fmt: str, path: Path | str) -> int:
        cur = self.conn.execute(
            "INSERT INTO exports (session_id, format, path, created_at) VALUES (?, ?, ?, ?)",
            (session_id, fmt, str(path), self._now()),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    # ---------------------------------------------------------------- summary helpers

    def _compute_summary(self, session_id: int) -> tuple:
        """(total_reps, avg_form_score, avg_rom) over reps not flagged out of range."""
        row = self.conn.execute(
            """
            SELECT COUNT(*), AVG(r.form_score), AVG(r.rom)
            FROM reps r JOIN exercise_sets s ON s.id = r.set_id
            WHERE s.session_id = ? AND r.out_of_range = 0
            """,
            (session_id,),
        ).fetchone()
        total = int(row[0] or 0)
        # Exercise the patient logged without the camera (feature 012): counted, but never measured.
        reported = self.conn.execute(
            "SELECT COALESCE(SUM(reported_reps * COALESCE(reported_sets, 1)), 0) FROM exercise_sets WHERE session_id = ?",
            (session_id,)).fetchone()[0]
        total += int(reported or 0)
        if int(row[0] or 0) == 0:
            return total, None, None
        return total, round(float(row[1]), 1), round(float(row[2]), 1)

    def _last_activity_time(self, session_id: int) -> Optional[str]:
        row = self.conn.execute(
            """
            SELECT MAX(ts) FROM (
                SELECT MAX(r.timestamp) AS ts FROM reps r JOIN exercise_sets s ON s.id = r.set_id WHERE s.session_id = ?
                UNION ALL SELECT MAX(p.timestamp) FROM partial_reps p JOIN exercise_sets s ON s.id = p.set_id WHERE s.session_id = ?
                UNION ALL SELECT MAX(f.timestamp) FROM form_events f JOIN exercise_sets s ON s.id = f.set_id WHERE s.session_id = ?
                UNION ALL SELECT MAX(c.timestamp) FROM control_events c WHERE c.session_id = ?
                UNION ALL SELECT MAX(x.timestamp) FROM frame_samples x JOIN exercise_sets s ON s.id = x.set_id WHERE s.session_id = ?
            )
            """,
            (session_id,) * 5,
        ).fetchone()
        return row[0]

    def _finish_session(self, session_id: int, status: str, end_time: str, reason: Optional[str] = None) -> None:
        start_time = self.conn.execute("SELECT start_time FROM sessions WHERE id = ?", (session_id,)).fetchone()[0]
        total, avg_form, avg_rom = self._compute_summary(session_id)
        duration = (datetime.fromisoformat(end_time) - datetime.fromisoformat(start_time)).total_seconds()
        self.conn.execute(
            """
            UPDATE sessions SET status = ?, end_time = ?, total_reps = ?, avg_form_score = ?, avg_rom = ?,
                                duration_seconds = ?, interrupted_reason = ?
            WHERE id = ?
            """,
            (status, end_time, total, avg_form, avg_rom, round(max(duration, 0.0), 3), reason, session_id),
        )
        self.conn.execute(
            "UPDATE exercise_sets SET end_time = ? WHERE session_id = ? AND end_time IS NULL",
            (end_time, session_id),
        )
        self.conn.commit()

    # ---------------------------------------------------------------- sessions (read)

    def session_measures(self, since: str) -> List[dict]:
        """Finished sessions started at or after `since`, with their stored measures, for the clinic dashboard
        (feature 019). Limited to the visible patients like every other read."""
        rows = self.conn.execute(
            "SELECT id, patient_id, start_time, status, total_reps, avg_form_score, avg_rom FROM sessions "
            "WHERE start_time >= ? AND status != 'running' ORDER BY start_time", (since,)).fetchall()
        return [{"id": r["id"], "patient_id": r["patient_id"], "start_time": r["start_time"], "status": r["status"],
                 "total_reps": r["total_reps"], "avg_form_score": r["avg_form_score"], "avg_rom": r["avg_rom"]}
                for r in rows if self._vis(r["patient_id"])]

    def load_session(self, session_id: int) -> Session:
        """Load the full object graph for one session."""
        row = self.conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
        if row is None or not self._vis(row["patient_id"]):
            raise SessionNotFoundError(f"Session {session_id} not found")
        session = Session(
            id=row["id"], patient_id=row["patient_id"], schema_version=row["schema_version"],
            source=row["source"], source_ref=row["source_ref"], status=row["status"],
            start_time=row["start_time"], end_time=row["end_time"],
            source_extras=json.loads(row["source_extras"]) if row["source_extras"] else None,
            total_reps=row["total_reps"], avg_form_score=row["avg_form_score"], avg_rom=row["avg_rom"],
            duration_seconds=row["duration_seconds"], interrupted_reason=row["interrupted_reason"],
        )
        for s in self.conn.execute("SELECT * FROM exercise_sets WHERE session_id = ? ORDER BY ordinal", (session_id,)):
            es = ExerciseSet(
                id=s["id"], session_id=s["session_id"], ordinal=s["ordinal"], exercise_key=s["exercise_key"],
                exercise_name=s["exercise_name"], side=s["side"], target_reps=s["target_reps"],
                up_angle=s["up_angle"], down_angle=s["down_angle"], start_time=s["start_time"], end_time=s["end_time"],
                reported_reps=s["reported_reps"], reported_sets=s["reported_sets"], effort=s["effort"],
            )
            es.reps = [
                RepEvent(rep_number=r["rep_number"], min_angle=r["min_angle"], max_angle=r["max_angle"], rom=r["rom"],
                         duration_seconds=r["duration_seconds"], form_score=r["form_score"], timestamp=r["timestamp"],
                         frame_num=r["frame_num"], id=r["id"], set_id=r["set_id"])
                for r in self.conn.execute("SELECT * FROM reps WHERE set_id = ? ORDER BY timestamp, frame_num, id", (es.id,))
            ]
            es.partial_reps = [
                PartialRepEvent(reason=p["reason"], min_angle=p["min_angle"], max_angle=p["max_angle"], rom=p["rom"],
                                duration_seconds=p["duration_seconds"], timestamp=p["timestamp"], frame_num=p["frame_num"],
                                id=p["id"], set_id=p["set_id"])
                for p in self.conn.execute("SELECT * FROM partial_reps WHERE set_id = ? ORDER BY timestamp, frame_num, id", (es.id,))
            ]
            es.form_events = [
                FormEvent(severity=f["severity"], status=f["status"], message=f["message"], timestamp=f["timestamp"],
                          frame_num=f["frame_num"], body_part=f["body_part"], id=f["id"], set_id=f["set_id"])
                for f in self.conn.execute("SELECT * FROM form_events WHERE set_id = ? ORDER BY timestamp, frame_num, id", (es.id,))
            ]
            es.samples = [
                FrameSample(frame_num=x["frame_num"], timestamp=x["timestamp"], angle=x["angle"], state=x["state"],
                            rep_count=x["rep_count"], set_id=x["set_id"])
                for x in self.conn.execute("SELECT * FROM frame_samples WHERE set_id = ? ORDER BY frame_num", (es.id,))
            ]
            session.sets.append(es)
        session.control_events = [
            ControlEvent(kind=c["kind"], timestamp=c["timestamp"], frame_num=c["frame_num"],
                         from_exercise=c["from_exercise"], to_exercise=c["to_exercise"],
                         rep_count_at_reset=c["rep_count_at_reset"], id=c["id"], session_id=c["session_id"])
            for c in self.conn.execute(
                "SELECT * FROM control_events WHERE session_id = ? ORDER BY timestamp, frame_num, id", (session_id,))
        ]
        return session

    # ---------------------------------------------------------------- patients (write)

    def add_patient(self, patient_id: str, label: Optional[str] = None,
                    notes: Optional[str] = None) -> Patient:
        """Register a pseudonymous patient. Raises PatientValidationError / DuplicatePatientError."""
        pid = validate_patient_id(patient_id)
        label = validate_label(label)
        if self.conn.execute("SELECT 1 FROM patients WHERE id = ?", (pid,)).fetchone():
            raise DuplicatePatientError(f"Patient ID '{pid}' is already in use (IDs are case-insensitive)")
        self.conn.execute(
            "INSERT INTO patients (id, label, notes, created_at, is_builtin) VALUES (?, ?, ?, ?, 0)",
            (pid, label, (notes or None), self._now()),
        )
        self.plan_add(pid, commit=False)                  # every patient starts with one plan (feature 017)
        self.conn.commit()
        return self.get_patient(pid)

    def update_patient(self, patient_id: str, label: Optional[str] = None,
                       notes: Optional[str] = None) -> Patient:
        """Change label and/or notes; a None argument leaves that field unchanged."""
        current = self.get_patient(patient_id)
        if current is None:
            raise PatientNotFoundError(f"Patient '{patient_id}' not found")
        new_label = current.label if label is None else validate_label(label)
        new_notes = current.notes if notes is None else (notes or None)
        self.conn.execute("UPDATE patients SET label = ?, notes = ? WHERE id = ?",
                          (new_label, new_notes, current.id))
        self.conn.commit()
        return self.get_patient(current.id)

    # ---- archive, restore, erase (spec 024, Story 4) -----------------------------------------------------------

    def archive_patient(self, patient_id: str, by: Optional[int] = None) -> None:
        """Hide the patient from every read and end their own access. Nothing is removed: a restore brings it
        all back. The caller's view applies, so a therapist can archive only a patient they can see."""
        current = self.get_patient(patient_id)
        if current is None:
            raise PatientNotFoundError(f"Patient '{patient_id}' not found")
        if current.is_builtin:
            raise BuiltinPatientError("The built-in 'unassigned' patient cannot be archived")
        if self.portal_revoke(current.id):                           # the code stops and their sign-ins end
            self.portal_audit_add("code_revoked", current.id, None, "archived")
        self.conn.execute("DELETE FROM portal_sessions WHERE patient_id = ?", (current.id,))
        self.conn.execute("UPDATE patients SET archived_at = ?, archived_by = ? WHERE id = ?",
                          (self._now(), by, current.id))
        self.conn.commit()
        self._gone = None
        self.account_audit_add("patient_archived", by, current.id)

    def archived_patients(self) -> List[dict]:
        """Archived and not erased, newest first, for an admin: the code, when, by whom, and whose caseload."""
        rows = self.conn.execute(
            "SELECT p.id, p.archived_at, p.archived_by, c.therapist_id FROM patients p "
            "LEFT JOIN caseloads c ON c.patient_id = p.id "
            "WHERE p.archived_at IS NOT NULL AND p.erased_at IS NULL ORDER BY p.archived_at DESC, p.id").fetchall()
        return [dict(r) for r in rows]

    def _archived(self, patient_id: str) -> str:
        row = self.conn.execute("SELECT id FROM patients WHERE id = ? AND archived_at IS NOT NULL "
                                "AND erased_at IS NULL", (patient_id,)).fetchone()
        if row is None:
            raise PatientNotFoundError(f"No archived patient '{patient_id}'")
        return row[0]

    def restore_patient(self, patient_id: str, by: Optional[int] = None) -> None:
        """Put an archived patient back as they were. Their access code stays revoked: issue a new one."""
        pid = self._archived(patient_id)
        self.conn.execute("UPDATE patients SET archived_at = NULL, archived_by = NULL WHERE id = ?", (pid,))
        self.conn.commit()
        self._gone = None
        self.account_audit_add("patient_restored", by, pid)

    def erase_patient(self, patient_id: str, by: Optional[int] = None) -> DeleteReport:
        """Remove an archived patient's clinical data for good and keep the trail (FR-012).

        Every row that names the patient goes, in every table except AUDIT_TABLES. The tables are found from the
        schema (a foreign key to patients, or a column called patient_id), not from a list, so a table added
        later is emptied too. Their files and export files go. The patient row stays as a marker with no label
        or notes, so the code is never given to someone else and the audit rows keep what they point to."""
        if self.conn.execute("SELECT 1 FROM patients WHERE id = ? AND archived_at IS NULL AND erased_at IS NULL",
                             (patient_id,)).fetchone():
            raise PTLogError(f"Archive {patient_id} first. Only an archived patient can be erased.")
        pid = self._archived(patient_id)
        sessions = [r[0] for r in self.conn.execute("SELECT id FROM sessions WHERE patient_id = ?", (pid,))]
        events = 0
        export_paths: List[str] = []
        if sessions:
            marks = ",".join("?" * len(sessions))
            for sql in (
                f"SELECT COUNT(*) FROM reps r JOIN exercise_sets s ON s.id = r.set_id WHERE s.session_id IN ({marks})",
                f"SELECT COUNT(*) FROM partial_reps p JOIN exercise_sets s ON s.id = p.set_id WHERE s.session_id IN ({marks})",
                f"SELECT COUNT(*) FROM form_events f JOIN exercise_sets s ON s.id = f.set_id WHERE s.session_id IN ({marks})",
                f"SELECT COUNT(*) FROM control_events WHERE session_id IN ({marks})",
            ):
                events += self.conn.execute(sql, sessions).fetchone()[0]
            export_paths = [r[0] for r in self.conn.execute(
                f"SELECT path FROM exports WHERE session_id IN ({marks})", sessions)]
        export_paths += [r[0] for r in self.conn.execute(
            "SELECT path FROM review_exports WHERE patient_id = ?", (pid,))]
        for table, columns in self._tables_naming_patients():
            for column in columns:
                self.conn.execute(f'DELETE FROM "{table}" WHERE "{column}" = ?', (pid,))
        self.conn.execute("UPDATE patients SET label = NULL, notes = NULL, erased_at = ?, erased_by = ? WHERE id = ?",
                          (self._now(), by, pid))
        self.conn.commit()
        self._gone = None
        from src.media import files
        files.at(self.media_dir).delete_prefix(f"{pid}/")
        removed = 0
        for path in export_paths:
            try:
                Path(path).unlink()
                removed += 1
            except FileNotFoundError:
                continue
        self.account_audit_add("patient_erased", by, pid)
        return DeleteReport(patient_id=pid, sessions=len(sessions), events=events, export_files=removed)

    def _tables_naming_patients(self) -> List[tuple]:
        """[(table, columns that hold a patient code)] for every table but the audit ones, children before their
        parents, so each delete leaves every foreign key satisfied."""
        names = [r[0] for r in self.conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")]
        refers: Dict[str, set] = {}
        columns: Dict[str, set] = {}
        for table in names:
            keys = list(self.conn.execute(f'PRAGMA foreign_key_list("{table}")'))
            refers[table] = {k[2] for k in keys if k[2] != table}
            found = {k[3] for k in keys if k[2] == "patients"}
            if any(c[1] == "patient_id" for c in self.conn.execute(f'PRAGMA table_info("{table}")')):
                found.add("patient_id")
            if found and table != "patients" and table not in AUDIT_TABLES:
                columns[table] = found
        order: List[str] = []

        def visit(table: str, path: tuple = ()) -> None:          # parents first
            if table in order or table in path:
                return
            for parent in sorted(refers.get(table, ())):
                if parent in refers:
                    visit(parent, path + (table,))
            order.append(table)

        for table in sorted(names):
            visit(table)
        return [(t, sorted(columns[t])) for t in reversed(order) if t in columns]

    def delete_patient(self, patient_id: str) -> DeleteReport:
        """Remove the patient and every row tied to them at once, the audit trail included (feature 001, FR-017).

        Since spec 024 nothing in the app or the command line calls this: a patient is archived, and an admin may
        then erase, which keeps the trail. It remains the plain cascade the schema promises, and the tests of
        each feature's tables use it to prove their rows go with the patient."""
        current = self.get_patient(patient_id)
        if current is None:
            raise PatientNotFoundError(f"Patient '{patient_id}' not found")
        if current.is_builtin:
            raise BuiltinPatientError("The built-in 'unassigned' patient cannot be deleted")
        pid = current.id
        sessions = [r[0] for r in self.conn.execute("SELECT id FROM sessions WHERE patient_id = ?", (pid,))]
        events = 0
        export_paths: List[str] = []
        if sessions:
            marks = ",".join("?" * len(sessions))
            for sql in (
                f"SELECT COUNT(*) FROM reps r JOIN exercise_sets s ON s.id = r.set_id WHERE s.session_id IN ({marks})",
                f"SELECT COUNT(*) FROM partial_reps p JOIN exercise_sets s ON s.id = p.set_id WHERE s.session_id IN ({marks})",
                f"SELECT COUNT(*) FROM form_events f JOIN exercise_sets s ON s.id = f.set_id WHERE s.session_id IN ({marks})",
                f"SELECT COUNT(*) FROM control_events WHERE session_id IN ({marks})",
            ):
                events += self.conn.execute(sql, sessions).fetchone()[0]
            export_paths = [r[0] for r in self.conn.execute(
                f"SELECT path FROM exports WHERE session_id IN ({marks})", sessions)]
        export_paths += [r[0] for r in self.conn.execute(
            "SELECT path FROM review_exports WHERE patient_id = ?", (pid,))]
        media_files = self.conn.execute("SELECT COUNT(*) FROM media WHERE patient_id = ? AND deleted_at IS NULL", (pid,)).fetchone()[0]
        self.conn.execute("DELETE FROM assist_calls WHERE patient_id = ?", (pid,))   # a log, so no foreign key
        self.conn.execute("DELETE FROM patients WHERE id = ?", (pid,))   # cascades through every child table
        self.conn.commit()
        import shutil
        from src.media import files
        files.at(self.media_dir).delete_prefix(f"{pid}/")              # the patient's uploaded files (011, 020)
        removed_files = 0
        for path in export_paths:
            try:
                Path(path).unlink()
                removed_files += 1
            except FileNotFoundError:
                continue
        return DeleteReport(patient_id=pid, sessions=len(sessions), events=events, export_files=removed_files)

    def reassign_session(self, session_id: int, patient_id: str) -> None:
        target = self.get_patient(patient_id)
        if target is None:
            raise PatientNotFoundError(f"Patient '{patient_id}' not found")
        if self.conn.execute("SELECT 1 FROM sessions WHERE id = ?", (session_id,)).fetchone() is None:
            raise SessionNotFoundError(f"Session {session_id} not found")
        self.conn.execute("UPDATE sessions SET patient_id = ? WHERE id = ?", (target.id, session_id))
        self.conn.commit()

    # ---------------------------------------------------------------- history and event log

    def list_sessions(self, patient_id: Optional[str] = None) -> List[SessionSummaryRow]:
        """Sessions newest first, with the exercises performed and summary numbers."""
        if patient_id is None:
            rows = self.conn.execute("SELECT * FROM sessions ORDER BY start_time DESC, id DESC").fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM sessions WHERE patient_id = ? ORDER BY start_time DESC, id DESC", (patient_id,)
            ).fetchall()
        rows = [r for r in rows if self._vis(r["patient_id"])]
        if not rows:
            return []
        ids = [r["id"] for r in rows]
        marks = ",".join("?" * len(ids))
        names: dict = {}
        for s in self.conn.execute(
            f"SELECT session_id, exercise_name FROM exercise_sets WHERE session_id IN ({marks}) ORDER BY session_id, ordinal",
            ids,
        ):
            names.setdefault(s["session_id"], []).append(s["exercise_name"])
        return [
            SessionSummaryRow(
                id=r["id"], patient_id=r["patient_id"], start_time=r["start_time"], end_time=r["end_time"],
                source=r["source"], status=r["status"], exercises=names.get(r["id"], []),
                total_reps=r["total_reps"], avg_form_score=r["avg_form_score"],
                origin=("self-reported" if r["source"] == "diary"
                        else "home" if '"origin": "portal"' in (r["source_extras"] or "")
                        else "browser" if '"pose_source": "browser"' in (r["source_extras"] or "") else "clinic"),
            )
            for r in rows
        ]

    def session_take_over(self, session_id: int, until: str) -> None:
        """This process now records the running session (it resumed it, maybe on another hosted instance)."""
        self.conn.execute(
            "UPDATE sessions SET source_extras = json_set(COALESCE(source_extras, '{}'), '$.host', ?, '$.pid', ?, "
            "'$.lease_until', ?) WHERE id = ? AND status = 'running'", (this_host(), os.getpid(), until, session_id))
        self.conn.commit()

    def session_note_side(self, session_id: int, side: str) -> None:
        """Record which side a video was measured on (#24), for a session the engine wrote itself."""
        self.conn.execute("UPDATE sessions SET source_extras = json_set(COALESCE(source_extras, '{}'), "
                          "'$.side_measured', ?, '$.side_requested', ?) WHERE id = ?", (side, side, session_id))
        self.conn.commit()

    def session_open_set(self, session_id: int) -> Optional[int]:
        row = self.conn.execute("SELECT id FROM exercise_sets WHERE session_id = ? AND end_time IS NULL "
                                "ORDER BY ordinal DESC LIMIT 1", (session_id,)).fetchone()
        return row[0] if row else None

    def session_renew_lease(self, session_id: int, until: str) -> None:
        """Extend a running session's lease (feature 020): whoever records it is still at work."""
        self.conn.execute("UPDATE sessions SET source_extras = json_set(COALESCE(source_extras, '{}'), "
                          "'$.lease_until', ?) WHERE id = ? AND status = 'running'", (until, session_id))
        self.conn.commit()

    def session_ordinal(self, session_id: int) -> int:
        """1-based position of the session among its patient's sessions (PTA-Log file numbering)."""
        row = self.conn.execute("SELECT patient_id, start_time FROM sessions WHERE id = ?", (session_id,)).fetchone()
        if row is None:
            raise SessionNotFoundError(f"Session {session_id} not found")
        return self.conn.execute(
            "SELECT COUNT(*) FROM sessions WHERE patient_id = ? AND (start_time < ? OR (start_time = ? AND id <= ?))",
            (row["patient_id"], row["start_time"], row["start_time"], session_id),
        ).fetchone()[0]

    # Ordering of rows that share a timestamp and frame (mirrors the legacy loop order).
    _RANK = {"session_start": -1, "sample": 0, "rep": 1, "partial_rep": 2, "form": 3, "switch": 4, "reset": 5, "session_end": 9}

    def event_log(self, session_id: int) -> List[LogRow]:
        """Chronological union of every event plus synthetic session_start / session_end rows."""
        session = self.load_session(session_id)
        rows: List[LogRow] = []
        first = session.sets[0] if session.sets else None
        rows.append(LogRow("session_start", session.start_time, 0, first.ordinal if first else None, {
            "exercise": first.exercise_name if first else None,
            "target_reps": first.target_reps if first else None,
            "side": first.side if first else None,
            "source": session.source, "source_ref": session.source_ref,
        }))
        for es in session.sets:
            for r in es.reps:
                rows.append(LogRow("rep", r.timestamp, r.frame_num, es.ordinal, {
                    "rep_number": r.rep_number, "exercise": es.exercise_name, "min_angle": r.min_angle,
                    "max_angle": r.max_angle, "rom": r.rom, "duration_seconds": r.duration_seconds,
                    "form_score": r.form_score, "out_of_range": r.out_of_range}))
            for pr in es.partial_reps:
                rows.append(LogRow("partial_rep", pr.timestamp, pr.frame_num, es.ordinal, {
                    "reason": pr.reason, "exercise": es.exercise_name, "min_angle": pr.min_angle,
                    "max_angle": pr.max_angle, "rom": pr.rom, "duration_seconds": pr.duration_seconds}))
            for f in es.form_events:
                rows.append(LogRow("form", f.timestamp, f.frame_num, es.ordinal, {
                    "severity": f.severity, "status": f.status, "message": f.message,
                    "body_part": f.body_part, "exercise": es.exercise_name}))
        for c in session.control_events:
            es = self._set_open_at(session, c.timestamp, closing=c.from_exercise if c.kind == "switch" else None)
            data = {"exercise": es.exercise_name if es else None}
            if c.kind == "switch":
                data.update({"from_exercise": c.from_exercise, "to_exercise": c.to_exercise})
            else:
                data.update({"rep_count_at_reset": c.rep_count_at_reset})
            rows.append(LogRow(c.kind, c.timestamp, c.frame_num, es.ordinal if es else None, data))
        if session.status != "running" and session.end_time:
            rows.append(LogRow("session_end", session.end_time, 10 ** 9, None, {
                "total_reps": session.total_reps, "avg_form_score": session.avg_form_score,
                "avg_rom": session.avg_rom, "duration_seconds": session.duration_seconds,
                "status": session.status}))
        rows.sort(key=lambda r: (_ts_key(r.timestamp), r.frame_num, self._RANK.get(r.type, 8)))
        return rows

    @staticmethod
    def _set_open_at(session: Session, timestamp: str, closing: Optional[str] = None):
        """The exercise set open at `timestamp`: the last set started at or before it.

        For a switch, `closing` names the exercise being left, so the event attaches to
        the set it closed rather than the one that opened at the same instant.
        """
        key = _ts_key(timestamp)
        candidates = [es for es in session.sets if _ts_key(es.start_time) <= key]
        if closing is not None:
            named = [es for es in candidates if es.exercise_name == closing]
            if named:
                return named[-1]
        if candidates:
            return candidates[-1]
        return session.sets[0] if session.sets else None

    # ---------------------------------------------------------------- legacy import support

    def import_session(self, patient_id: str, source: str, source_ref: str, start_time: str,
                       end_time: Optional[str], sets: List[dict], control_events: List[ControlEvent],
                       status: str = "completed") -> int:
        """Create a finished session from parsed legacy data (importer only).

        `sets` items: {"info": ExerciseSetInfo, "start_time", "end_time", "reps": [RepEvent],
        "partial_reps": [PartialRepEvent], "form_events": [FormEvent]}.
        """
        if self.get_patient(patient_id) is None:
            raise PatientNotFoundError(f"Patient '{patient_id}' not found")
        plan = self._plan_for_write(patient_id)
        cur = self.conn.execute(
            """
            INSERT INTO sessions (patient_id, schema_version, source, source_ref, status, start_time, plan_id)
            VALUES (?, ?, ?, ?, 'running', ?, ?)
            """,
            (patient_id, SCHEMA_VERSION, source, source_ref, start_time, plan),
        )
        sid = int(cur.lastrowid)
        for ordinal, item in enumerate(sets, 1):
            info: ExerciseSetInfo = item["info"]
            c2 = self.conn.execute(
                """
                INSERT INTO exercise_sets (session_id, ordinal, exercise_key, exercise_name, side, target_reps,
                                           up_angle, down_angle, start_time, end_time)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (sid, ordinal, info.exercise_key, info.exercise_name, info.side, int(info.target_reps),
                 float(info.up_angle), float(info.down_angle), item["start_time"], item.get("end_time")),
            )
            set_id = int(c2.lastrowid)
            for rep in item.get("reps", []):
                self.add_rep(set_id, rep)
            for partial in item.get("partial_reps", []):
                self.add_partial_rep(set_id, partial)
            for fe in item.get("form_events", []):
                self.add_form_event(set_id, fe)
        for c in control_events:
            self.add_control_event(sid, c)
        self.conn.commit()
        self._finish_session(sid, status=status, end_time=end_time or self._last_activity_time(sid) or start_time)
        return sid

    def imported_session_keys(self) -> set:
        """(first exercise name lower, start time to the second, total reps) of every imported session."""
        keys = set()
        rows = self.conn.execute(
            "SELECT id, start_time, total_reps FROM sessions WHERE source_ref = 'legacy-import'").fetchall()
        for r in rows:
            first = self.conn.execute(
                "SELECT exercise_name FROM exercise_sets WHERE session_id = ? ORDER BY ordinal LIMIT 1", (r["id"],)
            ).fetchone()
            keys.add(((first["exercise_name"] if first else "").lower(), (r["start_time"] or "")[:19], int(r["total_reps"] or 0)))
        return keys

    def ledger_lookup(self, sha256: str) -> Optional[LedgerRow]:
        row = self.conn.execute("SELECT * FROM import_ledger WHERE file_sha256 = ?", (sha256,)).fetchone()
        if row is None:
            return None
        return LedgerRow(file_sha256=row["file_sha256"], source_path=row["source_path"], session_id=row["session_id"],
                         outcome=row["outcome"], imported_at=row["imported_at"], reason=row["reason"])

    def ledger_add(self, row: LedgerRow) -> None:
        self.conn.execute(
            """
            INSERT OR REPLACE INTO import_ledger (file_sha256, source_path, session_id, outcome, reason, imported_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (row.file_sha256, row.source_path, row.session_id, row.outcome, row.reason, row.imported_at or self._now()),
        )
        self.conn.commit()

    # ---------------------------------------------------------------- review over time (feature 002)

    def set_goal(self, patient_id: str, exercise_name: str, target_rom: Optional[float] = None,
                 target_reps: Optional[int] = None) -> Goal:
        """Set or update a goal; a None argument keeps the existing value (FR-019)."""
        patient = self.get_patient(patient_id)
        if patient is None:
            raise PatientNotFoundError(f"Patient '{patient_id}' not found")
        current = self.get_goal(patient.id, exercise_name)
        rom = current.target_rom if (target_rom is None and current) else target_rom
        reps = current.target_reps if (target_reps is None and current) else target_reps
        if rom is not None and not (1 <= float(rom) <= 180):
            raise GoalValidationError("target_rom must be 1–180 degrees")
        if reps is not None and int(reps) < 1:
            raise GoalValidationError("target_reps must be at least 1")
        if rom is None and reps is None:
            raise GoalValidationError("a goal needs at least one target (range of motion or reps)")
        self.conn.execute(
            "INSERT OR REPLACE INTO goals (patient_id, exercise_name, target_rom, target_reps, set_at) VALUES (?, ?, ?, ?, ?)",
            (patient.id, exercise_name, float(rom) if rom is not None else None,
             int(reps) if reps is not None else None, self._now()),
        )
        self.conn.commit()
        return self.get_goal(patient.id, exercise_name)

    def get_goal(self, patient_id: str, exercise_name: str) -> Optional[Goal]:
        row = self.conn.execute(
            "SELECT * FROM goals WHERE patient_id = ? AND exercise_name = ?", (patient_id, exercise_name)).fetchone()
        return Goal(row["patient_id"], row["exercise_name"], row["target_rom"], row["target_reps"], row["set_at"]) if row else None

    def list_goals(self, patient_id: str) -> List[Goal]:
        rows = self.conn.execute(
            "SELECT * FROM goals WHERE patient_id = ? ORDER BY exercise_name COLLATE NOCASE", (patient_id,)).fetchall()
        return [Goal(r["patient_id"], r["exercise_name"], r["target_rom"], r["target_reps"], r["set_at"]) for r in rows]

    def clear_goal(self, patient_id: str, exercise_name: str) -> bool:
        cur = self.conn.execute("DELETE FROM goals WHERE patient_id = ? AND exercise_name = ?", (patient_id, exercise_name))
        self.conn.commit()
        return cur.rowcount > 0

    def get_gap_days(self, patient_id: str) -> int:
        """The practice-gap threshold in use for the patient (days)."""
        return self.effective_thresholds(patient_id).practice_gap

    def set_gap_days(self, patient_id: str, days: int) -> int:
        return self.set_patient_threshold(patient_id, "practice_gap", days)

    # ---------------------------------------------------------------- attention thresholds (feature 005)

    def _require_patient(self, patient_id: str) -> None:
        if self.get_patient(patient_id) is None:
            raise PatientNotFoundError(f"Patient '{patient_id}' not found")

    def _log_change(self, scope: str, patient_id: Optional[str], exercise_name: Optional[str],
                    key: str, old: Optional[int], new: Optional[int]) -> None:
        """One history row per effective change; the caller commits it together with the change."""
        if old == new:
            return
        self.conn.execute(
            "INSERT INTO threshold_changes (changed_at, scope, patient_id, exercise_name, key, old_value, new_value) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)", (self._now(), scope, patient_id, exercise_name, key, old, new))

    def _known_key(self, key: str) -> None:
        if key not in thresholds.THRESHOLDS:
            thresholds.validate(key, 0)                       # raises with the list of known keys

    # patient level

    def get_patient_thresholds(self, patient_id: str) -> Dict[str, int]:
        rows = self.conn.execute(
            "SELECT key, value FROM patient_thresholds WHERE patient_id = ? ORDER BY key", (patient_id,)).fetchall()
        return {r["key"]: int(r["value"]) for r in rows}

    def set_patient_thresholds(self, patient_id: str, values: Dict[str, Any]) -> Dict[str, int]:
        """Validate every pair, then write them all (nothing is written when one is invalid)."""
        checked = {key: thresholds.validate(key, value) for key, value in values.items()}
        self._require_patient(patient_id)
        stored = self.get_patient_thresholds(patient_id)
        for key, number in checked.items():
            self.conn.execute("INSERT OR REPLACE INTO patient_thresholds (patient_id, key, value) VALUES (?, ?, ?)",
                              (patient_id, key, number))
            self._log_change("patient", patient_id, None, key, stored.get(key), number)
        self.conn.commit()
        return checked

    def set_patient_threshold(self, patient_id: str, key: str, value) -> int:
        return self.set_patient_thresholds(patient_id, {key: value})[key]

    def reset_patient_threshold(self, patient_id: str, key: str) -> bool:
        self._known_key(key)
        self._require_patient(patient_id)
        old = self.get_patient_thresholds(patient_id).get(key)
        if old is None:
            return False
        self.conn.execute("DELETE FROM patient_thresholds WHERE patient_id = ? AND key = ?", (patient_id, key))
        self._log_change("patient", patient_id, None, key, old, None)
        self.conn.commit()
        return True

    def reset_patient_thresholds(self, patient_id: str) -> int:
        """Remove every override of the patient, exercise overrides included. Returns how many were removed."""
        self._require_patient(patient_id)
        removed = 0
        for key, old in self.get_patient_thresholds(patient_id).items():
            self._log_change("patient", patient_id, None, key, old, None)
            removed += 1
        for exercise_name, values in self.get_exercise_thresholds(patient_id).items():
            for key, old in values.items():
                self._log_change("exercise", patient_id, exercise_name, key, old, None)
                removed += 1
        self.conn.execute("DELETE FROM patient_thresholds WHERE patient_id = ?", (patient_id,))
        self.conn.execute("DELETE FROM exercise_thresholds WHERE patient_id = ?", (patient_id,))
        self.conn.commit()
        return removed

    # exercise level (feature 006)

    @staticmethod
    def _exercise_name(exercise_name: str) -> str:
        name = (exercise_name or "").strip()
        if not name or len(name) > 80:
            raise ThresholdValidationError("Exercise name must be 1-80 characters")
        return name

    def get_exercise_thresholds(self, patient_id: str) -> Dict[str, Dict[str, int]]:
        rows = self.conn.execute(
            "SELECT exercise_name, key, value FROM exercise_thresholds WHERE patient_id = ? ORDER BY exercise_name, key",
            (patient_id,)).fetchall()
        result: Dict[str, Dict[str, int]] = {}
        for r in rows:
            result.setdefault(r["exercise_name"], {})[r["key"]] = int(r["value"])
        return result

    def set_exercise_thresholds(self, patient_id: str, exercise_name: str, values: Dict[str, Any]) -> Dict[str, int]:
        checked = {key: thresholds.validate_exercise_key(key, value) for key, value in values.items()}
        name = self._exercise_name(exercise_name)
        self._require_patient(patient_id)
        stored = self.get_exercise_thresholds(patient_id).get(name, {})
        for key, number in checked.items():
            self.conn.execute(
                "INSERT OR REPLACE INTO exercise_thresholds (patient_id, exercise_name, key, value) VALUES (?, ?, ?, ?)",
                (patient_id, name, key, number))
            self._log_change("exercise", patient_id, name, key, stored.get(key), number)
        self.conn.commit()
        return checked

    def set_exercise_threshold(self, patient_id: str, exercise_name: str, key: str, value) -> int:
        return self.set_exercise_thresholds(patient_id, exercise_name, {key: value})[key]

    def reset_exercise_threshold(self, patient_id: str, exercise_name: str, key: str) -> bool:
        self._known_key(key)
        self._require_patient(patient_id)
        name = self._exercise_name(exercise_name)
        old = self.get_exercise_thresholds(patient_id).get(name, {}).get(key)
        if old is None:
            return False
        self.conn.execute("DELETE FROM exercise_thresholds WHERE patient_id = ? AND exercise_name = ? AND key = ?",
                          (patient_id, name, key))
        self._log_change("exercise", patient_id, name, key, old, None)
        self.conn.commit()
        return True

    def reset_exercise_thresholds(self, patient_id: str, exercise_name: str) -> int:
        self._require_patient(patient_id)
        name = self._exercise_name(exercise_name)
        stored = self.get_exercise_thresholds(patient_id).get(name, {})
        for key, old in stored.items():
            self._log_change("exercise", patient_id, name, key, old, None)
        self.conn.execute("DELETE FROM exercise_thresholds WHERE patient_id = ? AND exercise_name = ?", (patient_id, name))
        self.conn.commit()
        return len(stored)

    # installation level

    def get_installation_thresholds(self) -> Dict[str, int]:
        rows = self.conn.execute("SELECT key, value FROM installation_thresholds ORDER BY key").fetchall()
        return {r["key"]: int(r["value"]) for r in rows}

    def set_installation_thresholds(self, values: Dict[str, Any]) -> Dict[str, int]:
        checked = {key: thresholds.validate(key, value) for key, value in values.items()}
        stored = self.get_installation_thresholds()
        for key, number in checked.items():
            self.conn.execute("INSERT OR REPLACE INTO installation_thresholds (key, value) VALUES (?, ?)", (key, number))
            self._log_change("installation", None, None, key, stored.get(key), number)
        self.conn.commit()
        return checked

    def set_installation_threshold(self, key: str, value) -> int:
        return self.set_installation_thresholds({key: value})[key]

    def reset_installation_threshold(self, key: str) -> bool:
        self._known_key(key)
        old = self.get_installation_thresholds().get(key)
        if old is None:
            return False
        self.conn.execute("DELETE FROM installation_thresholds WHERE key = ?", (key,))
        self._log_change("installation", None, None, key, old, None)
        self.conn.commit()
        return True

    def restore_builtin_thresholds(self) -> int:
        """Remove every installation value; patient overrides are untouched."""
        stored = self.get_installation_thresholds()
        for key, old in stored.items():
            self._log_change("installation", None, None, key, old, None)
        self.conn.execute("DELETE FROM installation_thresholds")
        self.conn.commit()
        return len(stored)

    # resolution

    def effective_thresholds(self, patient_id: str, exercise_name: Optional[str] = None) -> "thresholds.Thresholds":
        """The set in use for the patient, or for one of the patient's exercises."""
        self._require_patient(patient_id)
        exercise = self.get_exercise_thresholds(patient_id).get(exercise_name) if exercise_name else None
        return thresholds.resolve(self.get_patient_thresholds(patient_id), self.get_installation_thresholds(), exercise)

    def effective_thresholds_by_exercise(self, patient_id: str) -> Dict[str, "thresholds.Thresholds"]:
        """Only exercises that have an override; every other exercise uses `effective_thresholds(patient)`."""
        self._require_patient(patient_id)
        patient, installation = self.get_patient_thresholds(patient_id), self.get_installation_thresholds()
        return {name: thresholds.resolve(patient, installation, values)
                for name, values in self.get_exercise_thresholds(patient_id).items()}

    def _all_patient_values(self) -> Dict[str, Dict[str, int]]:
        per_patient: Dict[str, Dict[str, int]] = {}
        for r in self.conn.execute("SELECT patient_id, key, value FROM patient_thresholds"):
            per_patient.setdefault(r["patient_id"], {})[r["key"]] = int(r["value"])
        return per_patient

    def effective_thresholds_all(self) -> Dict[str, "thresholds.Thresholds"]:
        """The set in use for every patient, from two queries (roster and queue)."""
        installation = self.get_installation_thresholds()
        per_patient = self._all_patient_values()
        shared = thresholds.resolve(None, installation)
        ids = [r[0] for r in self.conn.execute("SELECT id FROM patients")]
        return {pid: (thresholds.resolve(per_patient[pid], installation) if pid in per_patient else shared)
                for pid in ids}

    def effective_thresholds_by_exercise_all(self) -> Dict[str, Dict[str, "thresholds.Thresholds"]]:
        """Exercise-specific sets for every patient that has any, from one pass over each table."""
        installation = self.get_installation_thresholds()
        per_patient = self._all_patient_values()
        raw: Dict[str, Dict[str, Dict[str, int]]] = {}
        for r in self.conn.execute("SELECT patient_id, exercise_name, key, value FROM exercise_thresholds"):
            raw.setdefault(r["patient_id"], {}).setdefault(r["exercise_name"], {})[r["key"]] = int(r["value"])
        return {pid: {name: thresholds.resolve(per_patient.get(pid), installation, values) for name, values in ex.items()}
                for pid, ex in raw.items()}

    def threshold_history(self, patient_id: Optional[str], limit: Optional[int] = None) -> List[ThresholdChange]:
        """Newest first. For a patient: the patient's and their exercises' changes plus installation
        changes (they alter the patient's effective values). For None: installation changes only."""
        if patient_id is None:
            sql, args = "SELECT * FROM threshold_changes WHERE scope = 'installation' ORDER BY id DESC", ()
        else:
            self._require_patient(patient_id)
            sql = "SELECT * FROM threshold_changes WHERE patient_id = ? OR scope = 'installation' ORDER BY id DESC"
            args = (patient_id,)
        if limit:
            sql += f" LIMIT {int(limit)}"
        return [ThresholdChange(id=r["id"], changed_at=r["changed_at"], scope=r["scope"], patient_id=r["patient_id"],
                                exercise_name=r["exercise_name"], key=r["key"], old_value=r["old_value"],
                                new_value=r["new_value"]) for r in self.conn.execute(sql, args)]

    def sessions_in_period(self, patient_id: str, since: Optional[datetime]) -> List[Session]:
        """Full session graphs for a patient, oldest first, started at or after `since` (all when None)."""
        if since is None:
            rows = self.conn.execute(
                "SELECT id FROM sessions WHERE patient_id = ? ORDER BY start_time ASC, id ASC", (patient_id,)).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT id FROM sessions WHERE patient_id = ? AND start_time >= ? ORDER BY start_time ASC, id ASC",
                (patient_id, since.isoformat())).fetchall()
        return [self.load_session(r["id"]) for r in rows]

    def exercise_names(self, patient_id: str) -> List[str]:
        """Distinct exercise names recorded for the patient, in first-seen order."""
        rows = self.conn.execute(
            """
            SELECT es.exercise_name, MIN(s.start_time) AS first_seen
            FROM exercise_sets es JOIN sessions s ON s.id = es.session_id
            WHERE s.patient_id = ? GROUP BY es.exercise_name ORDER BY first_seen ASC, es.exercise_name
            """, (patient_id,)).fetchall()
        return [r["exercise_name"] for r in rows]

    def record_review_export(self, patient_id: str, fmt: str, period: str, path: Path | str) -> int:
        cur = self.conn.execute(
            "INSERT INTO review_exports (patient_id, format, period, path, created_at) VALUES (?, ?, ?, ?, ?)",
            (patient_id, fmt, period, str(path), self._now()))
        self.conn.commit()
        return int(cur.lastrowid)

    def set_review(self, session_id: int, next_step: str, notes: Optional[str] = None) -> Review:
        """Record (or replace) the PT's review of a session (FR-008, FR-009, FR-010)."""
        if next_step not in NEXT_STEPS:
            raise ReviewValidationError(f"next step must be one of {', '.join(NEXT_STEPS)}")
        try:
            clean_notes = validate_notes(notes)
        except PTLogError as exc:
            raise ReviewValidationError(str(exc)) from exc
        if self.conn.execute("SELECT 1 FROM sessions WHERE id = ?", (session_id,)).fetchone() is None:
            raise SessionNotFoundError(f"Session {session_id} not found")
        self._check_writable("sessions", session_id)
        self.conn.execute(
            "INSERT OR REPLACE INTO reviews (session_id, reviewed_at, notes, next_step) VALUES (?, ?, ?, ?)",
            (session_id, self._now(), clean_notes, next_step))
        self.conn.commit()
        return self.get_review(session_id)

    def get_review(self, session_id: int) -> Optional[Review]:
        row = self.conn.execute("SELECT * FROM reviews WHERE session_id = ?", (session_id,)).fetchone()
        return Review(row["session_id"], row["reviewed_at"], row["notes"], row["next_step"]) if row else None

    def pending_reviews(self, patient_id: str) -> List[SessionSummaryRow]:
        """Sessions of the patient without a review, newest first (FR-011)."""
        reviewed = {r[0] for r in self.conn.execute(
            "SELECT r.session_id FROM reviews r JOIN sessions s ON s.id = r.session_id WHERE s.patient_id = ?", (patient_id,))}
        return [row for row in self.list_sessions(patient_id) if row.id not in reviewed]

    # ---------------------------------------------------------------- tracker (feature 003)

    @staticmethod
    def _to_date(value) -> Optional[date]:
        if value is None:
            return None
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        return date.fromisoformat(str(value)[:10])

    @staticmethod
    def _assignment_from_row(row: sqlite3.Row) -> Assignment:
        details = json.loads(row["exercise_details"] or "{}") if "exercise_details" in row.keys() else {}
        return Assignment(row["id"], row["patient_id"], row["program_id"], row["program_name"],
                          json.loads(row["exercise_keys"]), row["sessions_per_week"], row["start_date"],
                          row["end_date"], row["created_at"], details)

    def assign_program(self, patient_id: str, program_id: str, program_name: str, exercise_keys: List[str],
                       sessions_per_week: int = 3, start_date=None, end_date=None,
                       exercise_details: Optional[Dict[str, dict]] = None) -> Assignment:
        """Assign a program; any assignment still open on the new start ends the day before (FR-006, FR-007).
        Per-exercise details (021 N1) are kept only for exercises in the program."""
        from . import prescription
        from .programs import validate_exercise_keys
        patient = self.get_patient(patient_id)
        if patient is None:
            raise PatientNotFoundError(f"Patient '{patient_id}' not found")
        if patient.is_builtin:
            raise BuiltinPatientError("The built-in 'unassigned' patient cannot be assigned a program")
        keys = validate_exercise_keys(list(exercise_keys))
        if not (1 <= int(sessions_per_week) <= 14):
            raise AssignmentValidationError("sessions per week must be 1–14")
        start = self._to_date(start_date) or self.clock().date()
        end = self._to_date(end_date)
        if end is not None and end < start:
            raise AssignmentValidationError("end date must not be before the start date")
        details = {k: d for k, d in ((k, prescription.clean(v)) for k, v in (exercise_details or {}).items()
                                     if k in keys) if d}
        plan = self._plan_for_write(patient.id)
        previous_day = (start - timedelta(days=1)).isoformat()
        self.conn.execute(
            "UPDATE assignments SET end_date = ? WHERE patient_id = ? AND (end_date IS NULL OR end_date >= ?)",
            (previous_day, patient.id, start.isoformat()))
        cur = self.conn.execute(
            """
            INSERT INTO assignments (patient_id, program_id, program_name, exercise_keys, sessions_per_week,
                                     start_date, end_date, created_at, plan_id, exercise_details)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (patient.id, program_id, program_name, json.dumps(keys), int(sessions_per_week), start.isoformat(),
             end.isoformat() if end else None, self._now(), plan, json.dumps(details, sort_keys=True)))
        self.conn.commit()
        row = self.conn.execute("SELECT * FROM assignments WHERE id = ?", (cur.lastrowid,)).fetchone()
        return self._assignment_from_row(row)

    def active_assignment(self, patient_id: str, on=None) -> Optional[Assignment]:
        on_date = (self._to_date(on) or self.clock().date()).isoformat()
        row = self.conn.execute(
            """
            SELECT * FROM assignments WHERE patient_id = ? AND start_date <= ? AND (end_date IS NULL OR end_date >= ?)
            ORDER BY start_date DESC, id DESC LIMIT 1
            """, (patient_id, on_date, on_date)).fetchone()
        return self._assignment_from_row(row) if row else None

    def _current_assignment_for_write(self, patient_id: str) -> Assignment:
        patient = self.get_patient(patient_id)
        if patient is None:
            raise PatientNotFoundError(f"Patient '{patient_id}' not found")
        current = self.active_assignment(patient.id)
        if current is None:
            raise AssignmentValidationError("There is no current program. Assign one first.")
        return current

    def set_exercise_detail(self, patient_id: str, exercise_key: str, detail: Optional[dict]) -> Assignment:
        """Change one exercise's details in the current program, in place (021 FR-002): the assignment and its dates
        stay the same, so adherence history is unchanged. Empty details clear them."""
        from . import prescription
        current = self._current_assignment_for_write(patient_id)
        if exercise_key not in current.exercise_keys:
            raise AssignmentValidationError("That exercise is not in the current program.")
        details = dict(current.exercise_details)
        cleaned = prescription.clean(detail)
        if cleaned:
            details[exercise_key] = cleaned
        else:
            details.pop(exercise_key, None)
        self.conn.execute("UPDATE assignments SET exercise_details = ? WHERE id = ?",
                          (json.dumps(details, sort_keys=True), current.id))
        self.conn.commit()
        return self.active_assignment(patient_id)

    def change_program_exercises(self, patient_id: str, exercise_keys: List[str]) -> Assignment:
        """Add or remove exercises (021 FR-003, owner's decision D2): a new assignment starts today with the same
        program, weekly sessions and end, carrying the details over for exercises in both, so past weeks keep the
        list they had. A program that started today is changed in place, as it has no past weeks yet."""
        from .programs import validate_exercise_keys
        current = self._current_assignment_for_write(patient_id)
        keys = validate_exercise_keys(list(exercise_keys))
        if keys == current.exercise_keys:
            return current
        details = {k: v for k, v in current.exercise_details.items() if k in keys}
        today = self.clock().date()
        if current.start_date == today.isoformat():
            self.conn.execute("UPDATE assignments SET exercise_keys = ?, exercise_details = ? WHERE id = ?",
                              (json.dumps(keys), json.dumps(details, sort_keys=True), current.id))
            self.conn.commit()
            return self.active_assignment(patient_id)
        return self.assign_program(patient_id, current.program_id, current.program_name, keys,
                                   current.sessions_per_week, today, current.end_date, details)

    def assignment_history(self, patient_id: str) -> List[Assignment]:
        rows = self.conn.execute(
            "SELECT * FROM assignments WHERE patient_id = ? ORDER BY start_date DESC, id DESC", (patient_id,)).fetchall()
        return [self._assignment_from_row(r) for r in rows]

    def discharge(self, patient_id: str, on=None, reason: Optional[str] = None) -> Discharge:
        patient = self.get_patient(patient_id)
        if patient is None:
            raise PatientNotFoundError(f"Patient '{patient_id}' not found")
        if patient.is_builtin:
            raise BuiltinPatientError("The built-in 'unassigned' patient cannot be discharged")
        clean = validate_notes(reason, what="Discharge reason")
        on_date = (self._to_date(on) or self.clock().date()).isoformat()
        self.conn.execute(
            "INSERT OR REPLACE INTO discharges (patient_id, discharged_on, reason, created_at) VALUES (?, ?, ?, ?)",
            (patient.id, on_date, clean, self._now()))
        self.conn.commit()
        return self.get_discharge(patient.id)

    def reactivate(self, patient_id: str) -> bool:
        cur = self.conn.execute("DELETE FROM discharges WHERE patient_id = ?", (patient_id,))
        self.conn.commit()
        return cur.rowcount > 0

    def get_discharge(self, patient_id: str) -> Optional[Discharge]:
        row = self.conn.execute("SELECT * FROM discharges WHERE patient_id = ?", (patient_id,)).fetchone()
        return Discharge(row["patient_id"], row["discharged_on"], row["reason"], row["created_at"]) if row else None

    def active_patients(self) -> List[Patient]:
        discharged = {r[0] for r in self.conn.execute("SELECT patient_id FROM discharges")}
        return [p for p in self.list_patients() if p.id not in discharged]

    def discharged_patients(self) -> List[tuple]:
        rows = self.conn.execute("SELECT patient_id FROM discharges ORDER BY discharged_on DESC, patient_id").fetchall()
        result = []
        for r in rows:
            patient = self.get_patient(r["patient_id"])
            if patient is not None:
                result.append((patient, self.get_discharge(patient.id)))
        return result

    def get_adherence_threshold(self) -> int:
        """The installation's adherence threshold (percent); patients may override it."""
        return thresholds.resolve(None, self.get_installation_thresholds()).adherence

    def set_adherence_threshold(self, value: int) -> int:
        return self.set_installation_threshold("adherence", value)

    # ---------------------------------------------------------------- patient portal (feature 007)

    def _access_status(self, patient_id: str, row) -> AccessStatus:
        if row is None:
            return AccessStatus(patient_id=patient_id, state="none")
        if row["revoked_at"]:
            state = "revoked"
        elif _ts_key(row["expires_at"]) <= _ts_key(self._now()):
            state = "expired"
        else:
            state = "active"
        return AccessStatus(patient_id=patient_id, state=state, created_at=row["created_at"],
                            expires_at=row["expires_at"], revoked_at=row["revoked_at"],
                            last_used_at=row["last_used_at"])

    def portal_set_code(self, patient_id: str, code_lookup: str, expires_at: datetime) -> AccessStatus:
        """Store the patient's one access code (as its lookup hash). Replaces any earlier code and
        ends every sign-in of the patient."""
        patient = self.get_patient(patient_id)
        if patient is None:
            raise PatientNotFoundError(f"Patient '{patient_id}' not found")
        if patient.is_builtin:
            raise PortalError("Home access cannot be given to the built-in patient")
        if self.get_discharge(patient_id) is not None:
            raise PortalError(f"Patient '{patient_id}' is discharged; reactivate them before giving home access")
        try:
            self.conn.execute("DELETE FROM portal_sessions WHERE patient_id = ?", (patient_id,))
            # Plain INSERT after deleting this patient's row: "OR REPLACE" would resolve a duplicate
            # lookup hash by deleting another patient's access.
            self.conn.execute("DELETE FROM portal_access WHERE patient_id = ?", (patient_id,))
            self.conn.execute(
                "INSERT INTO portal_access (patient_id, code_lookup, created_at, expires_at, revoked_at, last_used_at) "
                "VALUES (?, ?, ?, ?, NULL, NULL)", (patient_id, code_lookup, self._now(), expires_at.isoformat()))
            self.conn.commit()
        except sqlite3.IntegrityError:
            self.conn.rollback()
            raise
        return self.portal_status(patient_id)

    def portal_status(self, patient_id: str) -> AccessStatus:
        row = self.conn.execute("SELECT * FROM portal_access WHERE patient_id = ?", (patient_id,)).fetchone()
        return self._access_status(patient_id, row)

    def portal_lookup(self, code_lookup: str) -> Optional[AccessStatus]:
        row = self.conn.execute("SELECT * FROM portal_access WHERE code_lookup = ?", (code_lookup,)).fetchone()
        return self._access_status(row["patient_id"], row) if row else None

    def portal_list(self) -> List[AccessStatus]:
        """Every non-built-in patient with their home access state, by ID."""
        rows = {r["patient_id"]: r for r in self.conn.execute("SELECT * FROM portal_access")}
        ids = [r[0] for r in self.conn.execute("SELECT id FROM patients WHERE is_builtin = 0 ORDER BY id")]
        return [self._access_status(pid, rows.get(pid)) for pid in ids]

    def portal_revoke(self, patient_id: str) -> bool:
        cur = self.conn.execute(
            "UPDATE portal_access SET revoked_at = ? WHERE patient_id = ? AND revoked_at IS NULL",
            (self._now(), patient_id))
        self.conn.execute("DELETE FROM portal_sessions WHERE patient_id = ?", (patient_id,))
        self.conn.commit()
        return cur.rowcount > 0

    def portal_touch(self, patient_id: str) -> None:
        self.conn.execute("UPDATE portal_access SET last_used_at = ? WHERE patient_id = ?", (self._now(), patient_id))
        self.conn.commit()

    def portal_signin_create(self, token_hash: str, patient_id: str, expires_at: datetime, keep: int = 3) -> None:
        now = self._now()
        self.conn.execute(
            "INSERT INTO portal_sessions (token_hash, patient_id, created_at, last_seen_at, expires_at) VALUES (?, ?, ?, ?, ?)",
            (token_hash, patient_id, now, now, expires_at.isoformat()))
        self.conn.execute(
            "DELETE FROM portal_sessions WHERE patient_id = ? AND token_hash NOT IN ("
            "SELECT token_hash FROM portal_sessions WHERE patient_id = ? ORDER BY created_at DESC, rowid DESC LIMIT ?)",
            (patient_id, patient_id, int(keep)))
        self.conn.commit()

    def portal_signin_get(self, token_hash: str) -> Optional[PortalSignIn]:
        row = self.conn.execute("SELECT * FROM portal_sessions WHERE token_hash = ?", (token_hash,)).fetchone()
        if row is None:
            return None
        return PortalSignIn(patient_id=row["patient_id"], created_at=row["created_at"],
                            last_seen_at=row["last_seen_at"], expires_at=row["expires_at"])

    def portal_signin_touch(self, token_hash: str) -> None:
        self.conn.execute("UPDATE portal_sessions SET last_seen_at = ? WHERE token_hash = ?", (self._now(), token_hash))
        self.conn.commit()

    def portal_signin_delete(self, token_hash: str) -> None:
        self.conn.execute("DELETE FROM portal_sessions WHERE token_hash = ?", (token_hash,))
        self.conn.commit()

    def portal_audit_add(self, event: str, patient_id: Optional[str], client: Optional[str],
                         detail: Optional[str] = None) -> None:
        try:
            self.conn.execute("INSERT INTO portal_audit (at, patient_id, event, client, detail) VALUES (?, ?, ?, ?, ?)",
                              (self._now(), patient_id, event, client, detail))
            self.conn.commit()
        except sqlite3.IntegrityError:
            self.conn.rollback()
            raise

    def portal_audit_list(self, patient_id: Optional[str] = None, limit: int = 200) -> List[AuditEntry]:
        sql, args = "SELECT * FROM portal_audit", ()
        if patient_id is not None:
            sql, args = sql + " WHERE patient_id = ?", (patient_id,)
        rows = self.conn.execute(sql + f" ORDER BY id DESC LIMIT {int(limit)}", args).fetchall()
        return [AuditEntry(id=r["id"], at=r["at"], patient_id=r["patient_id"], event=r["event"],
                           client=r["client"], detail=r["detail"]) for r in rows]

    # accounts, invitations, and caseloads (feature 016); the rules live in src/portal/accounts.py

    @staticmethod
    def _account(row) -> Account:
        return Account(id=row["id"], username=row["username"], display_name=row["display_name"], role=row["role"],
                       is_admin=bool(row["is_admin"]), patient_id=row["patient_id"], status=row["status"],
                       has_password=row["password_hash"] is not None, created_at=row["created_at"],
                       two_step=row["totp_confirmed_at"] is not None)

    # two-step sign-in (spec 024, Story 5). The rules live in src/portal/twostep.py and src/portal/admin.py; the key
    # arrives here already encrypted, and recovery codes arrive as hashes.

    def two_step_get(self, account_id: int) -> dict:
        row = self.conn.execute("SELECT totp_secret, totp_confirmed_at, totp_last_step FROM accounts WHERE id = ?",
                                (account_id,)).fetchone()
        return ({"secret": row["totp_secret"], "confirmed_at": row["totp_confirmed_at"],
                 "last_step": row["totp_last_step"]} if row else {"secret": None, "confirmed_at": None, "last_step": None})

    def two_step_set_pending(self, account_id: int, sealed_secret: str) -> None:
        self.conn.execute("UPDATE accounts SET totp_secret = ?, totp_confirmed_at = NULL, totp_last_step = NULL "
                          "WHERE id = ?", (sealed_secret, account_id))
        self.conn.commit()

    def two_step_confirm(self, account_id: int, step: int, sealed_secret: str) -> None:
        """Two-step is on from here. `sealed_secret` is the key on its own, no longer tied to the set-up's sign-in."""
        self.conn.execute("UPDATE accounts SET totp_secret = ?, totp_confirmed_at = ?, totp_last_step = ? WHERE id = ?",
                          (sealed_secret, self._now(), int(step), account_id))
        self.conn.commit()

    def two_step_used(self, account_id: int, step: int) -> bool:
        """This time step's code is used now: it and every earlier one are refused from here on. False when this
        step, or a later one, was used first by another request, so a code is never accepted twice."""
        cur = self.conn.execute("UPDATE accounts SET totp_last_step = ? WHERE id = ? AND "
                                "(totp_last_step IS NULL OR totp_last_step < ?)", (int(step), account_id, int(step)))
        self.conn.commit()
        return cur.rowcount > 0

    def second_step_attempt(self, client: Optional[str], account_id: int) -> tuple:
        """Count a code attempt as wrong before it is looked at: (its history row, wrong codes in a row with it).
        Requests sent together each see the ones written before them, so a burst cannot outrun the cap."""
        cur = self.conn.execute("INSERT INTO admin_audit (at, event, client, account_id) "
                                "VALUES (?, 'second_step_failed', ?, ?)", (self._now(), client, account_id))
        self.conn.commit()
        return cur.lastrowid, self.second_step_failures(account_id)

    def second_step_attempt_ok(self, row_id: int) -> None:
        """The attempt was right after all: its provisional "wrong code" row goes. Nothing else is ever removed
        from the sign-in history."""
        self.conn.execute("DELETE FROM admin_audit WHERE id = ? AND event = 'second_step_failed'", (row_id,))
        self.conn.commit()

    def second_step_failures(self, account_id: int) -> int:
        """Wrong codes in a row for this account: since its last sign-in with a code, and since two-step was last
        turned on (spec 024, FR-015). Counted from the sign-in history, which is never pruned."""
        return self.conn.execute(
            "SELECT COUNT(*) FROM admin_audit WHERE account_id = ? AND event = 'second_step_failed' "
            "AND id > COALESCE((SELECT MAX(id) FROM admin_audit WHERE account_id = ? AND event = 'second_step_ok'), 0) "
            "AND at >= COALESCE((SELECT totp_confirmed_at FROM accounts WHERE id = ?), '')",
            (account_id, account_id, account_id)).fetchone()[0]

    def two_step_clear(self, account_id: int) -> None:
        self.conn.execute("UPDATE accounts SET totp_secret = NULL, totp_confirmed_at = NULL, totp_last_step = NULL "
                          "WHERE id = ?", (account_id,))
        self.conn.execute("DELETE FROM recovery_codes WHERE account_id = ?", (account_id,))
        self.conn.commit()

    def recovery_codes_replace(self, account_id: int, hashes: List[str]) -> None:
        self.conn.execute("DELETE FROM recovery_codes WHERE account_id = ?", (account_id,))
        self.conn.executemany("INSERT INTO recovery_codes (account_id, code_hash) VALUES (?, ?)",
                              [(account_id, h) for h in hashes])
        self.conn.commit()

    def recovery_code_use(self, account_id: int, code_hash: str) -> bool:
        cur = self.conn.execute("UPDATE recovery_codes SET used_at = ? WHERE account_id = ? AND code_hash = ? "
                                "AND used_at IS NULL", (self._now(), account_id, code_hash))
        self.conn.commit()
        return cur.rowcount > 0

    def recovery_codes_left(self, account_id: int) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM recovery_codes WHERE account_id = ? AND used_at IS NULL",
                                 (account_id,)).fetchone()[0]

    def end_other_sign_ins(self, account_id: int, keep_token_hash: str) -> None:
        """Every staff sign-in of this account but one ends now (two-step was just turned on in that one)."""
        self.conn.execute("DELETE FROM admin_signins WHERE account_id = ? AND token_hash != ?",
                          (account_id, keep_token_hash))
        self.conn.commit()

    def end_sign_ins(self, account_id: int) -> None:
        """Every staff sign-in of this account ends now (a two-step reset)."""
        self._end_sign_ins(account_id)
        self.conn.commit()

    def account_create(self, username: str, display_name: str, role: str, is_admin: bool,
                       patient_id: Optional[str], salt: Optional[str], password_hash: Optional[str]) -> Account:
        cur = self.conn.execute(
            "INSERT INTO accounts (username, display_name, role, is_admin, patient_id, salt, password_hash, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (username, display_name, role, int(is_admin), patient_id, salt, password_hash, self._now()))
        self.conn.commit()
        return self.account_get(cur.lastrowid)

    def account_get(self, account_id: int) -> Optional[Account]:
        row = self.conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
        return self._account(row) if row else None

    def account_by_username(self, username: str) -> Optional[Account]:
        row = self.conn.execute("SELECT * FROM accounts WHERE username = ?", (username,)).fetchone()
        return self._account(row) if row else None

    def account_by_patient(self, patient_id: str) -> Optional[Account]:
        row = self.conn.execute("SELECT * FROM accounts WHERE patient_id = ?", (patient_id,)).fetchone()
        return self._account(row) if row else None

    def account_delete(self, account_id: int) -> None:
        self.conn.execute("DELETE FROM accounts WHERE id = ?", (account_id,))
        self.conn.commit()

    def patient_exists(self, patient_id: str) -> bool:
        """Whether the record holds this patient, whatever this store is restricted to (admin use)."""
        return self.conn.execute("SELECT 1 FROM patients WHERE id = ?", (patient_id,)).fetchone() is not None

    def account_list(self) -> List[Account]:
        return [self._account(r) for r in self.conn.execute("SELECT * FROM accounts ORDER BY id")]

    def account_secret(self, account_id: int) -> Optional[tuple]:
        """(salt, password_hash), or None when no password is set."""
        row = self.conn.execute("SELECT salt, password_hash FROM accounts WHERE id = ?", (account_id,)).fetchone()
        return (row["salt"], row["password_hash"]) if row and row["password_hash"] else None

    def account_set_password(self, account_id: int, salt: Optional[str], password_hash: Optional[str]) -> None:
        """Set or clear an account's password; every sign-in of that account ends."""
        self.conn.execute("UPDATE accounts SET salt = ?, password_hash = ? WHERE id = ?", (salt, password_hash, account_id))
        self._end_sign_ins(account_id)
        self.conn.commit()

    def account_set_status(self, account_id: int, status: str) -> None:
        self.conn.execute("UPDATE accounts SET status = ? WHERE id = ?", (status, account_id))
        if status != "active":
            self._end_sign_ins(account_id)
        self.conn.commit()

    def _end_sign_ins(self, account_id: int) -> None:
        self.conn.execute("DELETE FROM admin_signins WHERE account_id = ?", (account_id,))
        self.conn.execute("DELETE FROM portal_sessions WHERE token_hash IN (SELECT s.token_hash FROM portal_sessions s "
                          "JOIN accounts a ON a.patient_id = s.patient_id WHERE a.id = ?)", (account_id,))

    def account_prefs(self, account_id: int) -> dict:
        row = self.conn.execute("SELECT prefs FROM accounts WHERE id = ?", (account_id,)).fetchone()
        return json.loads(row["prefs"]) if row else {}

    def account_set_prefs(self, account_id: int, prefs: dict) -> None:
        self.conn.execute("UPDATE accounts SET prefs = ? WHERE id = ?", (json.dumps(prefs, sort_keys=True), account_id))
        self.conn.commit()

    def staff_password_exists(self) -> bool:
        return self.conn.execute("SELECT 1 FROM accounts WHERE role <> 'patient' AND status = 'active' "
                                 "AND password_hash IS NOT NULL LIMIT 1").fetchone() is not None

    def installation_account(self) -> Optional[Account]:
        """The first admin who is also a therapist: what the v7 shared password became."""
        row = self.conn.execute("SELECT * FROM accounts WHERE role = 'therapist' AND is_admin = 1 "
                                "ORDER BY id LIMIT 1").fetchone()
        return self._account(row) if row else None

    def caseload_set(self, patient_id: str, therapist_id: int) -> None:
        self.conn.execute("INSERT INTO caseloads (patient_id, therapist_id) VALUES (?, ?) "
                          "ON CONFLICT(patient_id) DO UPDATE SET therapist_id = excluded.therapist_id",
                          (patient_id, therapist_id))
        self.conn.commit()

    def caseload_of(self, patient_id: str) -> Optional[int]:
        row = self.conn.execute("SELECT therapist_id FROM caseloads WHERE patient_id = ?", (patient_id,)).fetchone()
        return row[0] if row else None

    def caseload_patients(self, therapist_id: int) -> List[str]:
        """The therapist's patients. An archived patient keeps their place (a restore puts them back) but is not
        listed (spec 024)."""
        return [r[0] for r in self.conn.execute(
            "SELECT c.patient_id FROM caseloads c JOIN patients p ON p.id = c.patient_id "
            "WHERE c.therapist_id = ? AND p.archived_at IS NULL AND p.erased_at IS NULL", (therapist_id,))]

    def unassigned_patients(self) -> List[str]:
        return [r[0] for r in self.conn.execute(
            "SELECT id FROM patients WHERE is_builtin = 0 AND archived_at IS NULL AND erased_at IS NULL "
            "AND id NOT IN (SELECT patient_id FROM caseloads)")]

    @staticmethod
    def _invitation(row, now: str) -> Invitation:
        state = ("used" if row["used_at"] else "revoked" if row["revoked_at"]
                 else "expired" if _ts_key(row["expires_at"]) <= _ts_key(now) else "invited")
        return Invitation(id=row["id"], role=row["role"], make_admin=bool(row["make_admin"]),
                          therapist_id=row["therapist_id"], patient_id=row["patient_id"], created_by=row["created_by"],
                          created_at=row["created_at"], expires_at=row["expires_at"], state=state)

    def invite_add(self, token_hash: str, role: str, make_admin: bool, therapist_id: Optional[int],
                   patient_id: Optional[str], created_by: int, expires_at: datetime) -> Invitation:
        cur = self.conn.execute(
            "INSERT INTO invitations (token_hash, role, make_admin, therapist_id, patient_id, created_by, created_at, "
            "expires_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (token_hash, role, int(make_admin), therapist_id, patient_id, created_by, self._now(), expires_at.isoformat()))
        self.conn.commit()
        return self.invite_get(cur.lastrowid)

    def invite_get(self, invite_id: int) -> Optional[Invitation]:
        row = self.conn.execute("SELECT * FROM invitations WHERE id = ?", (invite_id,)).fetchone()
        return self._invitation(row, self._now()) if row else None

    def invite_by_token(self, token_hash: str, now: str) -> Optional[Invitation]:
        row = self.conn.execute("SELECT * FROM invitations WHERE token_hash = ?", (token_hash,)).fetchone()
        return self._invitation(row, now) if row else None

    def invite_list(self) -> List[Invitation]:
        now = self._now()
        return [self._invitation(r, now) for r in self.conn.execute("SELECT * FROM invitations ORDER BY id")]

    def invite_mark_used(self, invite_id: int, account_id: int) -> bool:
        cur = self.conn.execute("UPDATE invitations SET used_at = ?, used_by = ? WHERE id = ? AND used_at IS NULL "
                                "AND revoked_at IS NULL", (self._now(), account_id, invite_id))
        self.conn.commit()
        return cur.rowcount > 0

    def invite_revoke(self, invite_id: int) -> bool:
        cur = self.conn.execute("UPDATE invitations SET revoked_at = ? WHERE id = ? AND used_at IS NULL "
                                "AND revoked_at IS NULL", (self._now(), invite_id))
        self.conn.commit()
        return cur.rowcount > 0

    def account_audit_add(self, event: str, actor: Optional[int], subject: Optional[str] = None) -> None:
        if event not in ACCOUNT_EVENTS:
            raise ValueError(f"Unknown account event {event!r}")
        self.conn.execute("INSERT INTO account_audit (at, event, actor, subject) VALUES (?, ?, ?, ?)",
                          (self._now(), event, actor, subject))
        self.conn.commit()

    def account_audit_list(self, limit: int = 200, offset: int = 0) -> List[dict]:
        rows = self.conn.execute(f"SELECT * FROM account_audit ORDER BY id DESC LIMIT {int(limit)} "
                                 f"OFFSET {int(offset)}").fetchall()
        return [{"at": r["at"], "event": r["event"], "actor": r["actor"], "subject": r["subject"]} for r in rows]

    # who opened what (spec 024, Story 3): written by src/clinic/access_log.py. There is no update and no delete.

    def record_view_add(self, account_id: int, patient_id: Optional[str], area: str, how: str) -> None:
        self.conn.execute("INSERT INTO record_views (at, account_id, patient_id, area, how) VALUES (?, ?, ?, ?, ?)",
                          (self._now(), int(account_id), patient_id, area, how))
        self.conn.commit()

    def record_view_last(self, account_id: int, patient_id: Optional[str], area: str, how: str) -> Optional[str]:
        """When this person last did exactly this, or None."""
        row = self.conn.execute(
            "SELECT at FROM record_views WHERE account_id = ? AND patient_id IS ? AND area = ? AND how = ? "
            "ORDER BY id DESC LIMIT 1", (int(account_id), patient_id, area, how)).fetchone()
        return row[0] if row else None

    def record_views(self, patient_id: Optional[str] = None, limit: int = 200, offset: int = 0) -> List[dict]:
        """Newest first: one patient's rows, or everyone's. Not limited by who may see the patient: the rows are
        for the patient's own therapist (who has just been checked) and for admins."""
        where, args = ("WHERE patient_id = ?", [patient_id]) if patient_id is not None else ("", [])
        rows = self.conn.execute(f"SELECT id, at, account_id, patient_id, area, how FROM record_views {where} "
                                 f"ORDER BY id DESC LIMIT {int(limit)} OFFSET {int(offset)}", args).fetchall()
        return [dict(r) for r in rows]

    # therapist sign-in tokens (feature 007, US6; per account since feature 016)

    def admin_token_add(self, token_hash: str, kind: str, expires_at: datetime, account_id: int) -> None:
        now = self._now()
        self.conn.execute("DELETE FROM admin_signins WHERE expires_at <= ?", (now,))
        self.conn.execute("INSERT INTO admin_signins (token_hash, kind, account_id, created_at, expires_at, "
                          "last_seen_at) VALUES (?, ?, ?, ?, ?, ?)",
                          (token_hash, kind, account_id, now, expires_at.isoformat(), now))
        self.conn.commit()

    def admin_token_get(self, token_hash: str) -> Optional[tuple]:
        """(kind, expires_at, account_id, last_seen_at)."""
        row = self.conn.execute("SELECT kind, expires_at, account_id, last_seen_at FROM admin_signins "
                                "WHERE token_hash = ?", (token_hash,)).fetchone()
        return (row["kind"], row["expires_at"], row["account_id"], row["last_seen_at"]) if row else None

    def admin_token_touch(self, token_hash: str, at: datetime) -> None:
        """The staff member did something: the idle limit counts from here (spec 024, FR-005)."""
        self.conn.execute("UPDATE admin_signins SET last_seen_at = ? WHERE token_hash = ?", (at.isoformat(), token_hash))
        self.conn.commit()

    def admin_token_delete(self, token_hash: str) -> bool:
        cur = self.conn.execute("DELETE FROM admin_signins WHERE token_hash = ?", (token_hash,))
        self.conn.commit()
        return cur.rowcount > 0

    # A staff sign-in event's account (021 N4, v19): the account's id; UNKNOWN_USERNAME for a failed attempt with a
    # username no account has (the typed name is never stored); NULL for events from before v19.
    UNKNOWN_USERNAME = 0

    def admin_audit_add(self, event: str, client: Optional[str] = None, account_id: Optional[int] = None) -> None:
        if event not in SIGNIN_EVENTS:
            raise ValueError(f"Unknown sign-in event {event!r}")
        self.conn.execute("INSERT INTO admin_audit (at, event, client, account_id) VALUES (?, ?, ?, ?)",
                          (self._now(), event, client, account_id))
        self.conn.commit()

    def admin_audit_list(self, limit: int = 200, offset: int = 0) -> List[dict]:
        rows = self.conn.execute(f"SELECT at, event, client, account_id FROM admin_audit ORDER BY id DESC "
                                 f"LIMIT {int(limit)} OFFSET {int(offset)}").fetchall()
        return [{"at": r["at"], "event": r["event"], "client": r["client"], "account_id": r["account_id"]}
                for r in rows]

    # plans of care (feature 017); the rules live in src/portal/plans.py

    @staticmethod
    def _plan(row) -> Plan:
        return Plan(id=int(row["id"]), patient_id=row["patient_id"], title=row["title"], diagnosis=row["diagnosis"],
                    diagnosis_visible=bool(row["diagnosis_visible"]), start_date=row["start_date"],
                    end_date=row["end_date"], status=row["status"], created_at=row["created_at"],
                    archived_at=row["archived_at"])

    def plan_add(self, patient_id: str, title: str = "Plan of care", diagnosis: str = "",
                 diagnosis_visible: bool = False, start_date: Optional[str] = None, commit: bool = True) -> Plan:
        self._require_patient(patient_id)
        now = self._now()
        cur = self.conn.execute(
            "INSERT INTO plans_of_care (patient_id, title, diagnosis, diagnosis_visible, start_date, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (patient_id, title, diagnosis or "", 1 if diagnosis_visible else 0, start_date or now[:10], now))
        if commit:
            self.conn.commit()
        return self._plan(self.conn.execute("SELECT * FROM plans_of_care WHERE id = ?", (cur.lastrowid,)).fetchone())

    def plan_get(self, plan_id) -> Optional[Plan]:
        try:
            plan_id = int(plan_id)
        except (TypeError, ValueError):
            return None
        row = self.conn.execute("SELECT * FROM plans_of_care WHERE id = ?", (plan_id,)).fetchone()
        return self._plan(row) if row and self._vis(row["patient_id"]) else None

    def plans(self, patient_id: str) -> List[Plan]:
        if not self._vis(patient_id):
            return []
        return [self._plan(r) for r in self.conn.execute(
            "SELECT * FROM plans_of_care WHERE patient_id = ? ORDER BY id", (patient_id,))]

    def current_plan(self, patient_id: str) -> Optional[Plan]:
        """Where a write lands when no plan is named: the newest plan that is not archived."""
        row = self.conn.execute(
            "SELECT * FROM plans_of_care WHERE patient_id = ? AND status <> 'archived' "
            "ORDER BY status = 'active' DESC, id DESC LIMIT 1", (patient_id,)).fetchone()
        return self._plan(row) if row else None

    def _plan_for_write(self, patient_id: str, plan_id: Optional[int] = None) -> int:
        """The plan a new row belongs to, refusing an archived one (FR-002).

        A patient with no plan at all (one registered by an older build, or the built-in patient) gets
        one here, so a write never fails for want of a plan."""
        if plan_id is not None:
            plan = self.plan_get(plan_id)
            if plan is None or plan.patient_id != patient_id:
                raise PlanNotFound(f"No plan of care {plan_id} for this patient")
            if plan.read_only:
                raise PlanArchived()
            return plan.id
        plan = self.current_plan(patient_id)
        if plan is not None:
            return plan.id
        if self.conn.execute("SELECT 1 FROM plans_of_care WHERE patient_id = ?", (patient_id,)).fetchone():
            raise PlanArchived()
        return self.plan_add(patient_id, commit=False).id

    def require_writable_plan(self, patient_id: str) -> None:
        """Refuse up front (before an upload starts, say) when every plan the patient has is archived."""
        if self.current_plan(patient_id) is None and self.conn.execute(
                "SELECT 1 FROM plans_of_care WHERE patient_id = ?", (patient_id,)).fetchone():
            raise PlanArchived()

    def _check_writable(self, table: str, row_id) -> None:
        """Refuse an edit to a row whose plan is archived."""
        row = self.conn.execute(
            f"SELECT p.status FROM {table} t JOIN plans_of_care p ON p.id = t.plan_id WHERE t.id = ?",
            (row_id,)).fetchone()
        if row and row["status"] == "archived":
            raise PlanArchived()

    def plan_update(self, plan_id: int, **fields) -> Plan:
        allowed = {"title", "diagnosis", "diagnosis_visible", "start_date", "end_date"}
        bad = set(fields) - allowed
        if bad:
            raise ValueError(f"cannot update {bad}")
        plan = self.plan_get(plan_id)
        if plan is None:
            raise PlanNotFound(f"No plan of care {plan_id}")
        if plan.read_only:
            raise PlanArchived()
        if "diagnosis_visible" in fields:
            fields["diagnosis_visible"] = 1 if fields["diagnosis_visible"] else 0
        if fields:
            sets = ", ".join(f"{k} = ?" for k in fields)
            self.conn.execute(f"UPDATE plans_of_care SET {sets} WHERE id = ?", (*fields.values(), plan.id))
            self.conn.commit()
        return self.plan_get(plan.id)

    def plan_set_status(self, plan_id: int, status: str) -> Plan:
        if status not in PLAN_STATUSES:
            raise PTLogError(f"status must be one of {', '.join(PLAN_STATUSES)}")
        plan = self.plan_get(plan_id)
        if plan is None:
            raise PlanNotFound(f"No plan of care {plan_id}")
        if plan.read_only:
            raise PlanArchived()
        if status == "archived" and plan.status != "completed":
            raise PTLogError("Mark the plan completed before archiving it.")
        end = plan.end_date or (self._now()[:10] if status != "active" else None)
        if status == "active":
            end = None
        self.conn.execute("UPDATE plans_of_care SET status = ?, end_date = ?, archived_at = ? WHERE id = ?",
                          (status, end, self._now() if status == "archived" else None, plan.id))
        self.conn.commit()
        return self.plan_get(plan.id)

    # appointments (feature 017)

    @staticmethod
    def _appointment(row) -> Appointment:
        return Appointment(id=int(row["id"]), plan_id=int(row["plan_id"]), patient_id=row["patient_id"],
                           starts_at=row["starts_at"], minutes=int(row["minutes"]), note=row["note"],
                           status=row["status"], reschedule_requested=bool(row["reschedule_requested"]),
                           request_note=row["request_note"], response_note=row["response_note"],
                           created_at=row["created_at"], updated_at=row["updated_at"],
                           requested_starts_at=row["requested_starts_at"] if "requested_starts_at" in row.keys()
                           else None)

    def appointment_add(self, patient_id: str, starts_at_utc: str, minutes: int, note: str = "",
                        plan_id: Optional[int] = None) -> Appointment:
        self._require_patient(patient_id)
        plan = self._plan_for_write(patient_id, plan_id)
        now = self._now()
        cur = self.conn.execute(
            "INSERT INTO appointments (plan_id, patient_id, starts_at, minutes, note, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)", (plan, patient_id, starts_at_utc, int(minutes), note or "", now, now))
        self.conn.commit()
        return self.appointment_get(int(cur.lastrowid))

    def appointment_get(self, appointment_id) -> Optional[Appointment]:
        row = self.conn.execute("SELECT * FROM appointments WHERE id = ?", (appointment_id,)).fetchone()
        return self._appointment(row) if row and self._vis(row["patient_id"]) else None

    def appointments(self, patient_id: str, plan_id: Optional[int] = None) -> List[Appointment]:
        if not self._vis(patient_id):
            return []
        sql, args = "SELECT * FROM appointments WHERE patient_id = ?", [patient_id]
        if plan_id is not None:
            sql += " AND plan_id = ?"
            args.append(int(plan_id))
        return [self._appointment(r) for r in self.conn.execute(sql + " ORDER BY starts_at, id", args)]

    def appointment_update(self, appointment_id: int, **fields) -> Appointment:
        """Change an appointment. A new time answers any reschedule request, so the flag clears, and so does a
        time the patient proposed (021 N2)."""
        allowed = {"starts_at", "minutes", "note", "status", "reschedule_requested", "request_note", "response_note",
                   "requested_starts_at"}
        bad = set(fields) - allowed
        if bad:
            raise ValueError(f"cannot update {bad}")
        current = self.appointment_get(appointment_id)
        if current is None:
            raise PTLogError(f"No appointment {appointment_id}")
        self._check_writable("appointments", current.id)
        if "starts_at" in fields and fields["starts_at"] != current.starts_at:
            fields.setdefault("reschedule_requested", False)
        if "reschedule_requested" in fields:
            fields["reschedule_requested"] = 1 if fields["reschedule_requested"] else 0
            if not fields["reschedule_requested"]:
                fields.setdefault("requested_starts_at", None)
        fields["updated_at"] = self._now()
        sets = ", ".join(f"{k} = ?" for k in fields)
        self.conn.execute(f"UPDATE appointments SET {sets} WHERE id = ?", (*fields.values(), current.id))
        self.conn.commit()
        return self.appointment_get(current.id)

    def clinic_setting(self, key: str, default: Optional[str] = None) -> Optional[str]:
        row = self.conn.execute("SELECT value FROM clinic_settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default

    def set_clinic_setting(self, key: str, value: str) -> None:
        self.conn.execute("INSERT INTO clinic_settings (key, value) VALUES (?, ?) "
                          "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))
        self.conn.commit()

    # attachments (feature 017); the rules live in src/portal/attachments.py

    @staticmethod
    def _attachment(row) -> Attachment:
        return Attachment(id=row["id"], patient_id=row["patient_id"], message_id=int(row["message_id"]),
                          plan_id=int(row["plan_id"]), kind=row["kind"], ext=row["ext"], mime=row["mime"],
                          bytes=int(row["bytes"]), width=int(row["width"]), height=int(row["height"]),
                          sha256=row["sha256"], created_at=row["created_at"], deleted_at=row["deleted_at"],
                          deleted_by=row["deleted_by"])

    def attachment_add(self, a: Attachment, commit: bool = True) -> Attachment:
        self.conn.execute(
            "INSERT INTO attachments (id, patient_id, message_id, plan_id, kind, ext, mime, bytes, width, height, sha256, "
            "created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (a.id, a.patient_id, a.message_id, a.plan_id, a.kind, a.ext, a.mime, a.bytes, a.width, a.height, a.sha256,
             self._now()))
        if commit:
            self.conn.commit()
        return self.attachment_get(a.id)

    def attachment_get(self, attachment_id: str) -> Optional[Attachment]:
        row = self.conn.execute("SELECT * FROM attachments WHERE id = ?", (attachment_id,)).fetchone()
        return self._attachment(row) if row and self._vis(row["patient_id"]) else None

    def attachments_for(self, message_ids: List[int]) -> Dict[int, List[Attachment]]:
        result: Dict[int, List[Attachment]] = {}
        ids = [int(i) for i in message_ids]
        for start in range(0, len(ids), 500):
            chunk = ids[start:start + 500]
            marks = ",".join("?" * len(chunk))
            for r in self.conn.execute(f"SELECT * FROM attachments WHERE message_id IN ({marks}) ORDER BY rowid", chunk):
                result.setdefault(int(r["message_id"]), []).append(self._attachment(r))
        return result

    def attachment_mark_deleted(self, attachment_id: str, by: str) -> None:
        """Deleting an upload is allowed even in an archived plan: retention and the patient's own
        right to remove what they sent outrank read-only (spec US1, scenario 2)."""
        self.conn.execute("UPDATE attachments SET deleted_at = ?, deleted_by = ? WHERE id = ? AND deleted_at IS NULL",
                          (self._now(), by, attachment_id))
        self.conn.commit()

    # messages (feature 008); the rules live in src/portal/messages.py

    @staticmethod
    def _message(row) -> Message:
        removed = row["removed_at"] is not None
        keys = row.keys()
        return Message(id=row["id"], patient_id=row["patient_id"], sender=row["sender"],
                       body="" if removed else row["body"], sent_at=row["sent_at"], read_at=row["read_at"],
                       removed=removed, warned=bool(row["warned"]),
                       media_id=(row["media_id"] if "media_id" in keys and not removed else None),
                       plan_id=(row["plan_id"] if "plan_id" in keys else None),
                       from_draft=bool(row["from_draft"]) if "from_draft" in keys else False)

    def message_event(self, patient_id: str, event: str, sender: Optional[str] = None, message_id: Optional[int] = None) -> None:
        """History of what happened in a conversation. Never the text."""
        self.conn.execute("INSERT INTO message_events (at, patient_id, event, sender, message_id) VALUES (?, ?, ?, ?, ?)",
                          (self._now(), patient_id, event, sender, message_id))

    def message_events(self, patient_id: str, limit: int = 200) -> List[dict]:
        rows = self.conn.execute(
            f"SELECT at, event, sender, message_id FROM message_events WHERE patient_id = ? ORDER BY id DESC LIMIT {int(limit)}",
            (patient_id,)).fetchall()
        return [dict(r) for r in rows]

    def conversation_enabled(self, patient_id: str) -> bool:
        row = self.conn.execute("SELECT enabled FROM conversations WHERE patient_id = ?", (patient_id,)).fetchone()
        return bool(row and row["enabled"])

    def conversation_set_enabled(self, patient_id: str, enabled: bool) -> None:
        self._require_patient(patient_id)
        self.conn.execute(
            "INSERT INTO conversations (patient_id, enabled, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(patient_id) DO UPDATE SET enabled = excluded.enabled, updated_at = excluded.updated_at",
            (patient_id, 1 if enabled else 0, self._now()))
        self.message_event(patient_id, "enabled" if enabled else "disabled")
        self.conn.commit()

    def message_add(self, patient_id: str, sender: str, body: str, warned: bool,
                    media_id: Optional[str] = None, plan_id: Optional[int] = None, commit: bool = True,
                    from_draft: bool = False) -> Message:
        """A message, optionally carrying a recording the patient sent (feature 014).

        The recording points at the message rather than the other way round, because `media.message_id`
        has existed since feature 011 and one link is better than two."""
        plan = self._plan_for_write(patient_id, plan_id)
        cur = self.conn.execute(
            "INSERT INTO messages (patient_id, sender, body, sent_at, warned, plan_id, from_draft) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (patient_id, sender, body, self._now(), 1 if warned else 0, plan, 1 if from_draft else 0))
        if media_id is not None:
            self.conn.execute("UPDATE media SET message_id = ? WHERE id = ? AND patient_id = ?",
                              (cur.lastrowid, media_id, patient_id))
        self.message_event(patient_id, "sent", sender, cur.lastrowid)
        if warned:
            self.message_event(patient_id, "sent_despite_warning", sender, cur.lastrowid)
        self.conn.execute("UPDATE conversations SET updated_at = ? WHERE patient_id = ?", (self._now(), patient_id))
        if commit:
            self.conn.commit()
        return self._message_row(int(cur.lastrowid))

    def _message_row(self, message_id: int) -> Message:
        return self._message(self.conn.execute(
            "SELECT m.*, (SELECT id FROM media WHERE message_id = m.id AND deleted_at IS NULL OR "
            "(message_id = m.id AND deleted_at IS NOT NULL)) AS media_id "
            "FROM messages m WHERE m.id = ?", (message_id,)).fetchone())

    def message_for_media(self, media_id: str) -> Optional[Message]:
        row = self.conn.execute("SELECT message_id FROM media WHERE id = ?", (media_id,)).fetchone()
        return self._message_row(int(row["message_id"])) if row and row["message_id"] else None

    def message_count_since(self, patient_id: str, sender: str, since: datetime) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM messages WHERE patient_id = ? AND sender = ? AND sent_at > ?",
                                 (patient_id, sender, since.isoformat())).fetchone()[0]

    def message_thread(self, patient_id: str, plan_id: Optional[int] = None) -> List[Message]:
        """The conversation oldest first: one plan's, or every plan's when none is named."""
        sql, args = ("SELECT m.*, (SELECT id FROM media WHERE message_id = m.id LIMIT 1) AS media_id "
                     "FROM messages m WHERE m.patient_id = ?"), [patient_id]
        if plan_id is not None:
            sql += " AND m.plan_id = ?"
            args.append(int(plan_id))
        thread = [self._message(r) for r in self.conn.execute(sql + " ORDER BY m.id", args).fetchall()]
        attached = self.attachments_for([m.id for m in thread])
        for m in thread:
            m.attachments = [] if m.removed else attached.get(m.id, [])
        return thread

    def messages_mark_read(self, patient_id: str, from_sender: str, plan_id: Optional[int] = None) -> int:
        sql, args = "UPDATE messages SET read_at = ? WHERE patient_id = ? AND sender = ? AND read_at IS NULL", \
            [self._now(), patient_id, from_sender]
        if plan_id is not None:
            sql += " AND plan_id = ?"
            args.append(int(plan_id))
        cur = self.conn.execute(sql, args)
        if cur.rowcount:
            self.message_event(patient_id, "read", "therapist" if from_sender == "patient" else "patient")
        self.conn.commit()
        return cur.rowcount

    def messages_unread(self, from_sender: str, patient_id: Optional[str] = None) -> Dict[str, int]:
        """Unread messages written by `from_sender`, per patient (removed messages do not count)."""
        sql = "SELECT patient_id, COUNT(*) AS n FROM messages WHERE sender = ? AND read_at IS NULL AND removed_at IS NULL"
        args: tuple = (from_sender,)
        if patient_id is not None:
            sql, args = sql + " AND patient_id = ?", (from_sender, patient_id)
        return {r["patient_id"]: int(r["n"]) for r in self.conn.execute(sql + " GROUP BY patient_id", args)
                if self._vis(r["patient_id"])}

    def messages_unread_by_plan(self, from_sender: str, patient_id: str) -> Dict[int, int]:
        """Unread messages written by `from_sender`, per plan of one patient (they roll up to the patient)."""
        if not self._vis(patient_id):
            return {}
        return {int(r["plan_id"]): int(r["n"]) for r in self.conn.execute(
            "SELECT plan_id, COUNT(*) AS n FROM messages WHERE sender = ? AND patient_id = ? AND read_at IS NULL "
            "AND removed_at IS NULL AND plan_id IS NOT NULL GROUP BY plan_id", (from_sender, patient_id))}

    def message_remove(self, message_id: int) -> bool:
        row = self.conn.execute("SELECT patient_id, removed_at FROM messages WHERE id = ?", (message_id,)).fetchone()
        if row is None or row["removed_at"] is not None:
            return False
        self._check_writable("messages", message_id)
        self.conn.execute("UPDATE messages SET body = '', removed_at = ? WHERE id = ?", (self._now(), message_id))
        # A removed message must not still play: the recording is detached here and deleted, file and
        # all, through the media pipeline.
        self.conn.execute("UPDATE media SET message_id = NULL WHERE message_id = ?", (message_id,))
        self.message_event(row["patient_id"], "removed", "therapist", message_id)
        self.conn.commit()
        return True

    def conversation_rows(self) -> List[dict]:
        """Every non-built-in patient with messaging state and the latest message, for the inbox."""
        rows = self.conn.execute("""
            SELECT p.id AS patient_id, COALESCE(c.enabled, 0) AS enabled,
                   m.id AS last_id, m.sender AS last_sender, m.body AS last_body, m.sent_at AS last_at,
                   m.removed_at AS last_removed
            FROM patients p
            LEFT JOIN conversations c ON c.patient_id = p.id
            LEFT JOIN messages m ON m.id = (SELECT MAX(id) FROM messages WHERE patient_id = p.id)
            WHERE p.is_builtin = 0""").fetchall()
        return [dict(r) for r in rows if self._vis(r["patient_id"])]

    # patient-reported entries (feature 010); the rules live in src/ptlog/entries.py

    @staticmethod
    def _entry(row) -> Entry:
        return Entry(id=row["id"], patient_id=row["patient_id"], kind=row["kind"], recorded_at=row["recorded_at"],
                     received_at=row["received_at"], phase=row["phase"], session_id=row["session_id"],
                     score=row["score"], payload=json.loads(row["payload"]), client_id=row["client_id"],
                     warned=bool(row["warned"]), time_adjusted=bool(row["time_adjusted"]),
                     note_removed=bool(row["note_removed"]), reviewed_at=row["reviewed_at"])

    def entry_add(self, patient_id: str, kind: str, payload: Dict[str, Any], score: Optional[float], recorded_at: str,
                  client_id: str, phase: str, session_id: Optional[int], warned: bool, time_adjusted: bool) -> Entry:
        """Store an entry. Resending the same client id for the same patient returns the stored entry."""
        self._require_patient(patient_id)
        existing = self.conn.execute("SELECT * FROM entries WHERE patient_id = ? AND client_id = ?",
                                     (patient_id, client_id)).fetchone()
        if existing is not None:
            return self._entry(existing)
        plan = self._plan_for_write(patient_id)
        try:
            cur = self.conn.execute(
                "INSERT INTO entries (patient_id, kind, recorded_at, received_at, phase, session_id, score, payload, "
                "client_id, warned, time_adjusted, plan_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (patient_id, kind, recorded_at, self._now(), phase, session_id, score, json.dumps(payload),
                 client_id, 1 if warned else 0, 1 if time_adjusted else 0, plan))
            self.conn.execute("INSERT INTO portal_audit (at, patient_id, event, client, detail) VALUES (?, ?, ?, NULL, ?)",
                              (self._now(), patient_id, "entry_stored", kind))
            self.conn.commit()
        except sqlite3.IntegrityError:
            self.conn.rollback()
            raise
        return self._entry(self.conn.execute("SELECT * FROM entries WHERE id = ?", (cur.lastrowid,)).fetchone())

    def entries(self, patient_id: str, kind: Optional[str] = None, newest_first: bool = False,
                limit: Optional[int] = None) -> List[Entry]:
        sql, args = "SELECT * FROM entries WHERE patient_id = ?", [patient_id]
        if kind:
            sql += " AND kind = ?"
            args.append(kind)
        sql += " ORDER BY recorded_at " + ("DESC, id DESC" if newest_first else "ASC, id ASC")
        if limit:
            sql += f" LIMIT {int(limit)}"
        return [self._entry(r) for r in self.conn.execute(sql, args)]

    def entry_remove_note(self, entry_id: int) -> bool:
        """The therapist removes an entry's free text (for example identifying details); a marker stays."""
        row = self.conn.execute("SELECT patient_id, payload, note_removed FROM entries WHERE id = ?", (entry_id,)).fetchone()
        if row is None or row["note_removed"]:
            return False
        self._check_writable("entries", entry_id)
        payload = json.loads(row["payload"])
        if "note" in payload:
            payload["note"] = ""
        self.conn.execute("UPDATE entries SET payload = ?, note_removed = 1 WHERE id = ?", (json.dumps(payload), entry_id))
        self.portal_audit_add("entry_note_removed", row["patient_id"], None)
        return True

    def entries_all(self, kind: str) -> Dict[str, List[Entry]]:
        """Every patient's entries of one kind, oldest first, from one query (roster and queue)."""
        result: Dict[str, List[Entry]] = {}
        for r in self.conn.execute("SELECT * FROM entries WHERE kind = ? ORDER BY patient_id, recorded_at, id", (kind,)):
            if self._vis(r["patient_id"]):
                result.setdefault(r["patient_id"], []).append(self._entry(r))
        return result

    # media (feature 011); the rules live in src/portal/uploads.py

    @staticmethod
    def _media(row) -> Media:
        return Media(id=row["id"], patient_id=row["patient_id"], kind=row["kind"], ext=row["ext"], container=row["container"],
                     codec=row["codec"], bytes=row["bytes"], duration=row["duration"], width=row["width"], height=row["height"],
                     sha256=row["sha256"], caption=row["caption"], warned=bool(row["warned"]), created_at=row["created_at"],
                     reviewed_at=row["reviewed_at"], deleted_at=row["deleted_at"], deleted_by=row["deleted_by"],
                     message_id=row["message_id"], backed_up_at=row["backed_up_at"])

    def media_add(self, media: Media) -> Media:
        plan = self._plan_for_write(media.patient_id)
        self.conn.execute(
            "INSERT INTO media (id, patient_id, kind, ext, container, codec, bytes, duration, width, height, sha256, caption, "
            "warned, created_at, message_id, plan_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (media.id, media.patient_id, media.kind, media.ext, media.container, media.codec, media.bytes, media.duration,
             media.width, media.height, media.sha256, media.caption, 1 if media.warned else 0, self._now(), media.message_id,
             plan))
        self.conn.commit()
        return self.media_get(media.id)

    def _check_media_writable(self, media_id: str) -> None:
        row = self.conn.execute("SELECT p.status FROM media m JOIN plans_of_care p ON p.id = m.plan_id WHERE m.id = ?",
                                (media_id,)).fetchone()
        if row and row["status"] == "archived":
            raise PlanArchived()

    def media_get(self, media_id: str) -> Optional[Media]:
        row = self.conn.execute("SELECT * FROM media WHERE id = ?", (media_id,)).fetchone()
        return self._media(row) if row and self._vis(row["patient_id"]) else None

    def media_list(self, patient_id: Optional[str] = None, kind: Optional[str] = None, live_only: bool = False) -> List[Media]:
        sql, args = "SELECT * FROM media WHERE 1=1", []
        if patient_id is not None:
            sql += " AND patient_id = ?"; args.append(patient_id)
        if kind is not None:
            sql += " AND kind = ?"; args.append(kind)
        if live_only:
            sql += " AND deleted_at IS NULL"
        return [self._media(r) for r in self.conn.execute(sql + " ORDER BY created_at DESC, id DESC", args)
                if self._vis(r["patient_id"])]

    def media_update(self, media_id: str, **fields) -> None:
        allowed = {"reviewed_at", "deleted_at", "deleted_by", "caption", "warned", "backed_up_at", "message_id"}
        bad = set(fields) - allowed
        if bad:
            raise ValueError(f"cannot update {bad}")
        if set(fields) & {"reviewed_at", "caption", "warned"}:         # deleting stays allowed (retention, the patient)
            row = self.conn.execute("SELECT rowid FROM media WHERE id = ?", (media_id,)).fetchone()
            if row is not None:
                self._check_media_writable(media_id)
        sets = ", ".join(f"{k} = ?" for k in fields)
        self.conn.execute(f"UPDATE media SET {sets} WHERE id = ?", (*fields.values(), media_id))
        self.conn.commit()

    # writing out a voice note (feature 014): a queue in the record, worked one job at a time

    def transcription_queue(self, media_id: str) -> Transcription:
        """Queue a recording to be written out, or return the job it already has."""
        existing = self.transcription_for(media_id)
        if existing is not None:
            return existing
        if self.media_get(media_id) is None:
            raise PTLogError(f"No recording '{media_id}' to write out")
        self.conn.execute("INSERT INTO transcriptions (media_id, state, queued_at) VALUES (?, 'queued', ?)",
                          (media_id, self._now()))
        self.conn.commit()
        return self.transcription_for(media_id)

    def transcriptions_waiting(self, limit: int = 20) -> List[Transcription]:
        rows = self.conn.execute("SELECT * FROM transcriptions WHERE state = 'queued' ORDER BY id LIMIT ?",
                                 (int(limit),)).fetchall()
        return [self._transcription(r) for r in rows]

    def transcription_start(self, job_id: int, model: str) -> Transcription:
        self.conn.execute("UPDATE transcriptions SET state = 'running', attempts = attempts + 1, model = ?, "
                          "started_at = ?, reason = NULL WHERE id = ?", (model, self._now(), int(job_id)))
        self.conn.commit()
        return self._transcription_row(job_id)

    def transcription_finish(self, job_id: int, text: str, warned: bool, seconds: float) -> Transcription:
        self.conn.execute("UPDATE transcriptions SET state = 'done', text = ?, warned = ?, seconds = ?, "
                          "finished_at = ? WHERE id = ?",
                          (text, 1 if warned else 0, float(seconds), self._now(), int(job_id)))
        self.conn.commit()
        return self._transcription_row(job_id)

    def transcription_fail(self, job_id: int, reason: str) -> Transcription:
        self.conn.execute("UPDATE transcriptions SET state = 'failed', reason = ?, finished_at = ? WHERE id = ?",
                          (reason, self._now(), int(job_id)))
        self.conn.commit()
        return self._transcription_row(job_id)

    def transcription_for(self, media_id: str) -> Optional[Transcription]:
        row = self.conn.execute("SELECT * FROM transcriptions WHERE media_id = ?", (media_id,)).fetchone()
        return self._transcription(row) if row else None

    def transcription_remove_text(self, job_id: int) -> bool:
        """The therapist takes the text out; the row stays as a marker, and the audio is untouched."""
        row = self.conn.execute("SELECT removed_at FROM transcriptions WHERE id = ?", (int(job_id),)).fetchone()
        if row is None or row["removed_at"] is not None:
            return False
        self.conn.execute("UPDATE transcriptions SET text = '', removed_at = ? WHERE id = ?",
                          (self._now(), int(job_id)))
        self.conn.commit()
        return True

    def transcription_requeue(self, job_id: int) -> None:
        """Put a failed job back in the queue; its attempt count is kept, so it cannot spin for ever."""
        self.conn.execute("UPDATE transcriptions SET state = 'queued', reason = NULL, finished_at = NULL "
                          "WHERE id = ? AND state = 'failed'", (int(job_id),))
        self.conn.commit()

    def transcription_drop(self, media_id: str) -> bool:
        """Remove the transcript of a recording that has been deleted: what was said must not outlive
        the recording of it. The media row itself stays as the marker in the conversation."""
        cur = self.conn.execute("DELETE FROM transcriptions WHERE media_id = ?", (media_id,))
        self.conn.commit()
        return cur.rowcount > 0

    def transcription(self, job_id: int) -> Transcription:
        """One job by its id."""
        return self._transcription_row(job_id)

    def _transcription_row(self, job_id: int) -> Transcription:
        return self._transcription(self.conn.execute(
            "SELECT * FROM transcriptions WHERE id = ?", (int(job_id),)).fetchone())

    @staticmethod
    def _transcription(row) -> Transcription:
        return Transcription(id=int(row["id"]), media_id=row["media_id"], state=row["state"],
                             attempts=int(row["attempts"]), model=row["model"], text=row["text"],
                             warned=bool(row["warned"]), removed=row["removed_at"] is not None,
                             reason=row["reason"], seconds=row["seconds"], queued_at=row["queued_at"],
                             started_at=row["started_at"], finished_at=row["finished_at"])

    def media_count_since(self, patient_id: str, kind: str, since: datetime) -> tuple:
        row = self.conn.execute("SELECT COUNT(*), COALESCE(SUM(bytes), 0) FROM media WHERE patient_id = ? AND kind = ? AND created_at > ?",
                                (patient_id, kind, since.isoformat())).fetchone()
        return int(row[0]), int(row[1])

    def upload_add(self, upload_id: str, patient_id: str, kind: str, total_bytes: int, chunk_bytes: int, sha256: str,
                   expires_at: datetime) -> None:
        self.conn.execute("INSERT INTO media_uploads (id, patient_id, kind, total_bytes, chunk_bytes, sha256, started_at, expires_at) "
                          "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                          (upload_id, patient_id, kind, total_bytes, chunk_bytes, sha256, self._now(), expires_at.isoformat()))
        self.conn.commit()

    def upload_get(self, upload_id: str) -> Optional[dict]:
        row = self.conn.execute("SELECT * FROM media_uploads WHERE id = ?", (upload_id,)).fetchone()
        return dict(row) if row else None

    def uploads_open(self, patient_id: Optional[str] = None) -> List[dict]:
        if patient_id is None:
            return [dict(r) for r in self.conn.execute("SELECT * FROM media_uploads")]
        return [dict(r) for r in self.conn.execute("SELECT * FROM media_uploads WHERE patient_id = ?", (patient_id,))]

    def upload_delete(self, upload_id: str) -> None:
        self.conn.execute("DELETE FROM media_uploads WHERE id = ?", (upload_id,))
        self.conn.commit()

    # exercise logged without the camera, and per-patient settings (feature 012)

    def set_reported(self, set_id: int, reps: int, sets: int = 1, effort: Optional[int] = None) -> None:
        """What the patient said they did, on a set that has no measured reps."""
        self.conn.execute("UPDATE exercise_sets SET reported_reps = ?, reported_sets = ?, effort = ? WHERE id = ?",
                          (int(reps), int(sets), int(effort) if effort is not None else None, set_id))
        self.conn.commit()

    # questionnaires assigned to a patient (feature 013)

    def assign_instrument(self, patient_id: str, instrument_key: str, interval: str,
                          start: Optional[date] = None) -> InstrumentAssignment:
        """Assign a questionnaire, ending any live assignment of the same instrument for this patient.

        The instrument key is not checked against the installed definitions here: the record outlives
        any one configuration, and a definition may be added back. The therapist's page offers only
        instruments that are installed, and a stored answer carries its own scoring snapshot."""
        self._require_patient(patient_id)
        key = str(instrument_key or "").strip()
        if not key:
            raise AssignmentValidationError("Choose a questionnaire to assign")
        from .questionnaires import INTERVAL_KEYS
        if interval not in INTERVAL_KEYS:
            raise AssignmentValidationError(f"How often must be one of: {', '.join(INTERVAL_KEYS)}")
        plan = self._plan_for_write(patient_id)
        now = self._now()
        start_date = (start or date.fromisoformat(now[:10])).isoformat()
        self.conn.execute(
            "UPDATE instrument_assignments SET ended_at = ? WHERE patient_id = ? AND instrument_key = ? "
            "AND ended_at IS NULL", (now, patient_id, key))
        cur = self.conn.execute(
            "INSERT INTO instrument_assignments (patient_id, instrument_key, interval, start_date, created_at, plan_id) "
            "VALUES (?, ?, ?, ?, ?, ?)", (patient_id, key, interval, start_date, now, plan))
        self.conn.commit()
        return self._assignment_row(int(cur.lastrowid))

    def assignments(self, patient_id: str, include_ended: bool = False) -> List[InstrumentAssignment]:
        sql = "SELECT * FROM instrument_assignments WHERE patient_id = ?"
        if not include_ended:
            sql += " AND ended_at IS NULL"
        return [self._to_assignment(r) for r in self.conn.execute(sql + " ORDER BY id", (patient_id,))]

    def instrument_assignment(self, patient_id: str, instrument_key: str) -> Optional[InstrumentAssignment]:
        row = self.conn.execute(
            "SELECT * FROM instrument_assignments WHERE patient_id = ? AND instrument_key = ? AND ended_at IS NULL",
            (patient_id, instrument_key)).fetchone()
        return self._to_assignment(row) if row else None

    def end_assignment(self, assignment_id: int) -> None:
        self._check_writable("instrument_assignments", int(assignment_id))
        self.conn.execute("UPDATE instrument_assignments SET ended_at = ? WHERE id = ? AND ended_at IS NULL",
                          (self._now(), int(assignment_id)))
        self.conn.commit()

    def all_live_assignments(self) -> List[InstrumentAssignment]:
        return [self._to_assignment(r) for r in self.conn.execute(
            "SELECT * FROM instrument_assignments WHERE ended_at IS NULL ORDER BY patient_id, id")]

    def last_questionnaire_at(self, patient_id: str, instrument_key: str) -> Optional[str]:
        """When this patient last answered this questionnaire (the recorded time, not the received one)."""
        row = self.conn.execute(
            "SELECT MAX(recorded_at) FROM entries WHERE patient_id = ? AND kind = 'questionnaire' "
            "AND json_extract(payload, '$.instrument') = ?", (patient_id, instrument_key)).fetchone()
        return row[0] if row and row[0] else None

    def _assignment_row(self, assignment_id: int) -> InstrumentAssignment:
        return self._to_assignment(self.conn.execute(
            "SELECT * FROM instrument_assignments WHERE id = ?", (assignment_id,)).fetchone())

    @staticmethod
    def _to_assignment(row) -> InstrumentAssignment:
        return InstrumentAssignment(id=int(row["id"]), patient_id=row["patient_id"],
                                    instrument_key=row["instrument_key"], interval=row["interval"],
                                    start_date=row["start_date"], created_at=row["created_at"],
                                    ended_at=row["ended_at"])

    def add_diary_session(self, patient_id: str, info: ExerciseSetInfo, reps: int, sets: int,
                          effort: Optional[int], done_at: str, extras: Optional[dict] = None) -> Session:
        """Exercise the patient says they did without the camera: one completed session at the time
        they give, carrying reported reps instead of measured ones.

        Nothing here is measured, so the session keeps no average range of motion or form and no
        duration (the spec does not ask the patient how long it took)."""
        session_id = self.start_session(patient_id, "diary", "self-reported", extras)
        set_id = self.open_set(session_id, info)
        self.set_reported(set_id, reps, sets, effort)
        total, _, _ = self._compute_summary(session_id)
        self.conn.execute("UPDATE exercise_sets SET start_time = ?, end_time = ? WHERE id = ?", (done_at, done_at, set_id))
        self.conn.execute(
            "UPDATE sessions SET start_time = ?, end_time = ?, status = 'completed', total_reps = ?, "
            "avg_form_score = NULL, avg_rom = NULL, duration_seconds = NULL WHERE id = ?",
            (done_at, done_at, total, session_id))
        self.conn.commit()
        return self.load_session(session_id)

    def _settings(self, patient_id: str) -> dict:
        row = self.conn.execute("SELECT diary_enabled, medications, prefs FROM patient_settings WHERE patient_id = ?",
                                (patient_id,)).fetchone()
        return {"diary_enabled": bool(row["diary_enabled"]), "medications": json.loads(row["medications"]),
                "prefs": json.loads(row["prefs"])} if row else {"diary_enabled": True, "medications": [], "prefs": {}}

    def _save_settings(self, patient_id: str, **fields) -> None:
        self._require_patient(patient_id)
        current = self._settings(patient_id)
        current.update(fields)
        self.conn.execute(
            "INSERT INTO patient_settings (patient_id, diary_enabled, medications, prefs, updated_at) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(patient_id) DO UPDATE SET diary_enabled = excluded.diary_enabled, "
            "medications = excluded.medications, prefs = excluded.prefs, updated_at = excluded.updated_at",
            (patient_id, 1 if current["diary_enabled"] else 0, json.dumps(current["medications"]),
             json.dumps(current["prefs"], sort_keys=True), self._now()))
        self.conn.commit()

    def patient_prefs(self, patient_id: str) -> dict:
        """A patient's accessibility settings (feature 016), with or without a password account."""
        return dict(self._settings(patient_id)["prefs"])

    def set_patient_prefs(self, patient_id: str, prefs: dict) -> None:
        self._save_settings(patient_id, prefs=dict(prefs))

    def diary_enabled(self, patient_id: str) -> bool:
        return self._settings(patient_id)["diary_enabled"]

    def set_diary_enabled(self, patient_id: str, enabled: bool) -> None:
        self._save_settings(patient_id, diary_enabled=bool(enabled))

    def medication_list(self, patient_id: str) -> List[str]:
        return list(self._settings(patient_id)["medications"])

    def set_medication_list(self, patient_id: str, names: List[str]) -> List[str]:
        cleaned = [str(n).strip()[:60] for n in names if str(n).strip()][:20]
        self._save_settings(patient_id, medications=cleaned)
        return cleaned

    def latest_review(self, patient_id: str) -> Optional[Review]:
        row = self.conn.execute(
            """
            SELECT r.* FROM reviews r JOIN sessions s ON s.id = r.session_id
            WHERE s.patient_id = ? ORDER BY s.start_time DESC, s.id DESC LIMIT 1
            """, (patient_id,)).fetchone()
        return Review(row["session_id"], row["reviewed_at"], row["notes"], row["next_step"]) if row else None

    # the AI assistant (feature 018); the rules live in src/assist/

    def assist_switches(self, patient_id: str) -> Dict[str, bool]:
        row = self.conn.execute("SELECT summaries, coach FROM assist_switches WHERE patient_id = ?", (patient_id,)).fetchone()
        return {"summaries": bool(row and row["summaries"]), "coach": bool(row and row["coach"])}

    def assist_set_switch(self, patient_id: str, which: str, on: bool, account_id: Optional[int] = None) -> None:
        if which not in ("summaries", "coach"):
            raise ValueError(f"Unknown assistant switch: {which}")
        self._require_patient(patient_id)
        self.conn.execute("INSERT OR IGNORE INTO assist_switches (patient_id) VALUES (?)", (patient_id,))
        self.conn.execute(f"UPDATE assist_switches SET {which} = ?, {which}_at = ?, updated_by = ? WHERE patient_id = ?",
                          (1 if on else 0, self._now() if on else None, account_id, patient_id))
        self.conn.commit()

    def assist_switched_on_at(self, patient_id: str, which: str) -> Optional[str]:
        if which not in ("summaries", "coach"):
            raise ValueError(f"Unknown assistant switch: {which}")
        row = self.conn.execute(f"SELECT {which}_at FROM assist_switches WHERE patient_id = ?", (patient_id,)).fetchone()
        return row[0] if row else None

    def assist_call_add(self, patient_id: str, account_id: Optional[int], purpose: str, model: str,
                        input_tokens: int, output_tokens: int, outcome: str) -> None:
        """One call to the AI processor: its size and purpose, never its content (constitution III)."""
        self.conn.execute("INSERT INTO assist_calls (at, patient_id, account_id, purpose, model, input_tokens, "
                          "output_tokens, outcome) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                          (self._now(), patient_id, account_id, purpose, model, int(input_tokens or 0),
                           int(output_tokens or 0), outcome))
        self.conn.commit()

    def assist_calls_on(self, day: str, account_id: Optional[int]) -> int:
        """Therapist calls made on one day (YYYY-MM-DD) by one account; `None` is the account-less private machine.
        The patient coach has its own per-patient cap (`coach_questions_on`), so its calls are not counted here."""
        sql = "SELECT COUNT(*) FROM assist_calls WHERE substr(at, 1, 10) = ? AND purpose != 'coach' AND account_id " + \
              ("IS NULL" if account_id is None else "= ?")
        args = (day,) if account_id is None else (day, int(account_id))
        return self.conn.execute(sql, args).fetchone()[0]

    def therapist_note_add(self, patient_id: str, body: str, ai_drafted: bool, edited: bool,
                           account_id: Optional[int], plan_id: Optional[int] = None) -> dict:
        self._require_patient(patient_id)
        cur = self.conn.execute(
            "INSERT INTO therapist_notes (patient_id, plan_id, body, ai_drafted, edited, account_id, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (patient_id, plan_id, body, 1 if ai_drafted else 0, 1 if edited else 0, account_id, self._now()))
        self.conn.commit()
        return self._note(self.conn.execute("SELECT * FROM therapist_notes WHERE id = ?", (cur.lastrowid,)).fetchone())

    @staticmethod
    def _note(row) -> dict:
        return {"id": row["id"], "patient_id": row["patient_id"], "plan_id": row["plan_id"], "body": row["body"],
                "ai_drafted": bool(row["ai_drafted"]), "edited": bool(row["edited"]), "created_at": row["created_at"],
                "account_id": row["account_id"]}

    def therapist_notes(self, patient_id: str) -> List[dict]:
        if not self._vis(patient_id):
            return []
        return [self._note(r) for r in self.conn.execute(
            "SELECT * FROM therapist_notes WHERE patient_id = ? ORDER BY id DESC", (patient_id,))]

    # ---------------------------------------------------------------- the exercise coach (feature 018, slice B)

    def coach_turn_add(self, patient_id: str, question: str, kind: str, answer: Optional[str] = None,
                       exercise: Optional[str] = None, called: bool = False, plan_id: Optional[int] = None) -> dict:
        """One question to the coach and what the patient was shown. Kept on the host so the therapist can read it."""
        self._require_patient(patient_id)
        cur = self.conn.execute(
            "INSERT INTO coach_turns (patient_id, plan_id, asked_at, question, kind, answer, exercise, called) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (patient_id, plan_id, self._now(), question, kind, answer, exercise, 1 if called else 0))
        self.conn.commit()
        return dict(self.conn.execute("SELECT * FROM coach_turns WHERE id = ?", (cur.lastrowid,)).fetchone())

    def coach_turns(self, patient_id: str, day: Optional[str] = None) -> List[dict]:
        """A patient's coach turns, oldest first; one day's (YYYY-MM-DD) when `day` is given."""
        if not self._vis(patient_id):
            return []
        sql, args = "SELECT * FROM coach_turns WHERE patient_id = ?", [patient_id]
        if day is not None:
            sql, args = sql + " AND substr(asked_at, 1, 10) = ?", args + [day]
        return [dict(r) for r in self.conn.execute(sql + " ORDER BY asked_at, id", args)]

    def coach_questions_on(self, patient_id: str, day: str) -> int:
        """Questions that reached the AI processor on one day, for the coach's daily cap."""
        return self.conn.execute("SELECT COUNT(*) FROM coach_turns WHERE patient_id = ? AND called = 1 AND "
                                 "substr(asked_at, 1, 10) = ?", (patient_id, day)).fetchone()[0]

    def message_mark_handled(self, message_id: int, how: str, account_id: Optional[int]) -> None:
        self.conn.execute("INSERT OR REPLACE INTO message_handled (message_id, how, account_id, at) VALUES (?, ?, ?, ?)",
                          (int(message_id), how, account_id, self._now()))
        self.conn.commit()

    def messages_handled(self, message_ids: List[int]) -> set:
        if not message_ids:
            return set()
        marks = ",".join("?" * len(message_ids))
        return {r[0] for r in self.conn.execute(
            f"SELECT message_id FROM message_handled WHERE message_id IN ({marks})", [int(i) for i in message_ids])}


def this_host() -> str:
    """This machine or hosted instance, as a session's recorder names it (feature 020)."""
    import socket
    return socket.gethostname()


def _owner_alive(source_extras: Optional[str], now: Optional[str] = None) -> bool:
    """True while the session is still being recorded. A session recorded on another host is alive while its lease
    runs (feature 020: hosted instances can't see each other's processes). On this host the recording process
    must also exist, so a crash here is recovered at once. Older sessions without a lease keep the process rule."""
    try:
        extras = json.loads(source_extras) if source_extras else {}
    except (TypeError, ValueError):
        return False
    host, lease = extras.get("host"), extras.get("lease_until")
    if host and lease and host != this_host():
        return now is not None and _ts_key(lease) > _ts_key(now)
    try:
        pid = int(extras.get("pid"))
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _ts_key(ts: Optional[str]):
    """Sort key for ISO timestamps that may or may not carry microseconds."""
    if not ts:
        return datetime.min
    try:
        return datetime.fromisoformat(ts)
    except ValueError:
        return datetime.min
