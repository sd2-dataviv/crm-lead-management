# Changelog

## 2.0.0 — unreleased (WorkflowHub release)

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
