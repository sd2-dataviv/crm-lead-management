# 2. Design

## Architecture

```
 ai-marketing-os ──POST /api/v1/intake/leads──┐   (X-Intake-Token)
 web forms / Zapier ──────────────────────────┤
                                              ▼
 Browser ── nginx (web) ── /api ──▶  FastAPI (api)  ──▶  SQLite / Postgres
   React SPA      Bearer token        │  routes → services → SQLAlchemy models
                                      │  Alembic migrations run at startup
                                      ▼
                       WorkflowHub auth service  (GET /tokens/details)
```

On WorkflowHub, the platform's gateway sits in front of `web`, serves HTTPS and passes the signed-in person's
token to the page (see *Sign-in* below).

- **Backend:** FastAPI + SQLAlchemy 2 + Alembic + Pydantic 2, Python 3.12. Same stack and conventions as
  ai-marketing-os, so code moved across with little translation.
- **Frontend:** React 18 + TypeScript + Vite + Tailwind, reusing ai-marketing-os's design tokens. In both dev
  (Vite proxy) and Docker (nginx) the browser calls `/api` on its own origin, so there is no CORS setup.

## Code layout

```
backend/app/
  api/platform_auth.py   WorkflowHub sign-in: token check + cache, X-Wfh-User, /api/auth/* routes, require_admin
  api/v1/leads.py        list · summary · board · export · import · CRUD · status · activities
  api/v1/users.py        GET /users (admin) — people a lead can be assigned to
  api/v1/intake.py       POST /intake/leads (X-Intake-Token)
  services/identity.py        the organisation; create/update a user from the platform; role from CRM_ADMIN_EMAILS
  services/leads_service.py   all business rules: funnel moves, timeline, duplicates, intake, reporting
  services/csv_io.py          CSV parse (header aliases, encodings) and export (formula neutralising)
  services/marketing_os_import.py   reads an ai-marketing-os DB read-only
  models/lead.py         Lead, LeadActivity
  schemas/lead.py        request/response validation
  cli.py                 migrate · seed-demo · import-marketing-os
frontend/src/
  pages/Dashboard.tsx  Leads.tsx  Pipeline.tsx
  components/LeadModal.tsx  AddLeadModal.tsx  ImportModal.tsx  SignIn.tsx  ui.tsx  Layout.tsx
  lib/platformAuth.ts  finds the platform token (gate script, #sso_token), password sign-in, sign-out
  lib/auth.tsx         session state: who is signed in, isAdmin
node.yaml                    WorkflowHub manifest (application + agent-facing API)
scripts/package_workflowhub.py   validates and builds the upload zip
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
| `owner_id`, `created_by_id` (v2, FK → `users`) | Replace the free-text `owner`. Together they decide who can see a lead. Deleting a user sets them to null rather than deleting leads. |

**`lead_activities`** — the timeline, replacing the original's org-wide `audit_logs` table for lead events.
`kind` is either human-logged (`note`, `call`, `email`, `meeting`) or system-recorded (`created`, `status`,
`updated`, `merged`). It also carries `external_ref` when an intake item was merged into an existing lead, so
re-sending that item is recognised.

**`users`** — one row per person who has signed in. `platform_id` (the token's `sub`, unique) is the
identity; `email` and `full_name` are refreshed from the platform on each sign-in. `role` is recomputed from
`CRM_ADMIN_EMAILS` on every request, so it is a cache, not a source of truth. `is_active = false` locks a
person out (403) without touching their leads. `last_seen_at` is written at most every five minutes.

**`organizations`** — one per deployment (WorkflowHub runs one copy of the app per organisation). Every query
is still scoped by `org_id`.

Migration `0002` turns v1 data into v2: the old `owner` role becomes `admin`, and each lead's owner text is
matched to a user by name or email. Names that match nobody are appended to the lead's notes, so nothing is
lost. It downgrades cleanly.

## Sign-in (WorkflowHub)

Follows WorkflowHub's *Building an Application* guide: **the platform token is the session.** The CRM issues
no tokens of its own and stores no passwords.

1. **Getting the token (browser).** On WorkflowHub, the platform's gateway injects a small script
   (`window.__wfhSso`) into `index.html` and may pass `#sso_token=…` in the URL. `platformAuth.ts` takes the
   token from either and keeps it in `localStorage`. Opened outside the platform, the SPA shows a sign-in
   form that posts to `/api/auth/login`. The API forwards that to the platform's `/users/login`.
2. **Every request** sends `Authorization: Bearer <token>`. `current_user` asks the auth service
   (`GET {WFH_AUTH_SERVICE_URL}/tokens/details`) who the token belongs to.
   - The answer is cached for 60 seconds, capped at 1,000 tokens.
   - A refused token is a 401. If the auth service is unreachable, the answer is 503.
   - The request never falls through to an anonymous or default user.
   - Tokens are never logged.
3. **Calls from other apps and AI agents** carry `X-Wfh-User`: an HS256 JWT signed with
   `WFH_APP_API_SECRET`, issuer `workflowhub`, audience `WFH_APP_API_AUDIENCE`. It is verified locally and acts
   as that person, with that person's role and visibility.
