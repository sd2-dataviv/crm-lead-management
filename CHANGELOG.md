# Changelog

## 2.0.0 — unreleased (WorkflowHub release)

### Phase 5: Lead Finder

- A new **Lead Finder** page finds companies that could buy from you. Admins save searches (a kind of business,
  a place, who is a good customer) and run them; OpenStreetMap supplies the businesses, their own websites what
  they do and their business contacts, and the local AI rates each one's fit with a reason.
- Everyone reviews the prospects, best fit first, and accepts (it becomes their lead, source *Lead Finder*) or
  dismisses them, one at a time or in bulk. Nothing becomes a lead on its own, and nothing is shown twice.
- Only business contacts are kept (info@, sales@ …, or addresses named after the business). Websites are read
  only where robots.txt allows, and never at an address on a private network. Businesses already in the CRM
  are linked; ones on the block list are skipped.
- A business mapped twice on OpenStreetMap shows once. Without website text the AI's fit is capped at 60, so
  companies known only by name never outrank ones whose website was read. Several public OpenStreetMap search
  servers are tried in turn when one is busy.
- Migration `0006` adds the `prospect_searches` and `prospects` tables. New settings: `DISCOVERY_ENABLED`,
  `DISCOVERY_CONTACT`, `DISCOVERY_FETCH_WEBSITES`, `NOMINATIM_URL`, `OVERPASS_URL` and limits.

### Lead Finder: web search (self-hosted SearXNG)

- Companies OpenStreetMap lists without a website get a web search for their own site, which is then read like
  any other. A new `searxng` service in the stack (no ports) asks DuckDuckGo and Yahoo. Directory, social and
  register results are skipped; a result counts only when its domain is spelt from the company's name or the
  page carries the full name. Such websites are marked *found by web search*.
- **Run again** also looks up earlier prospects still waiting without a website, once per company, and has
  the AI rate the ones that got one again.
- If SearXNG is down or an engine blocks it, the run carries on without it and says why. The System page
  checks it. New settings: `SEARXNG_URL`, `DISCOVERY_WEB_SEARCH`, `DISCOVERY_WEB_SEARCH_MAX`.

### Leads from ai-marketing-os, live

- The CRM pulls new leads from ai-marketing-os over WorkflowHub (`uses: marketing-os` in `node.yaml`), as the
  signed-in admin. **Settings → Leads from ai-marketing-os** shows the connection and last sync, with
  **Sync now**; admins also have **Sync ai-marketing-os** on the Leads page. It also syncs when an admin opens
  the app, at most every `MARKETING_OS_SYNC_MINUTES` (default 15).
- Leads keep their stage, score, qualifier and next action (as a task), and are never brought in twice — also
  not after the one-off file copy. People already in the CRM are linked rather than doubled; erased people are
  skipped. New leads go through automatic assignment; only unscored ones are scored by the AI here.
- Every sync, failed ones included, is in the audit log as `marketing_os.sync`.
- Fixed: sorting oldest first listed a batch of leads with the same timestamp newest first.

### Phase 4: tasks, assignment, bulk actions and reports

**Tasks**
- Each lead has a **task list**: title, due date, who it is for; tick off, reopen, reschedule, hand over, remove.
  It replaces the single next action. The lead's next action is now its earliest open task, so follow-up
  counts, filters and sorting work as before.
- A **Tasks** page across leads: overdue, today, next 7 days, no date, done lately. Admins can see anyone's.
- Reassigning a lead hands its open tasks to the new owner. Migration `0005` turns existing next actions into
  tasks.

**Automatic assignment**
- Admins choose who takes new leads and switch it on. Unassigned leads from intake or CSV go to whoever has
  the fewest open leads. **Distribute now** hands out the backlog.

**Bulk actions** (admins)
- Select leads on the Leads page, or all matching the filters. Assign (to a person, nobody, or automatically),
  move to a stage with one reason, add a task, or delete. All or nothing; each lead's timeline records it; one
  audit event per batch.

