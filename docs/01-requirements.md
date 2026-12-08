# 1. Requirements

## Background

`ai-marketing-os` contains a Leads module: inbox triage scores each comment or DM for buying intent, the
promising ones become leads, and a marketer qualifies them. It is one screen inside a large marketing app, it
can only receive leads from that app's own inbox, and it stops at a status change — there is no follow-up
tracking, no history of who did what to a lead, and no way to load leads from anywhere else.

This project lifts that module out into a standalone CRM for lead management.

## What is carried over from ai-marketing-os

| Kept | Source |
|---|---|
| The lead record: contact fields, platform, source, message, interest, score + reason, owner, notes, next action, value | `backend/app/models/engagement.py` · `Lead` |
| The funnel: new → qualified → contacted → converted, plus disqualified and lost | `models/enums.py` · `LeadStatus` |
| **The AI scores, a human qualifies.** A score never changes a status; every qualification records who made it | `services/leads_service.py` |
| Promotion rule: triage label `lead`, or intent score ≥ 55 | `PROMOTE_THRESHOLD` |
| Same person, second message → attach to the existing lead, raise its score if higher | `promote_from_inbox` |
| Rates reported as "not yet" rather than 0% when nothing has been reviewed | `summary()` |
| The visual design system (tokens, light/dark themes, card/chip/button styles) | `frontend/src/index.css`, `tailwind.config.js` |
| No login: acts as the `.env`-configured operator | `services/identity.py` |

## Functional requirements

| ID | Requirement |
|---|---|
| FR-1 | Create a lead by hand. Name is required; email, score (0–100) and value (≥ 0) are validated. |
| FR-2 | Warn on creating a probable duplicate (same email, or same handle on the same platform) and let the user open the existing lead or add anyway. |
| FR-3 | List leads with filters (stage, platform, source, owner/unassigned, minimum score, follow-up due), free-text search, sorting and paging. |
| FR-4 | Edit a lead's details; only changed fields are written. |
| FR-5 | Move a lead between stages. Disqualifying or marking lost **requires a reason**. Reopening clears the earlier judgement. |
| FR-6 | Every lead has a timeline: creation, edits, stage changes and merges are recorded automatically with who did them; users can log notes, calls, emails and meetings. Logging a call/email/meeting updates "last contacted". |
| FR-7 | Follow-ups: a next action with a due date; overdue and due-today counts on the dashboard; a follow-up filter on the list. Closed leads never show as due. |
| FR-8 | Pipeline board: one column per stage with count and value; drag a lead to move it (asking for a reason where required). |
| FR-9 | Dashboard: to-review count, qualification rate, conversion rate, open pipeline value, won value, funnel and source breakdowns, this week's follow-ups, hottest leads awaiting review. |
| FR-10 | Intake API: other systems (ai-marketing-os, web forms, automations) push inbound signals; the promotion rule decides which become leads. Re-sending the same item is harmless. Optional shared-secret header. |
| FR-11 | CSV import with tolerant header matching, per-row error reporting and duplicate skipping. |
| FR-12 | CSV export of every lead matching the current filters, safe to open in Excel. |
| FR-13 | One-off migration of existing leads out of an ai-marketing-os SQLite database, preserving their stage, score and who qualified them. |
| FR-14 | Delete a lead (with confirmation), removing its timeline. |

## Non-functional requirements

| ID | Requirement |
|---|---|
| NFR-1 | **Tenancy:** every query is scoped to the caller's organisation; another organisation's leads are invisible, including to duplicate detection and export. |
| NFR-2 | **Input safety:** field lengths match column widths; search treats `%` and `_` literally; exported cells cannot execute as spreadsheet formulas; uploads are capped at 2 MB / 5,000 rows. |
| NFR-3 | **Idempotency:** intake and the ai-marketing-os migration can be re-run without creating duplicates. |
| NFR-4 | **Portability:** SQLite by default, any SQLAlchemy URL (e.g. Postgres) via `DATABASE_URL`; schema managed by Alembic and applied automatically at startup. |
| NFR-5 | **Deployability:** runs with `uvicorn` + `npm run dev` locally, or `docker compose up`. |
| NFR-6 | **Usability:** light and dark themes; keyboard-reachable rows and dialogs; responsive down to a phone-width sidebar. |

## Out of scope (v1)

Stated when v1 was planned:

- Multi-user login and roles — the app still acts as one configured operator, as ai-marketing-os does.
  *(Addressed in v2 below: login and roles come from WorkflowHub.)*
- Sending email/SMS from the CRM, calendar sync, reminders by notification.
- Running the AI scoring model itself — scores arrive with the lead from the system that triaged it.