4. **The user row** is found by `platform_id`. If none exists, a v1 row with the same email is adopted;
   otherwise a new row is created. A row is written only when something changed.
5. **The role:** admin if the email is in `CRM_ADMIN_EMAILS`, otherwise user. Each route enforces it:
   - `require_admin` covers delete, export, import, assigning owners and the users list;
   - `leads_service.scoped()` applies visibility to every lead query, including the list, summary, board,
     export and duplicate check.
6. **`GET /api/auth/platform-config`** returns `{"sso_enabled": true}` in platform mode. That is how the
   platform knows to put its sign-in gate in front of the app.

`nginx.conf` serves `index.html` uncompressed and uncached, because the gateway can only inject its script
into plain HTML. It adds `nosniff`, `Referrer-Policy` and `Permissions-Policy` headers. It deliberately sets
no `X-Frame-Options` or CSP, because the platform embeds the app and adds its own script.

`AUTH_MODE=dev` replaces steps 1–4 with a fixed person (`BOOTSTRAP_EMAIL`, role `DEV_ROLE`) for local work.
Intake then also accepts requests without a token. Both are logged as warnings at startup.

## Deployment shape (WorkflowHub)

| Rule from the platform | How the app meets it |
|---|---|
| Application, not node | `node.yaml` has `entrypoint.port: 80` and no `path`; key `crm-lead-management` is permanent. |
| User-facing service named `web` | nginx serving the SPA and proxying `/api` to `api:8000`. |
| Container ports only; database unpublished | `ports: ["80"]` on `web` only. Host ports for local use live in `docker-compose.override.yml`, which the package leaves out. |
| No folder mounts, no `networks`/`container_name` | Named volume `crm-pg`. The default network is used. |
| Secrets through `env_file` | `.env` in the zip is built from `deploy/workflowhub.env`. The platform keeps it private and adds its `WFH_*` values. |
| Healthchecks + `service_healthy` | Postgres `pg_isready`; the API waits for it. |
| Answers within 30 s | The API migrates and serves in about 8 s from an empty database. nginx resolves `api` at request time, so it starts even before the API does. |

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
| **Admins come from `CRM_ADMIN_EMAILS`, not the token** (v2) | A platform token says who someone is, not whether they administer *this* app. A short list in the app's settings is explicit and can be changed without touching the platform. |
| **A user sees leads they own or created** (v2) | Reps should not browse each other's pipelines; the creator keeps sight of a lead they handed on. Admins see all. |
| **Hidden leads answer 404, and hidden duplicates do not reveal their id** (v2) | 403 or a `duplicate_id` would confirm that a lead someone cannot see exists. |
| **Owner is a user, not text** (v2) | Free text could not drive visibility, and "Riya" vs "riya r" split one person's pipeline. |
| **The platform token is the session; failures are fail-closed** (v2) | The developer guide's pattern. No second session to expire or leak, and the CRM never sees a password it keeps. |
| **Agents cannot change a lead's stage** (v2) | `node.yaml` exposes reading, adding and logging only. Stage changes stay a human decision. |

## API summary

| Method & path | Purpose |
|---|---|
| `GET /api/v1/leads` | Paged list of the leads the caller may see. Filters: `status`, `platform`, `source`, `owner_id`, `unassigned`, `min_score`, `search`, `due` (`overdue`/`today`/`week`) + `today`; `sort`, `order`, `limit`, `offset`. |
| `GET /api/v1/leads/summary?today=` | Dashboard numbers. |
| `GET /api/v1/leads/board?per_column=` | Pipeline columns. |
| `GET /api/v1/leads/export?…` | **Admin.** CSV of everything matching the list filters. |
| `POST /api/v1/leads/import` | **Admin.** Multipart CSV upload; reports owners it could not match. |
| `POST /api/v1/leads[?allow_duplicate=true]` | Create; 409 with `duplicate_id` on a probable duplicate (`null` when the caller cannot see it). Setting another person as `owner_id` is admin-only. |
| `GET` / `PATCH` / `DELETE /api/v1/leads/{id}` | Detail (with timeline) / edit / delete. Changing `owner_id` and deleting are admin-only. |
| `POST /api/v1/leads/{id}/status` | `{status, reason}`. |
| `POST /api/v1/leads/{id}/activities` | `{kind, body}`. |
| `POST /api/v1/intake/leads` | `{items: [...]}`, up to 500 per call. |
| `GET /api/v1/users` | **Admin.** People a lead can be assigned to. |
| `GET /api/auth/platform-config` | `{sso_enabled, auth_mode}` — read by the platform's gateway. |
| `POST /api/auth/platform-session` | Exchanges a platform token for the session details (user, role, organisation). |
| `POST /api/auth/login` | `{email, password}` → checked by the platform; returns the same session details, with its token. |
| `GET /api/auth/me`, `GET /health` | Who is signed in and their role; liveness. |

Full schemas: `http://localhost:8000/docs` while the API is running.
