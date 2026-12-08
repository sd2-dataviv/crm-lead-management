# CRM Lead Management

Capture, qualify and follow up on leads. Extracted from the Leads module of **ai-marketing-os** and grown into
a standalone CRM: a pipeline board, tasks per lead, a full activity timeline, automatic assignment, bulk
actions, reports, CSV import/export, and an intake API so ai-marketing-os (or any web form) can keep feeding it.

The rule it keeps from the original: **the AI scores, a human qualifies.** A score never moves a lead; every
stage change records who made it, and closing a lead as disqualified or lost needs a reason.

An [AI assistant](#ai-assistant) runs on the company's own model server (Ollama, `gpt-oss:20b`). It scores
leads, summarises them, drafts follow-ups for a person to send, turns plain-English questions into list
filters, spots duplicates, and checks whether its scores predict what people decide.

It is hosted on **WorkflowHub** as an application. People sign in with their WorkflowHub account. See
[Deploy to WorkflowHub](#deploy-to-workflowhub).

## Sign-in and roles

| | `user` | `admin` |
|---|---|---|
| Sees | Leads they created or that are assigned to them | Every lead |
| Add leads, edit, move stages, log activity | ✓ (their own leads) | ✓ |
| Tasks: add, tick off, reschedule | ✓ (for themselves or the lead's owner) | ✓ (for anyone who can see the lead) |
| Reports | ✓ (their own leads) | ✓ (everyone's) |
| Assign / reassign owners, automatic assignment | — | ✓ |
| Bulk actions (assign, stage, task, delete) | — | ✓ |
| Delete leads | — | ✓ |
| CSV import and export | — | ✓ |
| Settings, intake keys, audit log, system health, backups | — | ✓ |
| Download a person's data, erase a person | — | ✓ |

- **Who is an admin:** anyone whose email is in `CRM_ADMIN_EMAILS`. Everyone else who signs in is a `user`.
- **Leads from intake** arrive unassigned, so only admins see them until an admin assigns them, unless
  [automatic assignment](#tasks-assignment-bulk-actions-and-reports) is on.

**`AUTH_MODE`** decides how sign-in works:

- `platform` is the default and what WorkflowHub runs. Every request must carry a WorkflowHub token, and the
  API checks each token with the platform's auth service. Opened from WorkflowHub, people are signed in
  automatically. Opened directly, they get a sign-in form that checks their WorkflowHub email and password.
- `dev` is for local development only. There is no sign-in; every request acts as `BOOTSTRAP_EMAIL` with
  the role `DEV_ROLE`. The UI shows a banner, and the API logs a warning at startup.
  - The banner's **Act as** box switches to another email, to see the app as a user. Its role comes from
    `CRM_ADMIN_EMAILS`.
  - This works through the `X-Dev-User` header, which the API ignores outside dev mode.

## Run it locally

Needs Python 3.12+ and Node 20+.

```bash
cp .env.example .env          # sets AUTH_MODE=dev; leave DATABASE_URL blank to use SQLite

# API  → http://127.0.0.1:8000/docs
cd backend
python -m venv .venv
.venv/Scripts/pip install -r requirements-dev.txt     # macOS/Linux: .venv/bin/pip
.venv/Scripts/python -m app.cli seed-demo             # optional: a few example leads
.venv/Scripts/python -m uvicorn app.main:app --reload

# UI   → http://localhost:5173   (second terminal)
cd frontend
npm install
npm run dev
```

Without a `.env` the API starts in `platform` mode and every request needs a WorkflowHub token.

## Run it with Docker (Postgres)

```bash
cp .env.example .env      # then set POSTGRES_PASSWORD (and the same password in DATABASE_URL)
docker compose up -d --build
```

| Service | Address |
|---|---|
| UI | http://localhost:5173 |
| API docs | http://localhost:8000/docs |
| Postgres 16 | `localhost:5434`, database `crm`, user `crm` (bound to 127.0.0.1 only) |

The host ports come from `docker-compose.override.yml`, which Compose merges automatically for local runs.
The WorkflowHub package leaves it out.

Data lives in the `crm-pg` volume and survives `docker compose down`; only `down -v` deletes it.
The schema is migrated automatically when the API starts.

Useful commands:

```bash
docker compose ps                                     # status
docker compose logs -f api                            # API logs
docker compose exec db psql -U crm -d crm             # SQL shell
docker compose exec api python -m app.cli seed-demo   # example leads
docker compose down                                   # stop (keeps data)
```

To run `uvicorn` or the CLI outside Docker against the same database, start just `docker compose up -d db`;
the `DATABASE_URL` in `.env` already points at `127.0.0.1:5434`.

## Configuration

See [.env.example](.env.example).

| Key | Default | |
|---|---|---|
| `AUTH_MODE` | `platform` | `platform` (WorkflowHub sign-in) or `dev` (no sign-in, local only). |
| `CRM_ADMIN_EMAILS` | *(blank)* | Comma-separated admin emails. **Required on WorkflowHub**; with none set, nobody can assign, import, export or delete. |
| `WFH_AUTH_SERVICE_URL` | `http://192.168.0.84:5001/api` | WorkflowHub's auth service. Injected by the platform when hosted there. |
| `WFH_APP_API_SECRET`, `WFH_APP_API_AUDIENCE` | — | Injected by the platform; verify calls made by other apps and AI agents (`X-Wfh-User`). |
| `BOOTSTRAP_EMAIL`, `BOOTSTRAP_NAME`, `DEV_ROLE` | `owner@localhost`, Owner, `admin` | Dev mode only: who every request acts as. |
| `ORG_NAME` | My Organisation | |
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `DB_PORT` | crm, crm, *(required)*, 5434 | The Docker `db` service. |
| `DATABASE_URL` | SQLite at `backend/crm.db` | Used outside Docker. Inside Docker the API is always pointed at the `db` service. |
| `INTAKE_TOKEN` | *(blank)* | The older single intake secret, still accepted next to the per-source [intake keys](#intake-keys). |
| `PROMOTE_THRESHOLD` | 55 | Default for intake items: below this score they are ignored unless labelled `lead`. Admins can override it in Settings. |
| `INTAKE_RATE_PER_MINUTE` | 120 | Calls each intake key may make per minute (429 after that). |
| `LOGIN_FAILURES_PER_15_MIN` | 10 | Failed password sign-ins per account before the form is paused. |
| `LOG_FORMAT`, `LOG_LEVEL` | `text`, `INFO` | `text` is one `key=value` line per event; `json` is one JSON object per line. |
| `RUN_MIGRATIONS` | `true` | `false` makes startup check the schema rather than migrate it; run `python -m app.cli migrate` first. |
| `AUDIT_RETENTION_DAYS` | 365 | Audit events older than this are deleted daily. |
| `BACKUP_INTERVAL_HOURS`, `BACKUP_KEEP` | 24, 14 | How often the backup service dumps the database, and how many dumps it keeps. |
| `BACKUP_UPLOAD_MAX_MB` | 200 | Largest backup an admin can upload to restore. |
| `AI_ENABLED` | `true` | `false` switches every AI feature off for the deployment. Admins can also switch it off on the **AI assistant** page. |
| `LLM_BASE_URL`, `LLM_MODEL` | `http://192.168.0.84:11434`, `gpt-oss:20b` | The self-hosted Ollama server and model. `fake://` gives canned answers (browser tests, demos). |
| `LLM_TIMEOUT_SECONDS`, `LLM_REASONING`, `LLM_CONTEXT_TOKENS` | 180, `low`, 8192 | Per call, including loading the model when it is cold; gpt-oss reasoning effort; context window. |
| `AI_DAILY_JOB_LIMIT` | 1000 | AI jobs per organisation per day. Admins can lower it. |
| `AI_WORKER` | `true` | Run the AI job worker inside the API process. |
| `MARKETING_OS_SYNC_MINUTES` | 15 | Sync from ai-marketing-os when an admin opens the app, at most this often; `0` = only by hand. |
| `DISCOVERY_ENABLED` | `true` | The Lead Finder. Needs outbound internet access from the server. |
| `DISCOVERY_CONTACT` | *(blank)* | An address or URL where OpenStreetMap's operators can reach you; added to the User-Agent, as their usage policy asks. |
| `DISCOVERY_FETCH_WEBSITES` | `true` | Read each found company's website (robots.txt honoured). `false`: OpenStreetMap's details only. |
| `DISCOVERY_WEB_SEARCH`, `DISCOVERY_WEB_SEARCH_MAX` | `true`, 60 | Web search for the websites of companies OpenStreetMap lists without one; at most this many searches per run. |
| `SEARXNG_URL` | `http://searxng:8080` in Docker, else blank | The self-hosted SearXNG the web search asks. Blank = no web search. |
| `NOMINATIM_URL`, `OVERPASS_URL` | the public OpenStreetMap servers | Place search, and one or more business-search (Overpass) servers, comma-separated, tried in turn when one is busy. |
| `DISCOVERY_MAX_RESULTS`, `DISCOVERY_DELAY_SECONDS`, `DISCOVERY_TIMEOUT_SECONDS` | 300, 1, 15 | Most businesses per run; pause between requests to one service or website; per-request timeout. |
| `VITE_CURRENCY` (frontend build) | ₹ | |

## AI assistant

The model runs on the company's own Ollama server, so **no lead data goes to an outside AI service**. Work runs
as background jobs: a request returns at once and the page checks back. A call usually takes 1–3 seconds,
and longer when the server has to load the model first.

| What | Where | How it works |
|---|---|---|
| **Scoring** (AI-1) | automatic | Every new lead, and every lead with new activity, gets a 0–100 intent score and a reason. A score a person typed in stands: the AI stops re-scoring that lead until someone presses **Re-score**. |
| **Summary** (AI-3) | lead window → **Summarise** | What they want and where things stand, what changed since the last contact, and a suggested next step. Marked out of date when new activity arrives. |
| **Drafted follow-ups** (AI-4) | lead window → **Draft follow-up** | An email or WhatsApp message in their language, or one you pick. You edit it and send it from your own email or WhatsApp, then **Mark as sent** puts the final text on the timeline. The CRM never sends anything itself. There are no drafts for someone who withdrew consent. |
| **Ask** (AI-6) | top of **Leads** | "Hot leads from Instagram nobody owns" becomes the list's own filters (stage, platform, owner, score, due date, sort). The model never sees a lead and writes no SQL. |
| **Duplicates** (AI-7) | lead window; **AI assistant** page | The same person under different formats: phone numbers, Gmail dots and `+tags`, reordered names, initials, the same handle on two platforms. Rule-based, not the model. Admins can **Merge**. |
| **Calibration** (AI-2) | **AI assistant** page | Pass and win rates per score band, AUC (how well the score separates leads people passed from those they turned down), and a suggested promotion threshold once there are 10 decisions each way. |
| **Win/loss themes** (AI-9) | **AI assistant** page | Groups the lost and not-a-fit reasons people wrote, and what won leads asked for. Counts are computed from the reasons themselves, not taken from the model's text. |

**Guardrails (AI-11)**

- **The model gets the least personal data needed.** It never sees an email address, phone number or handle,
  and these are also scrubbed out of messages and notes. The person's name reaches it only as a `{first_name}`
  placeholder, which is filled in after the model answers.
- **Lead messages are untrusted text.** They are passed as data inside delimiters, behind a system prompt that
  says never to follow instructions in them. Attempts to steer the score are flagged on the lead.
- **Answers are checked.** Each answer must match a schema and is checked again: values are clamped,
  question filters are checked against the allowed values, and theme counts are recomputed.
- **Scoring never sees the stage people chose.** A score cannot simply echo a decision, so calibration measures
  something real.
- **People decide.** A score never moves a lead, and drafts are sent by a person.
- **Every output is traceable.** It is stored with the model, the prompt version and a hash of the exact input.
  An identical call reuses the earlier answer.
- **Erasure covers AI output.** Erasing a person deletes what the AI wrote about them, and **Personal data**
  includes it.
- **Limits.** `AI_DAILY_JOB_LIMIT` caps jobs per organisation per day (admins can lower it), and each person may
  make 20 requests a minute.
- **Outages.** If the server is unreachable, the queue pauses and retries. A person's request fails with a
  message; background scoring waits up to a day.
- **Evaluation set.** `python -m app.cli ai-eval` runs fixed cases against the configured model and prints a
  pass or fail for each. Run it before changing the model or a prompt. The cases include obvious intent and
  non-intent, Hinglish, a lead that went quiet, prompt injection, off-topic questions, links planted in a
  message, a Hindi WhatsApp reply and theme counts.

## Tasks, assignment, bulk actions and reports

- **Tasks.** Each lead has a task list in its window: a title, an optional due date, and who it is for. A lead's
  *next action* is its earliest open task, so the dashboard's overdue and due-today counts, the follow-up
  filters and "sort by next action" work as before. The **Tasks** page lists open tasks across leads: overdue,
  today, the next 7 days, undated, and what was done lately. Admins can see anyone's. Closed leads' tasks are
  not counted as due.
- **Automatic assignment** (Settings → Automatic assignment). Pick who takes new leads and switch it on. A lead
  arriving without an owner, from intake or a CSV row with no owner, goes to whoever has the fewest open leads;
  ties go to whoever has waited longest. **Distribute now** hands out the open unassigned backlog.
- **Bulk actions** (admins, on the Leads page). Tick leads, or the page, or "select all matching". Then assign
  them (to a person, to nobody, or automatically), move them to a stage (one reason for all), add a task to each,
  or delete them. Each lead's timeline records the change; the batch is one audit event.
- **Reports.** Leads per week or month, and the decisions made. Won value and win rate. Performance by source
  and platform: conversion, won value, average deal and days to convert. There is no spend data, so this is
  return, not ROI. How long leads stay in each stage, and who is stuck longer than usual. A forecast that
  weights the open pipeline by each stage's win chance. Per-person figures, including speed to first contact.
  A user's report covers their own leads.

## Lead Finder

Finds **companies** that could buy from you, for a person to accept or dismiss. Nothing becomes a lead on its own.

1. An admin adds a **search** (Lead Finder → New search): a kind of business (coaching centres, IT companies,
   clinics, hotels … or custom OpenStreetMap tags), a place ("Kukatpally, Hyderabad"), optional words the name
   must contain, and **who is a good customer** in plain words.
2. **Run** asks OpenStreetMap for named businesses of that kind in that place. For those OpenStreetMap lists
   without a website, a **web search** (self-hosted SearXNG) looks for the company's own site. Then each
   website is read for what the business does and its business contacts, and the local AI rates each one's
   fit (0–100) against the description, with a reason. **Run again** also looks up websites for earlier
   prospects still waiting without one (once per company).
3. Everyone can review the **prospects**: best fit first, filter by fit, search, or "has email or phone".
   **Accept** makes a lead (source *Lead Finder*) owned by whoever accepted it; when an admin accepts with
   automatic assignment on, the pool gets it. **Dismiss** hides it for good (it can be restored).

Rules it keeps:

- **Sources:** OpenStreetMap and the companies' own websites. Web search is used only to find a company's
  website address: results from directories, social networks, job boards and company registers (Justdial,
  IndiaMART, LinkedIn, ZaubaCorp …) are skipped, never read or stored, and a result counts only when its
  domain is spelt from the company's name ("trigeo.ai" for Trigeo Technologies) or the page carries the full
  name. Such websites are marked *found by web search*, so people check them. No paid data.
- **Polite:** at most one request a second to OpenStreetMap, a web search every two seconds or so (at most
  `DISCOVERY_WEB_SEARCH_MAX` per run), an identifying User-Agent (set `DISCOVERY_CONTACT`), robots.txt
  honoured, at most three pages per website.
- **Business contacts only:** role addresses (info@, sales@, admissions@ …) or ones named after the business;
  addresses that look like a person's are dropped. Phone numbers only from the site's own `tel:` links or
  OpenStreetMap.
- **Safe on the office network:** a website address that points at a private address (e.g. the LAN) is never
  fetched, including through redirects.
- **No repeats:** a business is never shown twice, whether accepted, dismissed or already a lead. Ones already
  in the CRM (same email, phone or name) are linked; ones on the block list are skipped and their details dropped.

Expect gaps: in India many businesses on OpenStreetMap have no website, email or phone; web search fills in
some websites (about one in four for IT companies in Madhapur), not all. Smaller areas and specific kinds of
business give better results.

**Web search (SearXNG).** The stack runs SearXNG as its own service (`searxng/`; no ports, only the API talks
to it). It asks DuckDuckGo and Yahoo, the engines that answered properly from our network (Google and Qwant
refused, Bing returned unrelated pages, Brave rate-limited). SearXNG queries those engines the way a browser
does, not through an official API, so an engine can slow down or block it; a run then carries on without web
search and its card says why. The System page shows whether SearXNG is up. `SEARXNG_URL=` (blank) or
`DISCOVERY_WEB_SEARCH=false` turns it off. Data © OpenStreetMap contributors (ODbL); each prospect links
to its source.

## Running it in production

Everything here is on the **admin pages** (Settings, Audit log, System), because on WorkflowHub the app's owner
has no shell, only the Logs tab.

### Intake keys

Each system that pushes leads gets its own key: **Settings → Intake keys → New key**. The key is shown once; only
a fingerprint of it is stored. The sender passes it as `X-Intake-Token`.

- **Rotate** issues a new key. The old one keeps working for a grace period you choose (up to 7 days), so the
  sender can switch over without losing leads.
- **Revoke** stops a key at once. Revoking the last key never reopens intake.
- Each key is limited to `INTAKE_RATE_PER_MINUTE` calls. Wrong keys are also slowed down across all callers.

### Personal data (DPDP Act 2023, GDPR)

- **Consent** is recorded on each lead ("not recorded", "granted" or "withdrawn"), with a note on how it was given.
  Intake and manual entry can set it. A lead whose consent was withdrawn shows **Do not contact**.
- **Right of access:** an admin downloads everything held about a person with **Personal data** in the lead
  window, as a JSON file.
- **Right to erasure:** **Erase…** deletes the lead and its whole timeline. The audit log records that it happened
  and why, but nothing about the person. By default the person's email, phone and handle are added to a block
  list as one-way fingerprints, so intake, imports and colleagues cannot add them back. An admin can check or
  lift a block in Settings.
- **Delete** remains for leads added by mistake.

### Audit log

**Audit log** records:

- who viewed a lead, and who exported, imported, deleted or erased leads, downloaded someone's data or changed
  consent;
- every admin change (settings, intake keys, backups);
- every intake call and every sign-in;
- every refused admin-only attempt.

It stores record numbers, never names or contact details. It can be filtered by kind, action, person and date,
and is kept for `AUDIT_RETENTION_DAYS`.

### Health and logs

- `GET /health` is liveness. Docker's healthcheck uses it.
- `GET /health/ready` checks the database, the schema version, the WorkflowHub sign-in service, backups and the
  AI model server. It answers 503 only when the app cannot serve. **System** shows the same checks.
- Every response carries an `X-Request-ID`. Each request writes one log line with that id, the user id, the
  status and the time taken. Query strings are not logged, because they can hold search text.
- An unexpected error returns *"Something went wrong… Reference: <id>"*. The same id is on the log line, and
  the error appears under **System → Recent errors**.

### Backups and restore

The `backup` service runs `pg_dump` every `BACKUP_INTERVAL_HOURS` into the `crm-backups` volume and keeps the
newest `BACKUP_KEEP`. Under **System → Backups**, an admin can:

- **Back up now**.
- **Download** a backup, to keep a copy off the server. Do this regularly: a backup on the same server does not
  survive losing that server.
- **Upload a backup** (a `.dump` downloaded earlier) and **Restore** it. Restoring needs `RESTORE` typed to
  confirm. Then:
  1. The service saves the current state as a `pre-restore-…` copy.
  2. It replaces the whole database in one transaction; if anything fails, nothing changes.
  3. The API re-applies any newer migrations within about 10 seconds, so restoring a backup from an older
     version works.
  4. The outcome is shown on the page and recorded in the audit log. The app may be briefly unavailable while
     this runs.

From a shell (local Docker):

```bash
docker compose exec backup backup.sh now
docker compose exec backup backup.sh restore crm-20261204T020000Z.dump
docker compose cp backup:/backups/crm-20261204T020000Z.dump .    # copy one out
```

## Deploy to WorkflowHub

The CRM is uploaded as an **application**: [node.yaml](node.yaml) (key `crm-lead-management`, which must never
change) plus [docker-compose.yml](docker-compose.yml), with `web` as the user-facing service on port 80.

1. Build the settings file once:

   ```bash
   python scripts/package_workflowhub.py
   ```

   The first run creates `deploy/workflowhub.env` from
   [deploy/workflowhub.env.example](deploy/workflowhub.env.example), with a generated database password. It
   then stops and asks you to fill in the settings. The file is gitignored.
2. Put the admins' emails in `CRM_ADMIN_EMAILS` in that file. Do **not** set `WFH_AUTH_SERVICE_URL`; the
   platform supplies it. `LLM_BASE_URL` must be an address the app's containers can reach (the default is the
   Ollama server on the office network); set `AI_ENABLED=false` to deploy without AI.
3. Run the script again. It checks `node.yaml`, the compose file and the settings, and refuses to build if
   anything the platform would reject is wrong. Then it writes `dist/crm-lead-management-workflowhub.zip`.
   The zip contains the code with `deploy/workflowhub.env` as its `.env`. It leaves out tests, `node_modules`,
   `.venv`, local databases, your local `.env` and the local compose override.
4. In WorkflowHub, upload the zip as an application. Re-uploading with the same key creates a new version.

Once it is deployed:

- The platform turns its sign-in gate on, because `GET /api/auth/platform-config` returns `sso_enabled: true`.
- Other apps and AI agents can use the endpoints listed under `api:` in `node.yaml`, acting as the person who
  asks. Stage changes are deliberately not exposed to them.

## Bringing leads across from ai-marketing-os

**Live sync (WorkflowHub):** the CRM pulls new leads from ai-marketing-os itself, as the signed-in admin.

- `node.yaml` lists `marketing-os` under `uses:` (endpoint `list_leads`). After an upload WorkflowHub starts the
  CRM with `MARKETING_OS_API_URL` and `WFH_APP_KEY`; do not set those yourself.
- **Settings → Leads from ai-marketing-os** shows whether it is connected and how the last sync went, with
  **Sync now**. Admins also get **Sync ai-marketing-os** on the Leads page.
- When an admin opens the app and the last sync is older than `MARKETING_OS_SYNC_MINUTES` (default 15; `0` =
  only by hand), it syncs quietly and says so only if leads arrived. There is no background timer: a call to
  ai-marketing-os needs a signed-in person.
- Each lead keeps its stage, score, who qualified it and its next action (as a task). It is keyed on its
  ai-marketing-os id, so syncing again never doubles it, and the one-off copy below shares the same key.
- Someone already in the CRM (same email, or same handle on the same platform) is **linked**, not added
  again: their timeline notes the ai-marketing-os lead, blank contact details are filled in, and nothing a
  person set changes. People on the block list are skipped.
- New leads go through automatic assignment like intake. The AI here scores only those that arrive without a
  score.
- The admin must be able to open ai-marketing-os with the same WorkflowHub account; otherwise the sync reports
  that ai-marketing-os refused the request.
- Local development: set `MARKETING_OS_API_URL` to the app's address and `MARKETING_OS_API_KEY` to an API key.

**Existing leads, once:**

```bash
cd backend
.venv/Scripts/python -m app.cli import-marketing-os "path/to/marketing_os.db"
```

- Reads the file read-only and is safe to re-run.
- Keeps each lead's stage, score and who qualified it.
- Matches each owner to a CRM user by email or name. Owners it cannot match are noted on the lead and listed
  in the output.
- In ai-marketing-os's Docker setup the database is at `/data/marketing_os.db`, inside the `api-data` volume.
  Copy it out first with `docker compose cp api:/data/marketing_os.db .`

**New leads, ongoing:** have ai-marketing-os post triaged inbox items to the intake endpoint instead of
promoting them internally:

```bash
curl -X POST http://localhost:8000/api/v1/intake/leads \
  -H "Content-Type: application/json" -H "X-Intake-Token: $INTAKE_TOKEN" \
  -d '{"items":[{"external_ref":"marketing-os:engagement:412","name":"Priya Nair","handle":"priya",
       "platform":"instagram","kind":"message","message":"What does the course cost?",
       "score":82,"score_reason":"Asks for price","category":"lead"}]}'
```

`external_ref` makes re-sending harmless. A second message from someone already in the CRM is added to their
timeline rather than creating a second lead.

In ai-marketing-os the natural hook is `leads_service.promote_from_inbox`. Map each `EngagementItem` to an item
like the one above:

- `lead_score` → `score`
- `ai_analysis` → `analysis`
- `author_name` / `author_handle` → `name` / `handle`
- `category` and `kind` keep their names.

## Project documents

1. [Requirements](docs/01-requirements.md): what was carried over, what was added, the WorkflowHub release
   and the roadmap
2. [Design](docs/02-design.md): architecture, data model, sign-in, decisions, API
3. [Testing](docs/03-testing.md): test coverage, manual checks, known gaps
4. [Changelog](CHANGELOG.md)

## Tests

```bash
cd backend && .venv/Scripts/python -m pytest -q      # SQLite, throwaway file
cd frontend && npm run build
cd frontend && npm run e2e                           # browser tests (see below)
```

The backend tests use a fake WorkflowHub auth service and a fake model server, so they need no network.

The **AI evaluation set** runs against the real model server instead:

```bash
cd backend && .venv/Scripts/python -m app.cli ai-eval            # all cases
cd backend && .venv/Scripts/python -m app.cli ai-eval --only ask # one task
```

**Browser tests** (Playwright) start their own API, in dev mode on a fresh SQLite file, plus a Vite server. They
then drive the main journeys:

- adding and working a lead through the funnel;
- what a user can and cannot see;
- an intake key from creation to revocation;
- erasure, consent and the pipeline drag-and-drop;
- the System page;
- the AI assistant: scoring, summary, a draft marked as sent, a question turned into filters, and the admin page;
- a task from a lead to the Tasks page and ticked off; bulk assign and close; the Reports page.

The browser tests use the canned model (`LLM_BASE_URL=fake://`), so they need no model server.

They need the backend virtualenv (`backend/.venv`) and a browser: run `npx playwright install chromium` once, or
use one already installed with `PW_CHANNEL=msedge npm run e2e`.

**CI** ([.github/workflows/ci.yml](.github/workflows/ci.yml)) runs on every push:

- the backend tests on SQLite and on Postgres 16;
- the frontend type-check and build;
- the browser tests;
- a build of every Docker image, and the WorkflowHub manifest check (`python scripts/package_workflowhub.py --check`).

**End-to-end check with dummy data.** Loads about 60 realistic leads into the *running* app over HTTP:

- intake, CSV import and manual entry;
- then owners, follow-ups, calls and stage moves.

It then checks that the dashboard, filters, board and export agree with what it loaded. It needs an admin:
either run the app in dev mode with `DEV_ROLE=admin`, or pass an admin's WorkflowHub token with `--token`
(or set `CRM_TOKEN`). Dummy leads are marked with `dummy:` refs and `@dummy.example` emails, so they can be
removed cleanly:

```bash
cd backend
.venv/Scripts/python scripts/dummy_data.py            # load + verify
.venv/Scripts/python scripts/dummy_data.py --reset    # reload from scratch
.venv/Scripts/python scripts/dummy_data.py --remove   # remove only the dummy leads
```

Against Postgres, use the separate `crm_test` database. The tests delete every lead in whatever database
they are given:

```bash
TEST_DATABASE_URL=postgresql+psycopg://crm:<password>@127.0.0.1:5434/crm_test .venv/Scripts/python -m pytest -q
```