Also absent from v1, found in the post-release review:

| Area | Not in v1 |
|---|---|
| Records | Separate contacts, companies and deals (company is a text field and value sits on the lead); products, quotes, invoices. |
| Customisation | Custom fields, tags, saved views; more than one pipeline; editable stages (the six are fixed). |
| Follow-up | A task list per lead (only one next action + due date); assignment rules such as round-robin; owner is free text, not a user. *(All done in v2: owner in phase 1; tasks and least-loaded assignment in phase 4.)* |
| Bulk work | Bulk assign, bulk stage change, bulk delete; merging two existing leads by hand (merging happens only at intake). *(Done in v2: merging in phase 3; bulk actions in phase 4.)* |
| Channels | Gmail/Outlook sync, telephony, WhatsApp; a hosted web form (callers must build their own and post to intake). |
| Integrations | Outbound webhooks on change; Zapier/Make connectors; file attachments. |
| Reporting | Trends over time, source ROI, time-in-stage, forecasting — only the current-state dashboard exists. *(Done in phase 4, except ROI: no spend is recorded, so sources show return, not ROI.)* |
| Reach | Mobile app, languages other than English, more than one currency per deployment; creating or switching organisations from the UI. |
| Privacy (DPDP Act 2023, GDPR) | Consent records, per-person data export, erasure with an audit record, retention rules. |

## v2 — WorkflowHub release

The CRM will be hosted on **WorkflowHub** as an *application* (not a node), following the platform's
*User Guide*, *Building an Application for WorkflowHub* and the *Platform SSO checklist*. It is built and
uploaded only after the v2 development below is complete.

| ID | Requirement |
|---|---|
| WH-1 | **Sign-in comes from the platform.** A user already signed in to WorkflowHub is signed in to the CRM automatically (`#sso_token` / `window.__wfhSso` → `POST /api/auth/platform-session`). Every token is verified server-side against `WFH_AUTH_SERVICE_URL/tokens/details`; any failure is fail-closed (401). The CRM stores no passwords. |
| WH-2 | **Two roles: `user` and `admin`.** Who is who and what each may do is set out in the decisions below. |
| WH-3 | **Every action is attributed to the signed-in person** (timeline, "qualified by", owner), replacing the single `.env` operator. |
| WH-4 | `GET /api/auth/platform-config` answers `{"sso_enabled": true}` so the platform switches its gate on. |
| WH-5 | Opened outside the platform, the CRM shows a sign-in form that checks the **platform** email + password (`WFH_AUTH_SERVICE_URL/users/login`). |
| WH-6 | **Upload format:** `node.yaml` (key `crm-lead-management`, `entrypoint.port: 80`, no `path`) and a `docker-compose.yml` the platform accepts: user-facing service named `web`, only the compose keys the platform keeps (`build`/`image`, `command`, `entrypoint`, `environment`/`env_file`, `ports`, `depends_on`, `healthcheck`, `restart`, named volumes), container ports only, database publishes no port, named volume, healthchecks with `depends_on: service_healthy`, secrets via `env_file`, no folder mounts, no `networks`/`container_name`. |
| WH-7 | The browser calls the API by relative URL only (`/api/...`); nothing hard-codes a host or port. |
| WH-8 | Errors and start-up steps are printed to stdout so the platform's Logs tab shows them; tokens are never logged. |
| WH-9 | A packaging script produces the upload zip without `node_modules`, `.git`, `dist`, `.venv` or local databases (platform limits: 10,000 files, 500 MB). |
| WH-10 | Local development still works without the platform. |

**Decisions (agreed 2026-12-04)**

| Topic | Decision |
|---|---|
| Who is an admin | Email addresses listed in `CRM_ADMIN_EMAILS` (comma-separated, case-insensitive). Everyone else who signs in through the platform is a `user`. The role is recomputed on every request, so editing the list and restarting takes effect at once. The CRM keeps its own list because a platform token does not reliably say whether someone is an admin *of this app*. |
| What a user sees | Only leads they created or that are assigned to them. Admins see every lead. A lead outside a user's view answers 404, never 403, so its existence is not revealed. |
| Admin-only actions | Delete a lead; assign or reassign an owner; CSV import and export; change settings. A user's new lead is assigned to themselves. |
| Leads arriving through intake | Arrive unassigned, so only admins see them until an admin assigns them. |
| Duplicates a user cannot see | Adding a lead that matches someone else's is still refused (409), but the response does not reveal which lead it matched. |
| Owner | Now a reference to a signed-in user, not free text. On upgrade, existing owner text is matched to a user by name or email; unmatched names are kept in the lead's notes. CSV import and the ai-marketing-os migration match the same way and report names they could not match. |
| Agent access (AI-10) | `node.yaml` exposes listing, reading, adding leads and logging activity. Agents act as the person asking and see only what that person sees. Stage changes are not exposed: moving a lead stays a human decision. |
| Development and upload | All development (v2, production basics, AI) is done in this repository first; the package is uploaded to WorkflowHub afterwards. |

