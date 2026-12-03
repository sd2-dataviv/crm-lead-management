# Changelog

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
