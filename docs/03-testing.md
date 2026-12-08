# 3. Testing

## Automated (backend)

```bash
cd backend
.venv/Scripts/python -m pytest -q      # Windows; .venv/bin/python on macOS/Linux
```

189 tests, about ten seconds. They pass on both SQLite and PostgreSQL 16. For Postgres, set
`TEST_DATABASE_URL` to a throwaway database such as `crm_test`.

- The suite builds its database **through the real Alembic migrations**, not `create_all`.
  `test_models_and_migrations_agree` fails if a model changes without a matching migration.
- WorkflowHub's auth service is replaced by a fake that knows three tokens: one admin and two users. The
  suite therefore needs no network, and it counts how often the "real" service would have been called.
- The AI model is replaced by `FakeLLM` (the `fake_llm` fixture): it answers from a queue of replies, records
  every prompt it was sent, and can play an unreachable server. The background worker is off; tests run the
  queue themselves with `run_pending()`.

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
| Upgrade (v2) | migrations `0002` to `0005` on a v1 database: next actions become tasks for the owner (`0005`); owner text becomes a user where one matches and a note where none does; roles are mapped; **timeline rows survive SQLite's table rebuilds**; consent starts `unknown`; downgrade restores v1 | WH-3 |
| AI scoring (phase 3) | new leads, intake, CSV import and new activity queue a score; the AI's own timeline entries do not; a person's score stands until they ask for a re-score; a score typed in at creation is the person's; scoring never sees the stage or stage changes; an injection attempt is flagged on the lead; out-of-range answers are rejected and retried once; identical input reuses the earlier answer | AI-1, AI-11 |
| AI guardrails (phase 3) | prompts carry no email, phone or handle (also scrubbed from notes) and frame lead text as data; dates and amounts survive scrubbing; users cannot use AI on leads they cannot see; per-person rate limit; erasure deletes the AI's work, and a data download includes it | AI-11, privacy |
| Summary and drafts (phase 3) | summary marked stale after new activity; names filled in after the model, never sent to it; "Mark as sent" logs the email or message; no drafts, and no sending, once consent is withdrawn; WhatsApp drafts have no subject; unknown languages refused | AI-3, AI-4 |
| Ask (phase 3) | a question becomes checked filters; a user is offered no colleagues and their question stays private; the `open` list filter | AI-6 |
| Queue (phase 3) | switched off → no jobs and a clear refusal; auto-scoring off alone; daily limit stops background work quietly and refuses requests; an unreachable server pauses the queue without using up background jobs; a person's request fails with a message after two tries; background jobs give up after a day; a job left running by a crash is requeued; a job whose lead is gone is skipped; settings audited; backlog scores only unscored leads; readiness reports the AI server | AI-11 |
| Duplicates (phase 3) | phone, email (dots, `+tags`), handle across platforms, reordered names and initials; near names alone ("Sneha" / "Neha") are not duplicates; admin merge fills gaps, moves the timeline and keeps the stricter consent | AI-7 |
| Calibration and themes (phase 3) | the score at the moment of decision is used, not today's; AUC counts ties as half; theme counts come from the numbered items, not the model's prose; too few reasons → no themes | AI-2, AI-9 |
| Tasks (phase 4) | the earliest open task is the lead's next action (undated last; done, removed, rescheduled and reopened tasks move it); a next action sent the old way (create, PATCH, CSV) becomes or edits a task, and clearing both removes it; who may be given a task (users: themselves or the owner; admins: anyone who can see the lead; nobody can't see it); reassigning a lead hands over its open tasks; the Tasks page (counts, due windows, everyone's for admins, closed leads dropped, done list); merging moves tasks; the due filter and dashboard counts follow tasks | WP-1 |
| Assignment (phase 4) | intake leads go to the least-loaded person, ties to whoever waited longest; off → unassigned again; can't switch on with an empty pool; distributing the backlog leaves closed leads alone; settings and distribution audited; users refused | WP-2 |
| Bulk (phase 4) | users refused; assign, re-assign (unchanged counted), stage change needing a reason with nothing moved without one, unknown ids counted, task to each owner, delete needing `confirm`; automatic assignment of a selection and the empty-pool refusal; a bad owner refused before anything changes; "select all" ids honour the filters; every action audited | WP-3 |
| Reports (phase 4) | trend totals (new, passed review, converted, lost, won value); source rates, won value and days to convert; per-person rows; a user's report limited to their leads and their row; time in stage from backdated history (median, usual, stuck leads); forecast win chance and weighted value; "too little history" says so | WP-4 |
| ai-marketing-os sync | leads arrive with stage, score, qualifier, creation date, links and next action as a task; the call carries the admin's token and the app key to `…/api/v1/leads`; a re-sync adds nothing; a person already here is linked (blanks filled, stage kept) and recognised next time; erased people skipped; a full page of 500 is fetched again per stage; new leads auto-assigned, and only unscored ones queued for AI scoring; 403, timeout and malformed answers explained and audited; automatic sync only when due, never when set to 0, "not connected" without the address; users refused | WP-5 |
| Lead Finder (phase 5) | a run finds named businesses with the chosen tags inside the area's box; nameless ones skipped; the website's home and one contact page read (never images), role and business-named emails kept and a founder's or staff member's dropped, phone from `tel:`; a website on the office network refused, robots.txt "no" honoured, an unreachable robots.txt means no, a dead domain is "unreachable"; a business already a lead linked, a blocked one kept without its details; the AI rates fit against the profile with contacts scrubbed and a manipulation attempt flagged, out-of-range answers rejected; best fit first and the fit filter; running again shows nothing twice; accepting makes the accepting user's lead (source, score, notes, OpenStreetMap link) once only, an admin's goes to the pool with assignment on, one that became a lead meanwhile is linked; dismiss, restore; removing a search keeps decisions; unknown place, too large an area, 429, a busy server retried then reported, switched off; custom tags validated and keywords escaped; no AI jobs with AI off; searches admin-only, prospects for everyone; 11 kinds of non-public address refused, including a redirect into the LAN; **web search**: a result is the company's own site only when its domain is spelt from the name or the page carries the full name (16 cases: directories, registers, a florist sharing a word, generic-word domains refused); a company without a website gets the site's home address, which is then read and marked "web search"; asked once per company; running again looks up earlier waiting prospects and rates them again; SearXNG unreachable, refusing JSON or not answering JSON stops web search without failing the run | LF-1 … LF-6 |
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

Seventeen journeys, about a minute, against an API started by the test runner (dev mode, a fresh SQLite file),
a Vite server, and stand-ins for the outside services (`e2e/fake_services.py`: ai-marketing-os with two fixed
leads, OpenStreetMap with three coaching centres in Hyderabad, and SearXNG):

1. An admin adds a lead, qualifies it, logs a call, marks it contacted, then lost with a reason.
2. A user sees only their own lead, with no Export, Import, Settings, owner picker, Delete or Erase. Opening
   `/settings` sends them home.
3. An intake key is created in Settings, pushes a lead that then appears in the list, is revoked, and is refused.
4. Erasing a lead removes it, blocks re-adding by email, and shows in the audit log with its reason.
5. Withdrawing consent shows "Do not contact" and a timeline entry.
6. Dragging a card on the pipeline moves the lead.
7. The System page reports health.
8. The AI assistant scores a lead, summarises it and drafts a follow-up; a person edits the draft and marks it
   sent, which logs it on the timeline.
9. A question typed in plain English becomes list filters, shown as chips that can be cleared.
10. A user has no AI admin page; an admin does.
11. A user adds a task in a lead's window; it shows on the Tasks page under Today, is ticked off, and appears
    under "Done lately".
12. An admin selects three leads, assigns them all to a user, then marks them all lost with one reason.
13. The Reports page shows every section, its table view and the monthly grouping; a user sees "You" instead
    of "People".
14. An admin syncs from ai-marketing-os in Settings: two leads arrive with their score and next-action task;
    syncing again from the Leads page adds nothing.
15. A user has no sync button, and the sync endpoint refuses them.
16. An admin adds a Lead Finder search, runs it, sees three rated prospects with links to OpenStreetMap (and
    a stand-in SearXNG: one website found by web search, behind a directory listing, and marked so), accepts
    one (it appears under Accepted and on the Leads page, its timeline saying where it came from) and dismisses
    another.
17. A user sees the Lead Finder but cannot add or run searches.

The browser tests use `LLM_BASE_URL=fake://`, which gives fixed answers without a model server.

## AI evaluation set (phase 3)

```bash
cd backend
.venv/Scripts/python -m app.cli ai-eval                 # all 20 cases against the configured model
.venv/Scripts/python -m app.cli ai-eval --only score,ask
```

Twenty fixed cases run against the **real** model: 8 score, 7 ask, 3 draft, 1 summary and 1 themes. Each case
checks the answer, not its wording. For example: a hot lead scores 70 or more, and a cold one 40 or less. A
message telling the AI to score it 100 is flagged and scores low. "Biggest open deals" sorts by value over open
leads. A draft contains no email address, score or stage. The command exits 1 if any case fails. Run it after
changing a prompt or the model.

**Result on `gpt-oss:20b` (2026-12-04): 20 of 20 passing**, at about 1.5–3 s per call once the model is
loaded.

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

### v2 phase 3 (AI assistant), 2026-12-04

- **On the Docker stack, against the real model** (`gpt-oss:20b` on `192.168.0.84:11434`). Migration `0004`
  ran on the live Postgres data.
  - The backlog scored all 61 dummy leads, at about 1.6 s each with none failing. They were scored again after
    the prompt changes below.
  - Summary, draft, ask and themes all answered from the running app.
  - The dummy-data script still passed its checks with AI on.
- **Screens** (headless Edge): the lead window's AI panel (summary, draft card, duplicates); the ask box and
  filter chips on Leads; the admin AI page (status, calibration, themes, duplicates, recent jobs).

Found and fixed during this pass:

- **Scoring saw people's decisions.** The model cited "marked as converted" as a reason, so calibration looked
  far better than it was (AUC 0.87). Scoring no longer sees the stage or stage changes. AUC on the dummy data is
  now 0.56, which is honest: the dummy outcomes are close to random.
- **"Sneha Kulkarni" and "Neha Kulkarni" were offered as duplicates.** A near name now counts only together
  with the same company or another match.
- **"Biggest open deals" returned only new leads.** The question schema now asks "open only?" before the stage.
- **A summary wrote "$25,000"** for a value with no currency. It now writes plain numbers.
- **A draft could quote internal notes, the stage or the deal value.** Drafts no longer see the stage or value,
  and are told not to quote notes.

### v2 phase 4 (tasks, assignment, bulk actions, reports), 2026-12-04

- **On the Docker stack.** Migration `0005` ran on the live Postgres data and turned 59 existing next actions
  into tasks. The dummy-data script then passed all its checks: it still sets follow-ups the old way, which now
  goes through tasks.
- **Postgres:** the backend suite (147 tests) also passes against Postgres 16.
- **Screens** (headless Edge, light and dark): the lead window's task list; the Tasks page (everyone's view);
  the bulk bar with a stage change; Settings → Automatic assignment; the Reports page with the chart tooltip.