## Roadmap to production

### Must fix before real users or real customer data

| Gap | v1 today | Needed |
|---|---|---|
| Authentication | None — anyone reaching the port can read, export or delete every lead. | WH-1 – WH-5. **Done in v2.** |
| Authorisation | One operator. | Roles and lead visibility (WH-2). **Done in v2.** |
| Intake security | One shared token; blank means open. | Per-source keys, rotation, rate limiting. **Done in v2 (phase 2).** |
| Transport | nginx on plain HTTP. | HTTPS (provided by WorkflowHub), security headers. **Headers done in v2.** |
| Backups | Docker volume only. | Scheduled dumps and a tested restore. **Done in v2 (phase 2)**: download and off-server copies are up to the admin. |
| Observability | Plain logs, shallow `/health`. | Structured logs, error tracking, alerts. **Done in v2 (phase 2)**, except alerts: nothing notifies anyone yet, and problems show on the System page. |
| CI/CD | Tests run by hand. | Tests, type-check and image build on every push. **CI done in v2 (phase 2)**; deployment is still a manual upload. |
| Testing | 50 backend tests; no frontend, browser or load tests. | Browser tests of the main journeys; a load test at expected volume. **Browser tests done in v2 (phase 2)**; no load test yet. |
| Scale | Migrations at startup (unsafe with several replicas); intake and CSV import run inside the request; `LIKE` search. | Separate migration step, a job queue, full-text search. **Migration lock and optional separate step done in v2 (phase 2)**; the AI job queue is done (phase 3), though imports and intake still run inside the request; full-text search is still open. |
| Personal data | Plain storage, no access log. | Audit log of views/exports, consent and erasure (see Privacy above). **Done in v2 (phase 2)**; retention rules (auto-deleting old closed leads) are still open. |

**Phase 2 decisions (2026-12-04)**

| Topic | Decision |
|---|---|
| Intake keys | One key per sending system, created by an admin; only a SHA-256 is stored and the key is shown once. Rotation keeps the old key working for a chosen grace period (0–7 days). The `INTAKE_TOKEN` setting is still accepted, so existing senders keep working. A key that is sent must be valid, even in dev mode. |
| Rate limits | Per intake key, and per account for failed password sign-ins, held in memory. They are not per IP address: behind WorkflowHub's gateway and nginx, the address the API sees cannot be trusted. |
| Audit log | Records access (lead views, exports, personal-data downloads), destructive actions, admin changes, intake calls, sign-ins and refused admin-only attempts. It holds ids, counts and settings, never a person's details, so erasure leaves nothing behind in it. Kept 365 days by default. |
| Erasure vs delete | **Erase** is for a person's request: it requires a reason, is audited, and by default blocks re-adding through one-way fingerprints of the email, phone and handle. **Delete** is for mistakes. An admin can lift a block. |
| Backups | A sidecar service on the same Postgres image runs `pg_dump`. The app owner has no shell on WorkflowHub, so admins download, upload and restore from the System page. A restore first saves the current state, then replaces the whole schema in one transaction, and the API re-applies newer migrations. |
| Logs | One line per event on stdout, `key=value` by default (`json` optional), with a request id on every line and response. Query strings are never logged. |
| Health | `/health` is liveness. `/health/ready` checks the database and schema (503 if either fails), plus the sign-in service and backups (reported as "degraded"). |

### AI capabilities

The rule stays: **the AI scores, a human qualifies.** Nothing the AI produces moves a lead or is sent to a
customer without a person.

