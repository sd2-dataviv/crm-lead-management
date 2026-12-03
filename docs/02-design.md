# 2. Design

## Architecture

```
 ai-marketing-os ──POST /api/v1/intake/leads──┐
 web forms / Zapier ──────────────────────────┤
                                              ▼
 Browser ── nginx (web) ── /api ──▶  FastAPI (api)  ──▶  SQLite / Postgres
   React SPA                         routes → services → SQLAlchemy models
                                     Alembic migrations run at startup
```

- **Backend:** FastAPI + SQLAlchemy 2 + Alembic + Pydantic 2, Python 3.12. Same stack and conventions as
  ai-marketing-os, so code moved across with little translation.
- **Frontend:** React 18 + TypeScript + Vite + Tailwind, reusing ai-marketing-os's design tokens. In both dev
  (Vite proxy) and Docker (nginx) the browser calls `/api` on its own origin, so there is no CORS setup.

## Code layout

```
backend/app/
  api/v1/leads.py        list · summary · board · export · import · CRUD · status · activities
  api/v1/intake.py       POST /intake/leads (optional X-Intake-Token)
  services/leads_service.py   all business rules: funnel moves, timeline, duplicates, intake, reporting
  services/csv_io.py          CSV parse (header aliases, encodings) and export (formula neutralising)
  services/marketing_os_import.py   reads an ai-marketing-os DB read-only
  models/lead.py         Lead, LeadActivity
  schemas/lead.py        request/response validation
  cli.py                 migrate · seed-demo · import-marketing-os
frontend/src/
  pages/Dashboard.tsx  Leads.tsx  Pipeline.tsx
  components/LeadModal.tsx  AddLeadModal.tsx  ImportModal.tsx  ui.tsx  Layout.tsx
```

Routes stay thin; every rule lives in `leads_service`, so the API, CLI and tests all go through the same code.

## Data model

**`leads`** — the person. Columns from ai-marketing-os's `Lead`, plus:

| New column | Why |
|---|---|
| `external_ref` (unique per org) | Replaces `engagement_item_id`, which pointed into a table this app doesn't have. Holds the upstream id (`marketing-os:lead:7`) and makes intake/migration idempotent. |
| `company` | B2B leads need it; it is also searched. |
| `next_action_due` (date, indexed) | Turns "next action" from a note into a follow-up that can be overdue. |
| `lost_reason`, `converted_at` | The original kept a reason only for disqualification and no close date. |

**`lead_activities`** — the timeline, replacing the original's org-wide `audit_logs` table for lead events.
`kind` is either human-logged (`note`, `call`, `email`, `meeting`) or system-recorded (`created`, `status`,
`updated`, `merged`). It also carries `external_ref` when an intake item was merged into an existing lead, so
re-sending that item is recognised.

`organizations` and `users` exist for tenancy and attribution; the configured operator is created on first
request.

## Key decisions

| Decision | Reasoning |
|---|---|
| **Push intake instead of pulling from an inbox** | The original read `engagement_items` in the same database. A standalone CRM must not reach into another app's DB at runtime, so the marketing app (or anything else) posts its triaged items. The promotion threshold and merge rule are unchanged. |
| **Stage changes go through one endpoint** (`POST /leads/{id}/status`), not `PATCH` | Keeps "who qualified this" and the required reason impossible to bypass. |
| **Reason required for `disqualified` and `lost`**, enforced server-side | The original only enforced it in the UI. A bare "lost" teaches nobody anything. |
| **Rates: qualification = passed review ÷ reviewed; conversion = converted ÷ passed review** | The original counted only leads *currently* in `qualified`, so a lead moving on to `contacted` made the qualification rate drop. Any stage past `new` has been reviewed. |
| **Merging never overwrites** | A second message raises the score if higher and fills blank contact fields, but never changes stage or replaces anything a person may have corrected. |
| **Duplicate key: email, else handle + platform** | `@sam` on Instagram and on LinkedIn are different people. |
| **`today` is a query parameter** | "Overdue" depends on the user's timezone, not the server's. The UI sends its local date. |
| **Paged list (50/page, `total` returned) and server-side export** | The original capped the list at 500 rows and exported only what the browser had loaded. |
| **Migrations at startup are fatal on failure** | The original logged and carried on, which moved the error to the first request. |

## API summary

| Method & path | Purpose |
|---|---|
| `GET /api/v1/leads` | Paged list. Filters: `status`, `platform`, `source`, `owner`, `unassigned`, `min_score`, `search`, `due` (`overdue`/`today`/`week`) + `today`; `sort`, `order`, `limit`, `offset`. |
| `GET /api/v1/leads/summary?today=` | Dashboard numbers. |
| `GET /api/v1/leads/board?per_column=` | Pipeline columns. |
| `GET /api/v1/leads/export?…` | CSV of everything matching the list filters. |
| `POST /api/v1/leads/import` | Multipart CSV upload. |
| `POST /api/v1/leads[?allow_duplicate=true]` | Create; 409 with `duplicate_id` on a probable duplicate. |
| `GET` / `PATCH` / `DELETE /api/v1/leads/{id}` | Detail (with timeline) / edit / delete. |
| `POST /api/v1/leads/{id}/status` | `{status, reason}`. |
| `POST /api/v1/leads/{id}/activities` | `{kind, body}`. |
| `POST /api/v1/intake/leads` | `{items: [...]}`, up to 500 per call. |
| `GET /api/v1/auth/me`, `GET /health` | Identity, liveness. |

Full schemas: `http://localhost:8000/docs` while the API is running.