**Reports**
- A new **Reports** page with:
  - trends per week or month;
  - won value and win rate;
  - performance by source and platform;
  - time in stage, and leads stuck longer than usual;
  - a forecast weighted by each stage's win chance;
  - per-person figures, including speed to first contact.
- A user sees their own leads.

**API:** `/leads/{id}/tasks`, `/tasks`, `/leads/ids`, `/leads/bulk`, `/assignment`, `/assignment/distribute`,
`/reports`. Intake and CSV import results report `auto_assigned`.

### Phase 3: AI assistant

Runs on a self-hosted model (`gpt-oss:20b` on Ollama, on the local network). No paid APIs, and nothing leaves
the network.

**Features**
- **Scoring** of every new lead, and again after new activity, with a one-line reason. A score set by a person
  stands until someone asks for a re-score.
- **Calibration** (admin): how often each score band went on to qualify and convert, how well the score
  separates wins from losses, and a suggested threshold.
- **Lead summary**, with what changed since the last contact and a suggested next step.
- **Follow-up drafts** for email, WhatsApp or DM, in a chosen language. A person edits, copies or opens the
  draft in their mail or WhatsApp and marks it sent, which logs it. Nothing is sent automatically. No drafts
  for someone who withdrew consent.
- **Ask in plain English** on the Leads page ("my overdue leads from Instagram"). The question becomes ordinary
  filters, shown and editable. All list filters now live in the URL.
- **Likely duplicates** (rule-based, not the model): phone formats, Gmail dots and `+tags`, reordered names,
  initials, the same handle on another platform. Admins merge them.
- **Win/loss themes** (admin) from the reasons people gave, with counts and links to the leads.
- A new admin page, **AI assistant**: on/off switches, a daily limit, scoring of the backlog, recent jobs.

**Guardrails**
- Email, phone and handle are never sent to the model, and are removed from notes. Names are replaced too;
  drafts use placeholders filled in afterwards.
- Lead text is passed as data, with instructions to ignore anything in it that asks the AI to do something. An
  attempt is flagged on the lead.
- Every answer is checked against a schema and ranges before it is used. Scoring does not see the stage.
- A queue in the database runs the work in the background. If the model server is down, the queue pauses and
  retries; people see a clear message. There is a daily limit per organisation and a per-person rate limit.
- Erasure removes the AI's work on a lead, and a personal-data download includes it.

**Operations**
- New settings: `AI_ENABLED`, `LLM_BASE_URL`, `LLM_MODEL`, `LLM_TIMEOUT_SECONDS`, `LLM_REASONING`,
  `LLM_CONTEXT_TOKENS`, `AI_DAILY_JOB_LIMIT`, `AI_WORKER`.
- `/health/ready` reports the model server (degraded, never down).
- `python -m app.cli ai-eval` runs 20 evaluation cases against the real model.
- Migration `0004` adds the `ai_jobs` table and the AI columns on leads and organisations.
- The timeline gains a **Message** kind (WhatsApp or DM).

### Phase 2: production basics

**Intake**
- Per-source **intake keys**, created by admins in Settings: shown once, stored hashed, rotated with a grace
  period, revocable.
- The `INTAKE_TOKEN` setting is still accepted, so existing senders keep working.
- Rate limits per key, and for failed password sign-ins per account.

