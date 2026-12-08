# 2. Design

## Architecture

```
 ai-marketing-os ──POST /api/v1/intake/leads──┐   (X-Intake-Token)
 ai-marketing-os ◀─GET list_leads (as the admin)┤   (uses: marketing-os, via WorkflowHub)
 web forms / Zapier ──────────────────────────┤
                                              ▼
 Browser ── nginx (web) ── /api ──▶  FastAPI (api)  ──▶  SQLite / Postgres
   React SPA      Bearer token        │  routes → services → SQLAlchemy models
                                      │  Alembic migrations run at startup
                                      ▼
                       WorkflowHub auth service  (GET /tokens/details)

 FastAPI (api) ── AI worker thread ── POST /api/chat ──▶  Ollama on the office network (gpt-oss:20b)
                  (ai_jobs queue in the same database)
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
  api/v1/intake.py       POST /intake/leads (X-Intake-Token = an intake key; rate-limited)
  api/v1/admin.py        settings · intake keys · erasure block list · audit log · system · backups
  api/v1/ai.py           AI: status · jobs · ask · per-lead score/summary/draft/duplicates/merge · admin page
  api/v1/tasks.py        tasks on a lead (add · edit · tick · remove) and GET /tasks across leads
  api/v1/reports.py      GET /reports
  ai/llm.py              the Ollama client (JSON-schema output), a canned stand-in (fake://), cached status
  ai/guard.py            what the model may see: scrubbing, placeholders, untrusted-data framing
  ai/tasks.py            score · summary · draft · ask · themes: prompt, schema, checks, apply
  ai/jobs.py             queue: enqueue, limits, claim, retries/pause, reuse by input hash, worker thread
  ai/duplicates.py       rule-based fuzzy duplicates (AI-7)
  ai/calibration.py      score vs decisions: bands, AUC, threshold suggestion (AI-2)
  ai/evals.py            the evaluation set (`python -m app.cli ai-eval`)
  services/identity.py        the organisation; create/update a user from the platform; role from CRM_ADMIN_EMAILS
  services/audit.py           record / search / prune audit events (ids only, never personal data)
  services/intake_keys.py     create · authenticate · rotate · revoke
  services/privacy.py         consent, personal-data export, erasure, the hashed block list
  services/backups.py         the API's side of the backup service (files in the shared volume)
  services/health.py          readiness checks
  core/logging_setup.py       key=value / JSON log lines, request id on each, recent-errors ring
  core/ratelimit.py           in-memory sliding-window limiter
  db/migrate.py               Alembic upgrade under a Postgres advisory lock
  services/leads_service.py   all business rules: funnel moves, timeline, duplicates, intake, reporting
  services/tasks.py           tasks per lead; keeps the lead's next action = its earliest open task
  services/assignment.py      least-loaded automatic assignment and its pool
  services/bulk.py            bulk assign / auto-assign / stage / task / delete (one transaction)
  services/reports.py         trends, source & platform performance, time in stage, forecast, people
  services/csv_io.py          CSV parse (header aliases, encodings) and export (formula neutralising)
  services/marketing_os_import.py   ai-marketing-os lead records → CRM leads (file copy and live sync)
  services/marketing_os_sync.py     fetches the admin's leads from ai-marketing-os over WorkflowHub
  services/finder/osm.py            Lead Finder: places and businesses from OpenStreetMap
  services/finder/web_search.py     Lead Finder: finds a company's own website with SearXNG (directories skipped)
  services/finder/website.py        Lead Finder: reads a company's own website (public addresses only, robots.txt)
  services/finder/runs.py           Lead Finder: a search run, accept / dismiss / restore
  models/lead.py         Lead, LeadActivity, LeadTask
  schemas/lead.py        request/response validation
  cli.py                 migrate · seed-demo · import-marketing-os
frontend/src/
  pages/Dashboard.tsx  Leads.tsx (Ask box, bulk selection)  Pipeline.tsx  Tasks.tsx  Reports.tsx
        AI.tsx  Settings.tsx  Audit.tsx  System.tsx (admin)
  components/LeadModal.tsx  TaskList.tsx  BulkBar.tsx  AiPanel.tsx  AddLeadModal.tsx  ImportModal.tsx  SignIn.tsx
        charts.tsx (SVG line/bar charts)  ui.tsx  Layout.tsx
  lib/ai.ts            job polling, AI status
  lib/platformAuth.ts  finds the platform token (gate script, #sso_token), password sign-in, sign-out
  lib/auth.tsx         session state: who is signed in, isAdmin
frontend/e2e/                Playwright journeys (dev-mode API on a fresh SQLite file)
backup/                      the backup service: postgres:16-alpine + backup.sh
.github/workflows/ci.yml     tests (SQLite + Postgres), build, browser tests, image build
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
`kind` is either human-logged (`note`, `call`, `email`, `meeting`, `message`) or system-recorded (`created`,
`status`, `updated`, `merged`, `ai`). It also carries `external_ref` when an intake item was merged into an existing lead, so
re-sending that item is recognised.

**`users`** — one row per person who has signed in. `platform_id` (the token's `sub`, unique) is the
identity; `email` and `full_name` are refreshed from the platform on each sign-in. `role` is recomputed from
`CRM_ADMIN_EMAILS` on every request, so it is a cache, not a source of truth. `is_active = false` locks a
person out (403) without touching their leads. `last_seen_at` is written at most every five minutes.

**`audit_events`** (v2 phase 2) — who (`actor_id` / `actor_label`) did what (`action`, e.g. `lead.export`)
to which record (`target_type`, `target_id`), with a summary, a JSON `detail`, a best-effort IP and the request
id. Ids, counts and settings only, never personal data. Indexed on (organisation, time) and action.

**`intake_keys`** — per-source intake secrets: `name`, a display `prefix`, the SHA-256 `key_hash` (unique),
`use_count` / `last_used_at`, and `expires_at` (set on rotation) / `revoked_at`.

**`suppressions`** — the erasure block list: (`kind`, `digest`), where digest = SHA-256 of a normalised email,
phone (last 10 digits) or `platform:handle`. Checked by intake, import and manual entry.

**Lead consent** — `consent` (`unknown` / `granted` / `withdrawn`), `consent_note`, `consent_at`. Changes are
timeline entries. **`organizations.promote_threshold`** — the admin's override of `PROMOTE_THRESHOLD`.

Migration `0003` adds all of these. Existing leads get consent `unknown`. On SQLite, migrations run with foreign
keys off. Batch mode rebuilds tables by dropping them, and with enforcement on that cascaded and deleted child
rows (`test_migrations` guards this).

**`ai_jobs`** (v2 phase 3) — the AI queue and its record; see *AI assistant* below. `lead_id` cascades on delete.
**`leads.score_source`** (`ai` / `person` / `""`) and **`leads.ai_scored_at`**; **`organizations.ai_enabled`**,
**`ai_auto_score`** and **`ai_daily_limit`** (NULL means `AI_DAILY_JOB_LIMIT`). Timeline kinds gain `message`
(a WhatsApp or DM sent) and `ai` (the AI's score). Migration `0004` adds them. Existing leads get
`score_source = ""`, so the AI may score them.

**`lead_tasks`** (v2 phase 4) — a lead's to-do list: `title`, `due` (date), `assignee_id` (FK → `users`,
SET NULL), `done_at` / `done_by_label`, `created_by_label`. Cascades with the lead. The lead's `next_action` /
`next_action_due` are now a **copy of its earliest open task** (soonest due, undated last), kept by
`services/tasks.sync()`. Everything that reads them (the due filters, sorting, the dashboard's follow-up
counts, CSV export, the AI's facts) is unchanged. **`organizations.auto_assign`**, **`users.takes_new_leads`**
(the pool) and **`users.last_assigned_at`** (tie-break) drive automatic assignment. Timeline kind `task` records
a task added, done, reopened, rescheduled, handed over or removed. Migration `0005` adds them and turns every
existing next action (or bare due date) into an open task for the lead's owner.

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
| Healthchecks + `service_healthy` | Postgres `pg_isready`; the API and the backup service wait for it. The backup service's healthcheck is its heartbeat file. |
| Only `build`/`image`, `command`, `entrypoint`, `environment`/`env_file`, `ports`, `depends_on`, `healthcheck`, `restart` and named volumes survive | That is all the compose file uses. `backup` is built from `backup/Dockerfile`, and it shares the named volume `crm-backups` with `api`. |
| Answers within 30 s | The API migrates and serves in about 8 s from an empty database. nginx resolves `api` at request time, so it starts even before the API does. |

## Production basics (v2 phase 2)

**Requests.** A middleware gives each request an id (a valid incoming `X-Request-ID` is kept) and puts it, the
client address and, once signed in, the user id into context variables. One log line is written per request, with
path, status, duration, request id and user id. An unhandled exception is logged with its traceback, added to the
in-memory recent-errors list for the System page, and answered with a 500 that quotes the request id. Audit
events carry the same request id, so a support question ties together the log line, the audit event and the user.

**Backups.**

```
 api ──writes requests/*──▶  crm-backups volume  ◀──pg_dump / restores── backup (postgres:16-alpine)
     ◀─reads *.dump, status/*─┘                                              │
                                                                             ▼
                                                                            db
```

- The API cannot run `pg_dump` itself: it has no Postgres client, and the client must match the server version.
  So the two services share a volume. The API drops request files there (`backup-now`, `restore.json`); the
  loop in `backup.sh` picks them up within 15 s and writes results to `status/*.json`.
- A restore runs in this order:
  1. validate the archive (`pg_restore --list`);
  2. take a `pre-restore-…` safety dump;
  3. pipe `DROP SCHEMA public CASCADE; CREATE SCHEMA public;` and the archive's SQL into
     `psql --single-transaction -v ON_ERROR_STOP=1`.
- A plain `pg_restore --clean` was tried first. It failed on a backup from an older schema, because the newer
  tables' foreign keys block the drops. Replacing the schema avoids that, and the single transaction means a
  failure leaves the database untouched.
- The API's maintenance thread (every 10 s) notices the new result, re-applies migrations, clears the token
  cache and records `backup.restored` in the restored database's audit log.

**Migrations.** `db/migrate.py` takes a Postgres advisory lock around `alembic upgrade`, so two API processes
starting together queue rather than race. With `RUN_MIGRATIONS=false`, startup only checks that the schema is
at head and refuses to start otherwise; `python -m app.cli migrate` then runs as a separate step.

## AI assistant (v2 phase 3)

```
 request ──▶ enqueue(ai_jobs: queued) ──▶ 202 + job ─── browser polls GET /ai/jobs/{id}
                    │ wakes
                    ▼
 worker thread: claim (UPDATE … WHERE status='queued') ─▶ task.prompt()  ─▶ same input hash done before? reuse
                    │                                         │ guard: scrub, placeholders, <data> framing
                    ▼                                         ▼
               task.parse() ◀── JSON (schema-constrained) ── Ollama /api/chat (think: low, temperature 0)
                    │ pydantic checks, clamps, allowed values
                    ▼
               task.apply(): score → lead.score (+ timeline);  draft → fill {first_name}/{sender_name};
                             ask → "me" → the asker's id;      summary/themes → stored only
```

- **One table, `ai_jobs`, is both the queue and the record.** Each row holds the request (kind, lead,
  parameters, who asked and why), the queue state (priority, attempts, `run_after`) and the result (output,
  model, prompt version, input hash, tokens, time, and a person's review of a draft). Jobs about a lead are
  deleted with it.
- **Priority.** A question (30) beats a draft or summary (20) and a requested re-score (20), then themes (10),
  then background scoring (0).
- **Outages.** An unreachable server pauses the whole queue for 30 s, doubling to 5 min, rather than spending
  every job's retries. Background jobs do not use up attempts while they wait (they give up after a day); a
  person's request fails after 2 tries, so they see a message. A job left "running" by a crash is re-queued.
- **Who set the score.** `leads.score_source` is `ai`, `person` or `""` (the sender or an import).
  `ai_scored_at` records when the AI last scored the lead. The stage change records `score` in its metadata,
  so calibration uses the score at the moment of the decision.
- **Running more than one API process** is safe: claiming is a conditional update, so two workers never run
  the same job. Limits are counted in the database, except the per-person request rate, which is in memory.

## Tasks, assignment, bulk actions and reports (v2 phase 4)

- **Tasks replace the single next action, without breaking it.** A lead has any number of tasks; its earliest
  open one is copied onto the lead. Old callers that `PATCH` `next_action` / `next_action_due` (agents, the
  ai-marketing-os import, CSV columns) edit that first task, add one if there is none, or remove it when both
  are cleared. Who may be given a task: someone who can see the lead. A user can give one to themselves or the
  lead's owner; an admin to anyone who can see it, or to nobody yet. When a lead changes hands, its open tasks
  that were the previous owner's (or nobody's) follow it. Tasks on closed leads stay on the lead but are not
  "due" anywhere.
- **Least-loaded assignment.** With it switched on, a lead that arrives without an owner (intake, or a CSV row
  with no owner) goes to the active person in the pool with the fewest **open** leads; ties go to whoever has
  waited longest since their last automatic lead (within one batch, by turn, since the clock may not tick).
  Admins can also distribute the open unassigned backlog, or auto-assign a selection from the Leads page.
  Leads typed in by hand are not auto-assigned: a user's are theirs, and an admin chose.
- **Bulk actions are admin-only and all-or-nothing.** Up to 1,000 leads per call. Each lead goes through the
  same code as a single change, so its timeline says what happened and who did it; the batch is one
  transaction and one audit event (`lead.bulk_assign`, `…_auto_assign`, `…_status`, `…_task`, `…_delete`).
  "Select all matching" fetches the ids for the current filters (`GET /leads/ids`).
- **Reports are computed from what is already recorded**: each lead's creation and value, and the timeline's
  stage changes. Trends count events in the period they happened. Source and platform performance looks at
  leads created in the range. **Win rate = converted ÷ (converted + lost)**; "not qualified" is not a lost
  sale. A user's report covers the leads they can see, but two numbers use the whole organisation's history,
  because they are rates, not records: each stage's **win chance** (forecast) and its **usual time** (75th
  percentile of past stays, which defines "stuck"). Below 5 examples a stage falls back to the overall win rate
  or a 14-day default, and says so. Leads from v1 or ai-marketing-os count from the first stage change their
  timeline has.

## Lead Finder (v2 phase 5)

```
 admin ── Run ──▶ API ──▶ background thread (one run at a time)
                            │ 1. Nominatim: place → bounding box (cached)
                            │ 2. Overpass: named businesses with the chosen tags in the box
                            │ 3. new ones → prospects (already a lead → in_crm; block list → blocked)
                            │ 4. no website? SearXNG (searxng service) → the company's own site, if any;
                            │    also earlier waiting ones of this search, once each
                            │ 5. each website: robots.txt, home + ≤2 contact/about pages
                            │ 6. AI queue: one prospect_fit job each (lowest priority)
                            ▼
 everyone ── Accept ──▶ a lead (source "discovery", owner = who accepted, or the pool)
          └─ Dismiss ──▶ hidden; never shown again unless restored
```

- **Tables:** `prospect_searches` (what to look for, plus the last run's status and progress counts, which the
  page polls) and `prospects` (one business; unique per organisation on `source_ref`, e.g. `osm:node:123`).
  Removing a search removes its waiting prospects; accepted and dismissed ones stay so they are not shown again.
- **OpenStreetMap etiquette:** one place lookup and one business query per run, at most one request a second per
  process, an identifying User-Agent (`DISCOVERY_CONTACT` added when set), place lookups cached. Areas larger
  than about 1° a side are refused. `OVERPASS_URL` lists several Overpass servers: a busy,
  rate-limited, unreachable or garbled answer (overloaded servers send an HTML page with status 200) moves on to
  the next; the round is repeated after 5 s and 15 s, then the run fails with a plain message. The server that
  answered last is tried first next time. A business mapped twice (a point and a building) is merged by name,
  keeping the entry with more details; a name already among the organisation's prospects counts as seen.
- **Website reading** (`finder/website.py`): only `http`/`https` on ports 80/443. Every host, and every
  redirect hop, is resolved and refused unless all its addresses are public (no LAN, loopback, link-local or
  cloud-metadata addresses), because the server sits on the office network. robots.txt is honoured; an
  unreachable one (5xx, timeout) means no, as RFC 9309 says. At most 1.5 MB per page, HTML only, a pause
  between pages. A dead domain is "unreachable", not "refused".
- **Business contacts only:** an email address is kept when its local part is a role (`info`, `sales`,
  `admissions` …) or contains the business's name; others look like a person's and are dropped. Phones come
  from OpenStreetMap or the site's `tel:` links.
- **AI fit** (`prospect_fit`, prompt `fit-v2`): the admin's description of a good customer goes in the system
  prompt; everything about the business (OpenStreetMap, website text) is untrusted data inside `<data>`, with
  emails and phones scrubbed. Without website text the fit is capped at 60 (the model
  rates name-only businesses too high), and the reason must say what it rests on. Priority −10, below automatic lead scoring, so people waiting on screen and lead
  scores always come first. Daily AI limit applies.
- **Accepting** re-checks the block list and the CRM (another lead may have arrived meanwhile), then creates the
  lead through the normal service, with the fit as its score ("Company fit 72: …"), the website, address and
  OpenStreetMap link in its notes, and `external_ref` = the source key.
- **A restart mid-run** marks the run as cut off at startup; what it found is kept, and running again continues
  where it left off (businesses already seen are skipped).

## Key decisions

| Decision | Reasoning |
|---|---|
| **Push intake instead of pulling from an inbox** | The original read `engagement_items` in the same database. A standalone CRM must not reach into another app's DB at runtime, so the marketing app (or anything else) posts its triaged items. The promotion threshold and merge rule are unchanged. |
| **Pull from ai-marketing-os over WorkflowHub's app API** (after phase 4) | ai-marketing-os exposes `list_leads` but cannot be changed to push. The CRM declares `uses: marketing-os` and calls it as the signed-in admin (`X-Auth-Token` + `X-Wfh-App-Key`), so it sees exactly what that admin may see in ai-marketing-os. No timer: a call needs a person's token, so a sync runs on **Sync now** or when an admin opens the app and the last one is older than `MARKETING_OS_SYNC_MINUTES`. The last sync is read from the audit log (failures count, so an outage is not retried on every page load). One sync at a time per process. ai-marketing-os returns at most 500 leads per call; a full page is fetched again stage by stage. |
| **Lead Finder: web search through self-hosted SearXNG** (phase 5) | Most companies on OpenStreetMap in India list no website, and without one the AI has only a name to rate. SearXNG runs in the stack (no ports, no keys, no cost) and asks DuckDuckGo and Yahoo, the engines that answered properly from our network. It queries them as a browser would, not through an official API, so an engine may block it; the run then carries on without it and says so. Only the company's own website address is taken from the results: directory, social and register results are skipped, and a result counts only when its domain is spelt from the company's name, or the page carries the full name. A paid API (Brave, Google) would be steadier but was not wanted. |
| **Lead Finder: free sources and a person in the loop** (phase 5) | OpenStreetMap and companies' own websites only: no scraping of social networks or search engines (terms of service, blocking, India's DPDP Act). Companies, not people: only role or business-named email addresses are kept. Everything waits as a prospect until a person accepts it, as with "the AI scores, a human qualifies". |
| **Upstream state wins on arrival, the CRM's after** | A new lead keeps its ai-marketing-os stage, score and next action. A person already in the CRM is linked (timeline entry carrying the key; blanks filled), never overwritten. The key `marketing-os:lead:<id>` sits on the lead or that timeline entry, so a re-sync and the one-off file copy never create anyone twice. Leads that arrive scored are not re-scored by the CRM's AI. |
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
| **Rate limits keyed on the credential, not the IP** (phase 2) | Behind the platform gateway and nginx, the client address is not trustworthy. Limiting per intake key and per sign-in account (plus a global cap on failures) cannot be dodged by forging `X-Forwarded-For`. |
| **No personal data in the audit log** (phase 2) | The log must outlive erasure and be safe to show to admins. Lead ids are enough to answer "who exported what, and when". Searches are recorded as "search used", not the text. |
| **Erasure blocks by hashed identifiers** (phase 2) | Without a block list, the next intake push re-creates the person. One-way digests stop that without keeping their details. |
| **Backups through the app, not a shell** (phase 2) | WorkflowHub gives the owner a Logs tab, not a terminal. Download, upload and restore are admin actions, audited and confirmed. |
| **A self-hosted model, run as background jobs** (phase 3) | The agreed model runs on the office server, so no lead data goes to an outside AI service. Calls take seconds, or more when the model is cold, so no request waits on one. |
| **Schema-constrained JSON, then checked again** (phase 3) | Ollama restricts the answer to a JSON Schema, which makes parse failures rare. A schema is still a request, not a proof, so pydantic checks every answer, values are clamped, and choices are checked against what the app allows. |
| **Placeholders for names** (phase 3) | A draft needs to greet someone, but the model does not need to know who. It writes `{first_name}`, and the app fills it in. |
| **Scoring sees evidence, not decisions** (phase 3) | With the stage visible, the model cited "marked as converted" as evidence, and calibration measured the score against itself (AUC 0.87, falling to 0.56 once removed). |
| **Duplicates by rules, not the model** (phase 3) | Phone and email formats, name order and initials are well-defined problems. Rules are instant, explainable and private. The model adds nothing but latency. |
| **The lead keeps a copy of its first task** (phase 4) | The follow-up filters, sorting, dashboard counts and export were all built on `next_action_due`. Keeping it as a maintained copy means none of them changed, and the list stays one indexed query instead of a join with a subquery. |
| **Least-loaded, not round-robin** (phase 4) | Round-robin ignores that one person may already have twice the open work; counting open leads evens out the real load, and the tie-break keeps it fair on quiet days. |
| **Bulk actions reuse the single-lead code** (phase 4) | A bulk "lost" must still need a reason, record who decided and the score at that moment (calibration reads it), and hand over tasks on reassignment. One path means one set of rules. |
| **No ROI without spend** (phase 4) | The CRM records no marketing spend, so the source report shows return (won value, conversion, deal size, time to convert), and says so. |
| **The CRM never sends a message** (phase 3) | Sending would need a mail or WhatsApp integration, and would put a model's text in front of a customer. A person sends from their own account and marks it sent. |

## API summary

| Method & path | Purpose |
|---|---|
| `GET /api/v1/leads` | Paged list of the leads the caller may see. Filters: `status`, `open`, `platform`, `source`, `owner_id`, `unassigned`, `min_score`, `search`, `due` (`overdue`/`today`/`week`) + `today`; `sort`, `order`, `limit`, `offset`. |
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
| `POST /api/v1/leads/{id}/tasks` | `{title, due, assignee_id?}`; without `assignee_id` the lead's owner. Returns the lead. |
| `PATCH` / `DELETE /api/v1/leads/{id}/tasks/{task_id}` | `{title, due, assignee_id, done}` (only what is sent) / remove. Returns the lead. |
| `GET /api/v1/tasks?assignee=&due=&done=&today=` | Open tasks on open leads, soonest first, with counts (`overdue`, `today`, `week`, `none`, `all`). `assignee`: `me`, or for admins `all`, `unassigned` or an id. `done=true`: the last 14 days' done tasks. |
| `GET /api/v1/leads/ids?…` | **Admin.** Ids of every lead matching the list filters (up to 1,000), for "select all". |
| `POST /api/v1/leads/bulk` | **Admin.** `{ids, action: assign\|auto_assign\|status\|task\|delete, owner_id, status, reason, title, due, confirm}`. |
| `GET` / `PATCH /api/v1/assignment`, `POST /api/v1/assignment/distribute` | **Admin.** Automatic assignment on/off and the pool (`{auto_assign, pool: [ids]}`); hand out the open unassigned backlog. |
| `GET /api/v1/reports?days=&period=week\|month&today=` | Trends, by source, by platform, time in stage (with stuck leads), forecast and people, for the leads the caller can see. |
| `GET /api/v1/leads/{id}/personal-data` | **Admin.** Everything held about the person, as a JSON download. |
| `POST /api/v1/leads/{id}/erase` | **Admin.** `{reason, block_future}`: erase at the person's request. |
| `GET` / `PATCH /api/v1/settings` | **Admin.** Organisation name, promotion threshold; read-only admins, version, retention. |
| `GET` / `POST /api/v1/intake-keys`, `POST …/{id}/rotate`, `POST …/{id}/revoke` | **Admin.** Intake keys; the key itself only in the create/rotate response. |
| `POST /api/v1/privacy/blocklist/check`, `…/lift` | **Admin.** Check or lift an erasure block by email, phone or handle. |
| `GET /api/v1/audit`, `GET /api/v1/audit/actions` | **Admin.** Paged audit events; filters `action` (exact, or a prefix such as `lead`), `actor_id`, `target_type`, `target_id`, `since`, `until`. |
| `GET /api/v1/system` | **Admin.** Readiness checks plus recent errors. |
| `GET /api/v1/backups`, `POST …/run`, `GET …/download?name=`, `POST …/upload`, `POST …/restore` | **Admin.** Backups; restore needs `{"name", "confirm": "RESTORE"}`. |
| `GET /api/v1/ai/status` | What the assistant can do now: on/off, model, server state, queue, today's use and limit. |
| `GET /api/v1/ai/jobs/{id}` | A job and its output (the requester, anyone who can see its lead, or an admin). |
| `POST /api/v1/ai/ask` | `{question}` → a job whose output is `{understood, filters, explanation}`. |
| `POST /api/v1/ai/jobs/{id}/review` | `{action: sent\|discarded, subject, body}` for a draft; "sent" logs the final text on the timeline. |
| `GET /api/v1/leads/{id}/ai` | Latest score, summary (plus `summary_stale`), open drafts, pending jobs, `can_draft`. |
| `POST /api/v1/leads/{id}/ai/score`, `…/ai/summary`, `…/ai/draft` | Queue a job (202). Draft: `{channel: email\|whatsapp, language, goal}`; 409 when consent is withdrawn. |
| `GET /api/v1/leads/{id}/duplicates` | Likely duplicates among the leads the caller can see, with confidence and reasons. |
| `POST /api/v1/leads/{id}/merge` | **Admin.** `{other_id}`: fold that lead into this one. |
| `GET` / `PATCH /api/v1/ai/settings` | **Admin.** On/off, automatic scoring, daily limit; usage for the last 7 days. |
| `POST /api/v1/ai/backlog` | **Admin.** Queue scoring for every lead not yet scored by the AI or a person. |
| `GET /api/v1/ai/jobs?kind=&status=` | **Admin.** Recent jobs with model, prompt version and timing. |
| `GET /api/v1/ai/calibration` | **Admin.** Score bands, AUC, monthly trend, threshold suggestion. |
| `POST` / `GET /api/v1/ai/themes` | **Admin.** Run / read win-loss themes. |
| `GET /api/v1/ai/duplicates` | **Admin.** Likely duplicate pairs across all leads. |
| `GET /api/v1/finder/options` | Lead Finder on/off, website reading and web search on/off, kinds of business, limits, attribution. |
| `GET /api/v1/finder/searches` | Saved searches with their last run (status, progress counts, error) and how many prospects wait. |
| `POST` / `PATCH` / `DELETE /api/v1/finder/searches[/{id}]` | **Admin.** `{name, category, tags, area, keywords, fit_profile, max_results}`; removing drops its waiting prospects. |
| `POST /api/v1/finder/searches/{id}/run` | **Admin.** Start a run in the background (202); 409 if one is running or the finder is off. |
| `GET /api/v1/finder/prospects?status=&search_id=&q=&min_fit=&contact=&sort=fit\|name\|found` | Paged prospects with counts per status and how many still wait for the AI's rating. |
| `POST /api/v1/finder/prospects/accept`, `…/dismiss`, `…/restore` | `{ids}` (dismiss also `reason`). Accept returns `{accepted, already_in_crm, blocked, skipped, lead_ids}`. |
| `POST /api/v1/finder/prospects/rate` | **Admin.** `{ids}`: ask the AI to rate these again (e.g. after changing the description). |
| `GET /health/ready` | Readiness: database, schema, sign-in service, backups, AI server, web search (SearXNG); 503 only when the app cannot serve. |
| `GET /api/auth/platform-config` | `{sso_enabled, auth_mode}` — read by the platform's gateway. |
| `POST /api/auth/platform-session` | Exchanges a platform token for the session details (user, role, organisation). |
| `POST /api/auth/login` | `{email, password}` → checked by the platform; returns the same session details, with its token. |
| `GET /api/auth/me`, `GET /health` | Who is signed in and their role; liveness. |

Full schemas: `http://localhost:8000/docs` while the API is running.
