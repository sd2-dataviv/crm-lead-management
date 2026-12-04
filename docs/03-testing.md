# 3. Testing

## Automated (backend)

```bash
cd backend
.venv/Scripts/python -m pytest -q      # Windows; .venv/bin/python on macOS/Linux
```

93 tests, about six seconds. They pass on both SQLite and PostgreSQL 16. For Postgres, set
`TEST_DATABASE_URL` to a throwaway database such as `crm_test`.

- The suite builds its database **through the real Alembic migrations**, not `create_all`.
  `test_models_and_migrations_agree` fails if a model changes without a matching migration.
- WorkflowHub's auth service is replaced by a fake that knows three tokens: one admin and two users. The
  suite therefore needs no network, and it counts how often the "real" service would have been called.

| Area | What is covered | Requirements |
|---|---|---|
| Create | defaults, normalisation (trim, lower-case email, strip `@`), 7 validation failures each naming the field | FR-1 |
| Duplicates | 409 with the existing id, `allow_duplicate`, handle scoped per platform, case-insensitive | FR-2 |
| List | every filter, search across 6 fields, wildcard escaping, sorting, paging, blank due dates sorted last, bad parameters → 422 | FR-3, NFR-2 |
| Edit | partial update, nulls clear only nullable fields, no-op writes no timeline entry | FR-4 |
| Funnel | full walk with attribution, reason required (blank and whitespace), reopen clears judgement, skipping a stage, converted-then-lost clears `converted_at` | FR-5 |
| Timeline | logged kinds, contact kinds update `last_contacted_at`, system kinds cannot be forged | FR-6 |
| Follow-ups & summary | overdue/today/week windows, closed leads excluded, rates, values, unassigned count, empty funnel → `null` rates | FR-7, FR-9 |
| Board | column order, totals, per-column cap | FR-8 |
| Intake | creation, idempotency (including merged items), threshold vs triage label, merge within one batch, merge never reopens/overwrites, batch validation, token | FR-10, NFR-3 |
| CSV | header aliases, Indian digit grouping (`1,50,000`), per-row errors with row numbers, in-file duplicates, empty/headerless/oversize files, UTF-8 BOM and cp1252 | FR-11, NFR-2 |
| Export | formula neutralising without mangling phone numbers, round-trip back through import, honours filters | FR-12, NFR-2 |
| Migration | state, dates and value preserved; re-run is a no-op; path containing a space; clear errors for a missing file or wrong DB | FR-13 |
| Tenancy | another org's lead: 404 on read/delete, absent from list/summary/export, not a duplicate | NFR-1 |
| Sign-in (v2) | every route refuses a request with no identity; `platform-config` is public and reports `sso_enabled`; a platform token is exchanged for a session; checks are cached for 60 s; a disabled account gets 403; a 401, 500 or unreachable auth service, or a malformed reply, all fail closed; password sign-in goes through the platform; `X-Wfh-User` from other apps is verified and acts as that person; dev mode needs no token | WH-1, WH-4, WH-5 |
| Roles (v2) | admin by `CRM_ADMIN_EMAILS`, case-insensitive; "no admin configured" is reported; a user sees only leads they created or own, across list, detail, summary and board; intake leads wait unassigned for an admin; another person's duplicate is refused without its id; delete, export, import, assigning and the users list are refused to users; an owner must be an active user; CSV import matches owners by email or name; intake without a configured token is refused | WH-2, WH-3 |
| Intake keys (phase 2) | shown once, stored hashed, use counted; rotation with a grace period and with none; revoke; intake off until a key exists; revoking the last key never reopens intake (even in dev mode); per-key rate limit with `Retry-After`; global slow-down for wrong keys; users refused and the attempt audited | WH-2, roadmap |
| Sign-in limits (phase 2) | failed password sign-ins limited per account (case-insensitive), never reaching the platform once limited; other accounts unaffected | roadmap |
| Settings (phase 2) | threshold override changes intake, is audited with before/after, resets to the default; organisation rename; users refused | roadmap |
| Privacy (phase 2) | consent on create and edit, timeline entry only on change; personal-data JSON (fields + timeline), admin-only, audited; erasure deletes, records the reason, blocks re-adding by email, phone (any format) or handle through intake, manual entry and CSV; lifting a block; erasure without blocking; users refused; reason required | roadmap (Privacy) |
| Audit log (phase 2) | view, export (filters recorded, search text not), delete; **no personal data anywhere in the log**; filters by prefix and exact action; sign-ins audited; admin-only | roadmap |
| Observability (phase 2) | request id generated, echoed when valid, replaced when not; an unhandled error answers 500 with a reference, hides the message, and appears on the System page; readiness checks; key=value and JSON log formats | roadmap |
| Backups (phase 2) | listing, download, path traversal refused (`../`, status files, absolute paths), backup and restore requests written, restore needs `RESTORE`, uploads must be pg_dump archives and get safe names, "unavailable" outside Docker, a finished restore audited once | roadmap |
| Dev mode (phase 2) | `X-Dev-User` acts as another person with the role from `CRM_ADMIN_EMAILS`; ignored in platform mode | WH-10 |
| Upgrade (v2) | migrations `0002` and `0003` on a v1 database: owner text becomes a user where one matches and a note where none does; roles are mapped; **timeline rows survive SQLite's table rebuilds**; consent starts `unknown`; downgrade restores v1 | WH-3 |
| Delete | lead and timeline removed; 404s for missing ids on every route | FR-14 |