**Personal data (DPDP Act 2023, GDPR)**
- **Consent** on each lead, with a "Do not contact" warning when withdrawn.
- Admins can download a person's data as JSON.
- **Erase** (for a person's request) records the reason and by default blocks re-adding through one-way
  fingerprints. Admins can check or lift a block.

**Audit log**
- Records lead views, exports, imports, deletions, erasures, data downloads, consent and assignment changes,
  intake calls, sign-ins, refused admin-only attempts, and all settings, key and backup actions.
- Never stores personal data. Filterable, and kept 365 days by default.

**Admin pages:** Settings, Audit log and System (health checks, recent errors, backups).

**Backups**
- A new `backup` service runs a scheduled `pg_dump`.
- Admins can back up now, download, upload and restore from the System page.
- A restore saves the current state first and runs in one transaction, and the API re-applies newer migrations
  afterwards.

**Operations**
- One `key=value` (or JSON) log line per request, with a request id that is also returned to the caller.
- Unexpected errors answer with a reference.
- `/health/ready` checks the database, schema, sign-in service and backups.
- Migrations run under a Postgres advisory lock, with `RUN_MIGRATIONS=false` for a separate migration step.

**Testing and CI**
- Playwright browser tests of seven main journeys.
- GitHub Actions runs:
  - the backend tests on SQLite and Postgres;
  - the frontend build;
  - the browser tests;
  - the Docker image build and the WorkflowHub manifest check.

**Dev mode:** an "Act as" switch to see the app as another person.

**Fixed**
- Migrations on SQLite could delete timeline rows when rebuilding a table (foreign keys cascaded). Postgres was
  not affected.
- nginx now proxies `/health/ready`, and allows large backup uploads.

### Phase 1: sign-in and roles

**Sign-in and roles**
- Sign-in comes from WorkflowHub. Opened from the platform, people are signed in automatically; opened
  directly, they get a form that checks their WorkflowHub email and password. Every token is checked with the
  platform's auth service. Failures are refused, never let through.
- Two roles. **Admins**, listed in `CRM_ADMIN_EMAILS`, see every lead and can assign owners, delete leads,
  import and export CSV, and change settings. **Users** see only leads they created or that are assigned to
  them.
- Calls from other WorkflowHub apps and AI agents (`X-Wfh-User`) are verified, and act as the person asking.
- `AUTH_MODE=dev` keeps the old no-sign-in behaviour for local development, with a banner and a startup warning.

**Changed**
- A lead's owner is now a person who has signed in, chosen from a list, rather than free text.
  - Migration `0002` matches existing owner names to people.
  - Names it cannot match are kept in the lead's notes.
  - CSV import and the ai-marketing-os migration match owners the same way, and report the names they could
    not match.
- Leads arriving through intake start unassigned, for an admin to hand out.
- Intake is off unless `INTAKE_TOKEN` is set (except in dev mode). Before, a blank token left it open.
- Adding a lead that duplicates one you cannot see is still refused, but no longer reveals that lead.
- `GET /api/v1/auth/me` moved to `GET /api/auth/me`.

**Packaging**
- `node.yaml` and a WorkflowHub-compliant `docker-compose.yml`. Host ports for local runs moved to
  `docker-compose.override.yml`.
- `scripts/package_workflowhub.py` validates the manifests and settings, then builds the upload zip.
- nginx adds security headers and serves `index.html` uncompressed, for the platform's script injection.
- `node.yaml` exposes reading leads, adding leads and logging activity to AI agents. Stage changes are not
  exposed.

**Fixed**
- `httpx` is now a runtime dependency.

## 1.0.0 — 2026-12-03

First release, extracted from the Leads module of ai-marketing-os.

**Kept from ai-marketing-os:** the lead record, the six-stage funnel, "the AI scores, a human qualifies",
the promotion threshold and same-person merge rule, and the visual design system.

**Added**
- Pipeline board with drag-and-drop between stages.
- Activity timeline per lead: notes, calls, emails, meetings, plus every edit, stage change and merge with who made it.
- Follow-up due dates, overdue/due-today tracking and a dashboard.
- Intake API for other systems to push leads (replaces reading ai-marketing-os's inbox table directly).
- CSV import with header aliases and per-row errors; server-side CSV export of the full filtered list.
- One-off migration command for existing ai-marketing-os leads.
- Duplicate warning on manual entry; company field; lost reason; converted date.
- Paging, sorting and more filters on the list.

**Fixed relative to the original**
- A reason to disqualify was enforced only in the browser; it is now enforced by the API, and also required for "lost".
- Qualification rate fell whenever a qualified lead moved on to "contacted"; it now counts every reviewed lead.
- The list stopped at 500 rows and CSV export only contained the rows on screen.
- Search treated `%` and `_` as wildcards; exported cells could run as spreadsheet formulas.
- Leads with the same handle on different platforms were merged into one.
- A failed startup migration was logged and ignored.