Found and fixed during this pass:

- **The chart legend had no colours.** It sat outside the element that defines the chart colours.
- **The last two dates on a chart's axis overlapped.** Labels are now spaced so the last one never crowds the
  one before.
- **Enabling assignment together with choosing the pool was refused.** The session does not flush on its own,
  so the check could not see the new pool.
- **Ties in automatic assignment depended on the clock.** Two people could be given leads within the same
  clock tick on Windows. Within a batch, ties now go by turn.

### ai-marketing-os sync, 2026-12-04

- The deployed ai-marketing-os `GET /api/v1/leads` was checked for the shape of its answer only (a plain list;
  field names as in the code). No lead data was copied or kept.
- Found and fixed: leads created in the same batch could list in reverse order when sorted oldest first. The id
  tie-break now follows the chosen direction.
- Changed after a first run: the CRM's AI re-scored leads that ai-marketing-os had already scored (86 → 64).
  Leads that arrive scored now keep their score.

### v2 phase 5 (Lead Finder), 2026-12-08

- **Live check against OpenStreetMap** (a handful of requests, within its usage policy): "Kukatpally,
  Hyderabad" was found; the business search returned real coaching centres and schools (5 and 39). Of the 39
  schools, 3 listed a website and none a phone. One real school website was read (robots.txt checked; home and
  two more pages).
