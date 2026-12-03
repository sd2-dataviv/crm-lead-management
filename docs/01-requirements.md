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

- Multi-user login and roles — the app still acts as one configured operator, as ai-marketing-os does.
- Sending email/SMS from the CRM, calendar sync, reminders by notification.
- Running the AI scoring model itself — scores arrive with the lead from the system that triaged it.
