# Feature Specification: Clinic-Ready Sign-In and Audit

**Feature Branch**: `024-clinic-security`

**Created**: 2026-12-31

**Status**: Approved 2026-12-31. The owner approved the scope and the defaults in the plan of that day: sign-in
limits, a 30-minute idle limit for staff with 8 hours at most, a record of who opened what that outlives the
patient, archive in place of delete with a separate admin-only erase and no automatic erase, and two-step sign-in
as a clinic setting that is off in the demo. Decisions this spec adds on top are listed under Decisions, each with
the default it ships with. Depends on 016 (accounts and roles), 019 (the clinic app) and 020 (the hosted demo).

**Input**: The owner wants to sell Limber to a physical therapy clinic. A buyer's first questions are about access:
who can sign in, what happens when a laptop is left open, who looked at a record, and what "delete" does. Today:

- **One person can stop every sign-in.** Thirty failed sign-ins in a minute, from anywhere, make everyone wait
  (`src/portal/access.py`, `GLOBAL_PER_MINUTE`). Each failed password attempt counts twice, so fifteen are enough.
- **One person can lock a colleague out.** Five wrong passwords for a username lock that username for every
  device, for a time that doubles with each further failure.
- **Staff stay signed in for 8 hours** whether or not anyone is at the computer. Patients get 30 minutes.
- **Nothing records which staff member opened a record.**
- **Deleting a patient deletes their access history with them**, and nothing can be restored.
- **A password is the only thing between the internet and the caseload.**

This feature fixes those six. It is not a compliance sign-off: Limber stays limited to demo and consented study
use until the review Principle III asks for has been done (see Out of Scope).

## Constitution Check (v1.5.2)

| Rule | This feature |
|------|--------------|
| I. Engine is a dependency | The engine is not touched. |
| II. One canonical record | One upgrade, v20, carries every schema change here, so the hosted demo is reset once. `SessionStore` stays the only writer. A test upgrades a v19 record and compares every table's row count. |
| III. Privacy | Nothing new crosses the network. The record of who opened what holds an account number, a patient code, an area and a time: no clinical content. Erase removes the clinical data and keeps only that trail. The two-step secret is stored encrypted with a key that is not in the database. |
| IV. Test-first | Each story starts with a failing test, named in its Independent Test. |
| V. Simplicity | One new dependency, `segno` (a pure-Python QR code writer, BSD licence), so a phone can scan the two-step key; typing a 32-character key by hand is where people give up. `cryptography`, already used for backups, is added to the hosted list for the two-step secret. One-time codes (RFC 6238) use only the standard library. |
| Logic in `src/` | The limits, the idle rule, the access record, archive and erase, and the two-step rules live in `src/portal/` and `src/ptlog/`; `interfaces/` only calls them. |

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Nobody Can Lock the Clinic Out (Priority: P1)

Someone sends hundreds of wrong passwords for the username `therapist`. The therapist, on the clinic laptop they
always use, signs in as normal. A colleague who mistypes their own password five times waits a minute; nobody
else waits at all.

**Independent Test**: 100 failed sign-ins for one username from one address, then a correct sign-in for that
username from another address and for another username from the first address: both succeed.

**Acceptance Scenarios**:
1. **Given** five wrong passwords for a username from one address, **When** a sixth attempt comes from that
   address for that username, **Then** it waits one minute, doubling with each further failure (as today).
2. **Given** that lock, **When** someone signs in to a different account from the same address, or to the same
   account from another address, **Then** they are not held back.
3. **Given** failures for one username from many addresses (20 in 15 minutes), or 30 failures from one address
   whatever the username, **When** a device that account has never signed in from tries, **Then** it waits; a
   device the account has signed in from before does not. That device is held back only by its own wrong
   passwords for that username.
4. **Given** any number of failed password sign-ins, **Then** nobody else's sign-in is paused. The pause for
   everyone remains only for access-code guessing, and only holds back access-code sign-ins.

### User Story 2 - A Laptop Left Open Signs Itself Out (Priority: P1)