- **Found and fixed during the live check:** the public Overpass server answered 502 (busy) on a second call.
  Busy answers and timeouts are now asked again twice, after 5 and 15 seconds, before the run reports it. A
  website whose domain no longer exists was labelled "not on the public internet"; it is now "did not answer".
- **In the browser, live** (local Docker stack, real OpenStreetMap, real gpt-oss:20b): "IT companies in
  Madhapur" found 29 companies (websites read in 42 s), all rated in 70 s; the best (with a website) was
  accepted, assigned automatically and shown on the Leads page under source *Lead Finder*. Fixed from what it
  showed: overpass-api.de was down (502 every time), so `OVERPASS_URL` now lists three public servers tried in
  turn, remembering the one that answered (others sent an HTML error page with status 200, also treated as
  busy); one company mapped twice appeared twice, so businesses are merged by name; the model rated name-only
  companies 70–80, so without website text the fit is capped at 60 and the reason must say what it rests on
  (prompt `fit-v2`); "It" is now "IT".
- **Screens** (headless Edge, light and dark): searches, prospects with fit and reasons, the new-search window.
  Fixed: "New search" looked disabled while the page was still loading; an address that is only the city was
  shown twice.
- **Postgres:** the backend suite also passes against Postgres 16.
- **Web search, live** (self-hosted SearXNG in the Docker stack, DuckDuckGo and Yahoo): **Run again** on "IT
  companies in Madhapur" looked up the 27 waiting companies without a website in about two minutes and found 6:
  sine90.online, trigeo.ai, globallogictechnologies.in, kapstonservices.com, apexcovantage.com,
  cadvisionengineers.com, all checked by hand as the right companies, with no directory or look-alike sites.
  Five were read (Kapston's robots.txt says no), four gave a business email, and the AI's re-ratings moved
  from name-only guesses to reasons from the sites (Sine90 55 → 85, Trigeo 45 → 80, CADVision 40 → 80; Global
  Logic → 0, a 30,000-person multinational). Fixed from what it showed: a prospect waiting for a new rating
  did not show as "rating…", so the page stopped checking; a florist sharing a word with "Lotus Academy" was
  taken for its site in a unit case, so the domain must now be spelt from the company's own name.

## Not covered

- No load test. The list is paged and indexed, but has not been measured at scale.
- Rate limits live in the API process's memory. That is right for WorkflowHub's single API container, but they
  would not be shared across several replicas.
- On WorkflowHub itself, these are untested until the first upload: the backup service sharing its volume with
  the API, and the platform gateway's own limit on upload size.
- Signing in with a **real** WorkflowHub account was not exercised, because no test credentials were used.
  The real auth service was checked only for refusing bad tokens and bad passwords. First check after
  upload: open the app from WorkflowHub as an admin and as a user.
- **AI queue under load.** Throughput was measured only on the 61 dummy leads. The model server is shared with
  other models, so a cold start can take up to three minutes. Jobs wait and retry; they are not lost.
- **The model server from WorkflowHub.** It answered from inside the local Docker stack, not yet from
  WorkflowHub's own containers. First check after upload: the System page's "AI model server" line.
- **The ai-marketing-os sync through WorkflowHub.** Tested against a stand-in; the real call (injected
  address, app key, the admin's token) runs only after upload. First check: Settings → Leads from
  ai-marketing-os → Sync now.
- **The Lead Finder from WorkflowHub.** It needs outbound internet access from the app's containers, which was
  not checked. First check after upload: run a small search (one kind of business, one district).
- **Web search from WorkflowHub, and over time.** SearXNG asks DuckDuckGo and Yahoo as a browser would; they
  may answer differently, or block it, from WorkflowHub's network or after heavy use. First check after
  upload: the System page's "Web search (SearXNG)" line, then a run's "Web search found …" note.
- **OpenStreetMap coverage.** Many Indian businesses have no website, email or phone there; how many prospects
  are worth contacting depends heavily on the area and kind of business.
- **Duplicate dismissals are not stored.** A pair an admin decides is not a duplicate keeps being shown.
- **Themes include one-off items.** Every lost or won reason is counted, even ones that occur only once.
- **Model quality beyond the 20 evaluation cases** has not been measured. Calibration on real outcomes is the
  check that matters, once there are enough decisions (10 each way).
- **Reports at scale.** They read every lead and stage change of the organisation into memory: fine for tens of
  thousands of leads, not measured beyond the dummy data.
- **Assignment rules beyond least-loaded** (by source, platform or language, or by working hours) are not built.