## Build checks (frontend)

```bash
cd frontend
npm run build        # tsc -b (strict, no unused locals) + vite build
```

## Browser tests (Playwright)

```bash
cd frontend
npx playwright install chromium     # once; or PW_CHANNEL=msedge to use an installed browser
npm run e2e
```

Seven journeys, about 20 seconds, against an API started by the test runner (dev mode, a fresh SQLite file)
and a Vite server:

1. An admin adds a lead, qualifies it, logs a call, marks it contacted, then lost with a reason.
2. A user sees only their own lead, with no Export, Import, Settings, owner picker, Delete or Erase. Opening
   `/settings` sends them home.
3. An intake key is created in Settings, pushes a lead that then appears in the list, is revoked, and is refused.
4. Erasing a lead removes it, blocks re-adding by email, and shows in the audit log with its reason.
5. Withdrawing consent shows "Do not contact" and a timeline entry.
6. Dragging a card on the pipeline moves the lead.
7. The System page reports health.

## End-to-end with dummy data

`backend/scripts/dummy_data.py` drives the running Docker stack (nginx → API → Postgres) with 61 dummy leads.
It sends 44 social messages through intake, of which 10 fall below the threshold and 3 come from someone
already in the CRM. It imports a 24-row CSV with 2 bad rows and 2 duplicates, and adds 10 leads by hand. It then
assigns owners, values and follow-up dates, logs calls, emails and meetings, and moves leads through every stage.
Run as an admin (in v2 the script checks this first). **31 checks, all passing:** intake counts and idempotency, wrong token → 401, duplicate refusal, CSV results,
reason enforcement, and dashboard totals, stage counts, pipeline value, won value, overdue and due-today counts.
The board, list filters and CSV export all agree with the dashboard. A converted lead's timeline shows each
step and who made it.

## Manual verification performed

Run against a seeded scratch database (`python -m app.cli seed-demo`) with the Vite dev server proxying to the
API, and checked in a headless browser:

- Dashboard: overdue banner, four stat cards, funnel and source bars, follow-ups with due chips, leads to review.
- Leads: stage tabs with counts, follow-up and owner filters, search, sortable columns, status/due chips, paging footer.
- Lead dialog (opened via `/leads?lead=<id>`): stage actions, the AI's score reason, editable fields, activity log and timeline.
- Pipeline: six columns with counts and values, cards with score, value, owner and due date.
- Export through the proxy: correct headers, UTF-8 BOM, filter applied.
- Docker with Postgres: the stack (db, api, web) starts healthy; the API migrates an empty Postgres database
  on startup; a lead created through nginx is stored in Postgres with its timeline row; intake without the
  token is refused with 401; nginx serves client-side routes such as `/pipeline`.

Found and fixed during this pass: the info notice was unreadable in dark mode (missing dark-theme colour
override); status chips wrapped onto two lines; the search icon rendered beneath the input.

### v2 (WorkflowHub sign-in and roles), 2026-12-04

