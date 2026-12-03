# 3. Testing

## Automated (backend)

```bash
cd backend
.venv/Scripts/python -m pytest -q      # Windows; .venv/bin/python on macOS/Linux
```

50 tests, about one second. They pass on both SQLite and PostgreSQL 16 (set `TEST_DATABASE_URL` to a
throwaway Postgres database such as `crm_test`). The suite builds its database **through the real Alembic
migration** (not `create_all`), and `test_models_and_migrations_agree` fails if a model changes without a
matching migration.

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
**31 checks, all passing:** intake counts and idempotency, wrong token → 401, duplicate refusal, CSV results,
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

## Not covered

- No browser automation suite — drag-and-drop on the pipeline and the dialogs were checked by hand only.
- No load testing. The list is paged and indexed on the filter columns, but has not been measured at scale.
