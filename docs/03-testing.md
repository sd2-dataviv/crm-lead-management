# 3. Testing

## Automated (backend)

```bash
cd backend
.venv/Scripts/python -m pytest -q      # Windows; .venv/bin/python on macOS/Linux
```

69 tests, about six seconds. They pass on both SQLite and PostgreSQL 16. For Postgres, set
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
| Upgrade (v2) | migration `0002` on a v1 database: owner text becomes a user where one matches and a note where none does; roles are mapped; downgrade restores v1 | WH-3 |
| Delete | lead and timeline removed; 404s for missing ids on every route | FR-14 |

## Build checks (frontend)

```bash
cd frontend
npm run build        # tsc -b (strict, no unused locals) + vite build
```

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

## Not covered

- No browser automation suite — drag-and-drop on the pipeline, the dialogs and the role-specific UI were
  checked by hand only (planned: Playwright).
- Signing in with a **real** WorkflowHub account was not exercised, because no test credentials were used.
  The real auth service was checked only for refusing bad tokens and bad passwords. First check after
  upload: open the app from WorkflowHub as an admin and as a user.
- No load testing. The list is paged and indexed on the filter columns, but has not been measured at scale.