- **Upgrade on real data.** Migration `0002` ran on the live Docker Postgres database with the 61 dummy
  leads, and the dummy-data script then passed all 31 checks again.
- **The upload package, run as WorkflowHub would run it.** The zip was extracted to a clean folder and started
  with `docker compose up` on its own `docker-compose.yml`: no local override, platform mode.
  - The page answered 200 within 8 s from an empty database (the platform allows 30 s).
  - `platform-config` reported `sso_enabled: true`.
  - A request with no token got 401, and so did a made-up token checked against the **real** auth service at
    `192.168.0.84:5001`.
  - A wrong password through `/api/auth/login` got 401 "Wrong email or password".
  - Intake without its token got 401.
  - `index.html` was served uncompressed (needed for the platform's script injection) and the JS compressed.
  - Client-side routes returned 200.
- **Browser, by role** (headless Edge screenshots):
  - **Admin:** the "Admin" badge, Export and Import buttons, the owner filter, and all 61 leads.
  - **User** (Riya Rep, 6 leads assigned): only those 6 leads, with stage counts to match. No Export, Import
    or owner filter. In the lead dialog the owner is read-only and there is no Delete button.
  - **Platform mode with no token:** the "Sign in with your WorkflowHub account" form.
- **Reachability.** From inside the API container, both the auth service and the Ollama server at
  `192.168.0.84:11434` (for the AI phase) answered.

Found and fixed during this pass:
- `sync_user` wrote to the database on every request; it now writes only when something changed.
- An imported owner name could match a stale v1 user; matching now prefers email, then a unique name.
- `httpx` was only a dev dependency, so the packaged API crashed at startup.
- The sign-in hint's wording was corrected.

### v2 phase 2 (production basics), 2026-12-04

- **On the Docker stack.** Migration `0003` ran on the live Postgres data, and the dummy-data script then passed
  all 31 checks again.
  - The backup service took its first dump at startup.
  - `/health/ready` through nginx reported all four checks OK.
- **Restore round trip on real Postgres.**
  1. Added a marker lead.
  2. Restored the startup dump, which predates migration 0003. The leads went back to 61 and the marker was
     gone. The API re-applied migration 0003 within seconds, and the restore was recorded in the audit log.
  3. Restored the automatic `pre-restore-…` copy. The marker came back.
  4. Downloaded a backup through nginx (a valid `PGDMP` archive), uploaded it again, and it was listed as
     restorable.
- **Screens** (headless Edge): Settings (general, intake keys, block list, admins); System (health, recent
  errors, backups with the last restore's result); Audit log (filters, references, sensitive actions
  highlighted); the lead window (consent fields, Delete / Erase… / Personal data for admins).

Found and fixed during this pass:

- **Migrations on SQLite silently deleted timeline rows.**
  - Batch mode rebuilds a table by dropping it. With foreign keys enforced, dropping `leads` cascaded to
    `lead_activities`, and a downgrade of `0003` wiped every lead.
  - Postgres was never affected.
  - Fixed by switching foreign keys off during migrations. `test_migrations` now fails without the fix.
- **Restoring a backup from an older schema failed.** `pg_restore --clean` could not drop `users` while newer
  tables referenced it. The database was left unchanged and the failure was reported. The restore now replaces
  the whole schema in one transaction.
- **Revoking the last intake key reopened intake in dev mode.** A key that is sent must now always be valid.
- **nginx routing:** `/health/ready` fell through to the app's HTML page, and backup uploads hit the 5 MB body
  limit. Both now have their own routes.
- **Readiness checks wrote Alembic log lines on every call.** The schema version is now read directly.

## Not covered

- No load test. The list is paged and indexed, but has not been measured at scale.
- Rate limits live in the API process's memory. That is right for WorkflowHub's single API container, but they
  would not be shared across several replicas.
- On WorkflowHub itself, these are untested until the first upload: the backup service sharing its volume with
  the API, and the platform gateway's own limit on upload size.
- Signing in with a **real** WorkflowHub account was not exercised, because no test credentials were used.
  The real auth service was checked only for refusing bad tokens and bad passwords. First check after
  upload: open the app from WorkflowHub as an admin and as a user.