A therapist walks away from the clinic app. Thirty minutes later the next click goes to the sign-in page, which
says why, and after signing in they are back where they were.

**Independent Test**: With a clock the test controls, a staff sign-in is valid at 29 minutes without activity and
refused at 31; the page's own once-a-minute check does not count as activity; 8 hours ends it whatever happens.

**Acceptance Scenarios**:
1. **Given** 30 minutes with no page opened and nothing saved, **When** the person clicks anything, **Then** they
   are asked to sign in again, told "You were signed out after 30 minutes without activity", and returned to the
   page they were on.
2. **Given** an open page that checks the Needs-you count every minute, **Then** that check does not keep the
   sign-in alive.
3. **Given** a live session being recorded, **Then** it counts as activity for as long as it runs.
4. **Given** 8 hours since signing in, **Then** the sign-in ends even if the person is active.

### User Story 3 - Who Opened This Record (Priority: P1)

An admin is asked who looked at P-021's record last month. People → History answers: each time a staff member
opened or changed that patient's record, with the time, the person and the area.

**Independent Test**: Every clinic route is listed in one table as about one patient, about the caseload, or
neither. A test fails when a route is missing from the table, and proves that every one-patient route writes a
row naming the account and the patient.

**Acceptance Scenarios**:
1. **Given** a therapist opens a patient's Overview, a session log, a file or an export, or saves a change,
   **Then** one row records the time, the account, the patient, the area and whether it was a view, a change, an
   export or a live session.
2. **Given** a page that lists the caseload (Dashboard, Patients, Inbox, Schedule, Tracker, Review, Sessions),
   **Then** one row records that the person opened that list, with no patient.
3. **Given** the patient is later archived or erased, **Then** the rows are still there.
4. **Given** a therapist on a patient's Details tab, **Then** they see who has opened that record. An admin sees
   every patient's rows in People → History, by patient code only.
5. **Given** anyone, **Then** nothing in the app can change or remove a row.

### User Story 4 - Archive First, Erase on Purpose (Priority: P1)

A therapist deletes a patient by mistake. An admin restores them with everything intact. Later the clinic's
retention period ends for another patient, and an admin erases their clinical data for good; the record of who
opened it stays.

**Independent Test**: After an archive, every list, page, count, export and AI request behaves as if the patient
were gone, and a restore brings back every row. After an erase, no table except the audit tables holds a row for
that patient (checked against the schema itself, so a table added later is caught), and the audit rows remain.

**Acceptance Scenarios**:
1. **Given** a therapist confirms "Archive" by typing the patient code, **Then** the patient disappears from every
   list, page and count; their access code and sign-ins end; nothing is removed from the record.
2. **Given** an admin opens People → Archived, **Then** they see each archived patient's code, when and by whom,
   with Restore and Erase. Restore returns the patient to the same therapist; the patient needs a new access code.
3. **Given** an admin confirms "Erase" by typing the code, **Then** the sessions, entries, messages, files, plans,
   programs, exports and the patient's own account are removed for good. The code itself stays, so it is never
   given to someone else.
4. **Given** an erased patient, **Then** their access history, the record of who opened their record, the AI call
   log (sizes, never content) and the account history are still there, with a row saying who erased them and when.
5. **Given** no action by an admin, **Then** nothing is ever erased automatically.

### User Story 5 - A Second Step at Sign-In (Priority: P2)

A therapist turns on two-step sign-in in My settings: they scan a code with an authenticator app, type the six
digits it shows, and save ten recovery codes. From then on signing in asks for the password and then the six
digits. An admin can require it for all staff.

**Independent Test**: The codes match RFC 6238's published test values. With two-step on, a correct password alone
opens nothing; a correct code does; the same code a second time does not; a recovery code works once.

**Acceptance Scenarios**:
1. **Given** a staff member in My settings, **When** they turn two-step on, **Then** they see a QR code and the key,
   confirm with a code from their app, and are shown ten one-time recovery codes once.