| # | Capability | Status |
|---|---|---|
| AI-1 | In-house scoring with an LLM: score + reason at creation, re-scored when new activity arrives. | **Done (phase 3)** |
| AI-2 | Calibration from the human decisions v1 already records: does the score predict qualification and conversion; tune `PROMOTE_THRESHOLD`; show accuracy over time. | **Done (phase 3)** |
| AI-3 | Lead summary and "what changed since last contact". | **Done (phase 3)** |
| AI-4 | Drafted follow-ups (email / WhatsApp, in the lead's language) that a person reviews and sends. | **Done (phase 3)** |
| AI-5 | Call transcription and summary, logged to the timeline. | Deferred |
| AI-6 | Plain-English questions over the pipeline, translated into the existing list filters (not raw SQL). | **Done (phase 3)** |
| AI-7 | Fuzzy duplicate detection (name variants, phone formats). | **Done (phase 3)** |
| AI-8 | Enrichment: company, role and size from the email domain or profile. | Partly, for companies the Lead Finder finds (phase 5): what the company does and its industry from its own website. Enriching existing leads is still deferred. |
| AI-9 | Win/loss themes from the required lost / disqualified reasons. | **Done (phase 3)** |
| AI-10 | Agent access: expose selected endpoints to AI agents (WorkflowHub `api:` section / MCP). | **Done (phase 1)** |
| AI-11 | Guardrails for all of the above: record model and prompt per output, prompt-injection defence (lead messages are untrusted text), PII redaction before any provider call, per-organisation cost limits, an evaluation set, human approval before anything is sent. | **Done (phase 3)** |

**AI decisions (agreed 2026-12-04)**

- **Model:** the self-hosted Ollama server at `http://192.168.0.84:11434`, model `gpt-oss:20b`. No paid or
  external AI service; lead data never leaves the network. Configured as `LLM_BASE_URL` / `LLM_MODEL`.
- **Run as background jobs.** A structured call took about 16 seconds when measured, so no request waits on
  the model. Results are stored with the model name and prompt version (AI-11) and shown when ready.
- **In scope:** AI-1, AI-2, AI-3, AI-4, AI-6, AI-7, AI-9, AI-11. AI-10 is done (see decisions above).
- **Deferred:** AI-5 (call transcription) and AI-8 (enrichment).

**Phase 3 decisions (2026-12-04)**

| Topic | Decision |
|---|---|
| Speed | Measured on the server: 1–3 s per call once the model is loaded (61 leads scored in about 100 s), 15–90 s when it has to load first. The server is shared with other models, so the queue design stays. People's requests jump ahead of background scoring. |
| What triggers scoring | A new lead (by hand, import or intake), a message merged into a lead, any logged activity, a draft marked as sent, and a merge. The AI's own timeline entries never trigger more work. Admins can switch automatic scoring off, or score the backlog. |
| A person's score | A score typed in by a person stands. Automatic re-scoring skips that lead until someone presses **Re-score**. |
| What scoring sees | The evidence: their message, interest, notes and timeline. It does **not** see the stage people chose or stage changes, so the score cannot echo a decision, and calibration measures something real. On the dummy data, removing this leak took the AUC from 0.87 to 0.56. |
| Personal data in prompts | Never email, phone or handle. Names reach the model only as placeholders (filled in afterwards), and contact details are scrubbed from free text. The server is self-hosted, so this is defence in depth. |
| Drafts | The CRM never sends. A person edits the draft, sends it from their own email or WhatsApp (with links that open them), and marks it sent, which puts the final text on the timeline. No drafts, and no "sent", when consent is withdrawn. Drafts see no stage and no deal value. |
| Questions (AI-6) | Answered as the lead list's own filters, checked against the allowed values. The model sees no lead. A user's question offers no colleagues as owners. |
| Duplicates (AI-7) | Rules, not the model: they are instant and explainable, and they send nobody's details anywhere. A near-identical name alone is not enough (Sneha ≠ Neha); it must come with a shared phone, email, handle or company. Merging is admin-only. The stricter consent wins, and the merged lead's intake reference is kept, so a re-sent item does not come back. |
| Themes (AI-9) | The model groups numbered reasons; counts and shares are computed from the numbers it returns. |
| Limits | `AI_DAILY_JOB_LIMIT` jobs per organisation per day (default 1000; admins can lower it), and 20 requests per person per minute. Automatic scoring stops quietly at the limit; a person's request is refused with a message. |
| Outage | The queue pauses (30 s, doubling to 5 min). A person's request fails after 2 tries with a message; background scoring waits up to a day. `/health/ready` reports the AI server as "degraded", never "down". |
| Records | Every job keeps the model, prompt version, input hash, tokens and time. An identical call reuses the earlier answer. Finished jobs are deleted after 180 days. Jobs about a lead are deleted with it, including on erasure, and are part of **Personal data**. |
| Evaluation | `python -m app.cli ai-eval`: 20 fixed cases across all five tasks, including prompt injection. All 20 pass on `gpt-oss:20b` with prompt versions score-v2, summary-v2, draft-v2, ask-v2 and themes-v1. |

## v2 phase 4 — working the pipeline

| ID | Requirement | Status |
|---|---|---|
| WP-1 | **Tasks per lead**: any number, each with a title, an optional due date and a person; tick off, reopen, reschedule, hand over, remove. A **Tasks** page lists open tasks across leads (overdue, today, next 7 days, no date, done lately). | **Done** |
| WP-2 | **Automatic assignment**: unassigned new leads go to the person in a chosen pool with the fewest open leads. Admins can distribute the open unassigned backlog at any time. | **Done** |
| WP-3 | **Bulk actions** on a selection of leads (or all matching the filters): assign (to a person, nobody, or automatically), move to a stage (one reason for all), add a task, delete. | **Done** |
| WP-4 | **Reports**: trends over time, performance by source and platform, time in stage with leads stuck longer than usual, a forecast weighted by each stage's win chance, and per-person figures. | **Done** |

| WP-5 | **Leads from ai-marketing-os, live**: new leads in ai-marketing-os (marketing-with-ai-v2) come into the CRM without a file copy, keeping stage, score and next action; never twice; people already here are linked; erased people stay out. Admins sync by hand or automatically on opening the app. | **Done** |

**Phase 4 decisions (agreed 2026-12-04)**

| Topic | Decision |
|---|---|
| Tasks vs next action | **Tasks replace the single next action.** A lead's next action and due date are its earliest open task, so the dashboard's follow-up counts, the due filters and sorting keep working. Existing next actions became tasks for the lead's owner. Sending `next_action` the old way (agents, imports) edits that first task. |
| Who gets a task | Someone who can see the lead. A user gives tasks to themselves or the lead's owner; an admin to anyone who can see the lead, or to nobody yet. When a lead changes hands, its open tasks go with it. |
| Assignment rule | **Least-loaded**: the fewest open (new, qualified, contacted) leads; ties go to whoever has waited longest for one. Off until an admin switches it on and picks the pool. Applies to intake and CSV rows without an owner; leads added by hand are not reassigned. |
| Bulk actions | **Admins only**, up to 1,000 leads at a time, all or nothing. Each lead's timeline records the change and who made it; the batch is one audit event. Deleting needs the count typed to confirm. |
| Reports | Admins see the organisation; a user sees the leads they can see. Win chances and "usual" stage times use the whole organisation's history (they are rates, not records), and say when there are too few examples (under 5). Win rate = converted ÷ (converted + lost). No marketing spend is recorded, so sources show return, not ROI. |

## v2 phase 5 — Lead Finder

| ID | Requirement | Status |
|---|---|---|
| LF-1 | **Saved searches** (admins): a kind of business (preset or OpenStreetMap tags), a place, optional name words, a plain-words description of a good customer, a result cap. Run, edit, remove. | **Done** |
| LF-2 | **Discovery** from OpenStreetMap: named businesses of that kind in the place, each linked to its source; never the same business twice. | **Done** |
| LF-3 | **Website reading**: what the business does, plus business contacts, from its own website; robots.txt honoured; never an address on a private network. | **Done** |
| LF-4 | **AI fit rating** (local model): 0–100 against the search's description, with a reason and the industry; website text treated as untrusted. | **Done** |
| LF-6 | **Web search for missing websites**: a company OpenStreetMap lists without a website gets one web search (self-hosted SearXNG) for its own site; directories and social networks are never taken for it; a website found this way is marked as such. Running again looks up earlier waiting prospects too, once each. | **Done** |
| LF-5 | **Review**: everyone sees prospects, best fit first, with filters. Accept (becomes a lead) or dismiss (hidden; can be restored), one at a time or in bulk. Already-a-lead and blocked businesses are recognised. | **Done** |

**Phase 5 decisions (agreed 2026-12-08)**

| Topic | Decision |
|---|---|
| What it looks for | **Companies (B2B)** with public business contacts, not named individuals. |
| Sources | **Free only:** OpenStreetMap (Nominatim to find the place, Overpass to find businesses) and each company's own website. No scraping of LinkedIn, Instagram or search-engine results; no paid data. |
| Web search (agreed 2026-12-08, after the first live run: 28 of 29 IT companies in Madhapur had no website on OpenStreetMap) | **Self-hosted SearXNG**, part of the stack, asking DuckDuckGo and Yahoo. Used only to find a company's own website address; the results pages and directory listings themselves are not read or stored. No paid search API. |
| Reaching the CRM | **A prospects queue.** A person accepts (it becomes a lead) or dismisses. Nothing becomes a lead on its own. |
| Who does what | Admins set up and run searches (they reach outside services). Everyone reviews prospects; an accepted prospect becomes the accepting person's lead, or goes to the pool when an admin accepts with automatic assignment on. |
| Personal data | Only business contacts are kept: role addresses or ones named after the business; addresses that look like a person's are dropped. A business on the block list is skipped and its contact details are not stored. |