2. **Given** two-step is on for an account, **When** they enter the right password (at the clinic sign-in page or
   the front page's Therapist door), **Then** they reach only the code page until they enter a valid code.
3. **Given** five wrong codes, **Then** the code step waits as a wrong password does. A code already used is refused.
   **Given** twenty wrong codes in a row for one account, **Then** six-digit codes are refused for it until a
   recovery code signs in or two-step is reset.
4. **Given** the clinic setting "Require two-step sign-in for staff" is on, **When** a staff member without it
   signs in, **Then** they are taken to set it up before anything else.
5. **Given** a lost phone, **Then** a recovery code signs them in once; an admin can reset another person's
   two-step in People, never their own; the installation's owner can reset their own from the command line on
   the clinic computer. Every reset is recorded.

## Requirements *(mandatory)*

**Sign-in limits (Story 1)**
- **FR-001**: A failed password sign-in is counted under three keys: address and username together (5 in 15
  minutes), the address alone (30 in 15 minutes), and the username alone (20 in 15 minutes). Reaching a limit
  holds that key for one minute, doubling with each further failure.
- **FR-002**: The address-alone and username-alone holds apply only to devices that account has not signed in
  from; such a device keeps the address-and-username limit. A successful sign-in leaves a "known device" cookie
  for that account: signed with the server key, 90 days, `HttpOnly`, holding up to eight account numbers and
  nothing else. A forged, altered or expired cookie counts as none, and the cookie opens nothing by itself.
  A correct sign-in clears the address-and-username count; the other two run out with time.
- **FR-003**: The pause for everyone (30 failures in a minute) counts failed access-code sign-ins only and holds
  back access-code sign-ins only. The access-code door keeps its own limit per address (5 in 15 minutes), apart
  from the password limits: wrong passwords from an address do not hold back access codes from it, or the
  reverse.
- **FR-004**: These rules are the same in one process and on the hosted demo, where the counts live in the record.

**Idle sign-out (Story 2)**
- **FR-005**: A staff sign-in ends after 30 minutes without activity and 8 hours after it began. Activity is any
  page or action except the page's own background check of the Needs-you count. The time of last activity is
  saved at most once a minute.
- **FR-006**: A sign-in ended for being idle is recorded in the sign-in history and explained on the sign-in page.

**Who opened what (Story 3)**
- **FR-007**: `record_views` holds the time, the staff account, the patient code (empty for a caseload list), the
  area, and how: view, change, export or live. No clinical content. No foreign keys: a row outlives the account
  and the patient.
- **FR-008**: The row is written by the clinic app's one route wrapper, from a table that classifies every route.
  A route missing from the table fails a test, and so cannot ship.
- **FR-009**: Rows are shown to admins in People → History (a "Record access" filter) and to the patient's
  therapist on the patient's Details tab. No route changes or deletes a row.

**Archive and erase (Story 4)**
- **FR-010**: Archive sets `archived_at` and who did it. The store's one visibility check hides an archived
  patient from every read, whoever asks. The patient's access code is revoked and their sign-ins ended.
- **FR-011**: Restore (admin) clears the archive. The caseload assignment was never removed.
- **FR-012**: Erase (admin) removes every row that belongs to the patient in every table except the audit tables
  (`portal_audit`, `record_views`, `assist_calls`, `account_audit`, `admin_audit`), removes their files and
  export files, and leaves the patient row as a marker with `erased_at` and no label or notes. It finds the
  tables from the schema, not from a list.
- **FR-013**: Archive, restore and erase are each recorded in the account history with who did it. The command
  line's `patients delete` archives; `patients restore` and `patients erase` are added.
- **FR-014**: Nothing erases on a schedule.

**Two-step sign-in (Story 5)**
- **FR-015**: One-time codes follow RFC 6238: SHA-1, 30-second steps, 6 digits, the step before and after
  accepted, and a step never accepted twice for one account, even by two requests at once. Wrong codes wait as
  wrong passwords do, and twenty in a row switch six-digit codes off for the account until a recovery code signs
  in or two-step is reset: the waits alone would leave someone who holds the password about eight guesses every
  fifteen minutes for as long as they liked. An attempt is counted before it is looked at, so requests sent
  together cannot try more than the cap. Digits typed on any keyboard are read as 0 to 9.
- **FR-016**: The key is stored encrypted (Fernet, with a key derived from the server key, which is kept outside
  the database). Recovery codes are stored as hashes and each works once. A key that is still being set up is
  kept with the sign-in that began it and is good for fifteen minutes: a key shown in another sign-in, or left
  on a screen, can never be the one that is confirmed. Turning two-step on ends the account's other sign-ins.
- **FR-017**: After the password, an account with two-step on holds only a five-minute "second step" sign-in that
  opens nothing but the code page. The Therapist door's pass leads there too.
- **FR-018**: "Require two-step sign-in for staff" is a clinic setting an admin changes, off by default and off in
  the demo. A staff member may turn two-step on for themselves whatever the setting says. While it is required,
  a staff member who has not set it up reaches the set-up page and nothing else of the clinic's: no other page,
  no count of patients waiting, no live session. It protects an account from the moment that account sets it
  up, so an admin should check in People that everyone has. Two-step is switched off on the shared public
  demo (a hosted record of simulated data): its staff passwords are published, so any visitor could turn it on
  for an account and shut everyone else out.
- **FR-019**: Turning two-step on or off, new recovery codes, a reset by an admin or from the command line, a
  failed code, and six-digit codes being switched off are recorded. An admin cannot reset their own two-step
  from People: turning it off for oneself takes a code. Two-step is for staff accounts only.

**One upgrade**
- **FR-020**: Schema v20 holds all of it: the staff sign-in table rebuilt with `last_seen_at` and the
  `second_step` kind (everyone is signed out once by the upgrade); `record_views`; `archived_at`, `archived_by`,
  `erased_at` and `erased_by` on patients; the two-step columns on accounts and `recovery_codes`; and the two
  history tables rebuilt without their fixed list of event names, which moves into the code.
- **FR-021**: The hosted demo does not change until after the showing. It is deployed from the commit before v20
  and reset from that same commit.

## Decisions

Each ships with the default shown. They are the owner's to change.

- **D1 — The pause for everyone on access codes.** Default: kept for access-code sign-ins only, as approved. A
  note for later: an access code has 60 bits, so guessing one is out of reach even without the pause, and the
  pause still lets anyone hold back access-code sign-ins for a minute at a time. Removing it is a one-line change.
- **D2 — A known-device cookie (FR-002).** Default: yes. Without it there are two choices, both worse: a
  username-wide lock that lets anyone lock a colleague out, or no username-wide limit at all.
- **D3 — The idle limit.** Default: 30 minutes, fixed. Making it a clinic setting is a small follow-up if a
  clinic asks.
- **D4 — Caseload lists in the access record (Story 3, scenario 2).** Default: one row per list opened.
- **D5 — A QR code for two-step set-up.** Default: yes, with the `segno` library.

## Success Criteria *(mandatory)*

- **SC-001**: 100 failed sign-ins for one username from one address hold back nobody else.
- **SC-002**: A staff sign-in is refused after 31 idle minutes and accepted at 29, with the background check running.
- **SC-003**: Every clinic route is classified, and every one-patient route writes an access row.
- **SC-004**: After an erase, no table outside the audit tables holds the patient's code, and the audit rows remain.
- **SC-005**: With two-step on, a correct password without a code reaches no page but the code page.
- **SC-006**: A v19 record upgrades to v20 with every row count unchanged, except the staff sign-ins it ends.

## Out of Scope

- **Real patients.** That also needs signed agreements with each hosting and AI provider, consent capture, a
  written risk analysis and the compliance review of Principle III.
- Two-step sign-in and archive for patients' own accounts; single sign-on; password reset by email (Limber holds
  no email address).
- A schedule for erasing, and exporting the access record to a file.
- More than one clinic in one installation.
