# CRM Lead Management

Capture, qualify and follow up on leads. Extracted from the Leads module of **ai-marketing-os** and grown into
a standalone CRM: a pipeline board, follow-up tracking, a full activity timeline per lead, CSV import/export,
and an intake API so ai-marketing-os (or any web form) can keep feeding it.

The rule it keeps from the original: **the AI scores, a human qualifies.** A score never moves a lead; every
stage change records who made it, and closing a lead as disqualified or lost needs a reason.

## Run it locally

Needs Python 3.12+ and Node 20+.

```bash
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

The database (`backend/crm.db`) and its schema are created on first start.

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

All optional — see [.env.example](.env.example).

| Key | Default | |
|---|---|---|
| `BOOTSTRAP_EMAIL`, `BOOTSTRAP_NAME` | `owner@localhost` | The operator every action is attributed to. There is no login. |
| `ORG_NAME` | My Organisation | |
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `DB_PORT` | crm, crm, *(required)*, 5434 | The Docker `db` service. |
| `DATABASE_URL` | SQLite at `backend/crm.db` | Used outside Docker. Inside Docker the API is always pointed at the `db` service. |
| `INTAKE_TOKEN` | *(blank — open)* | Required `X-Intake-Token` for the intake endpoint. **Set it before exposing the API.** |
| `PROMOTE_THRESHOLD` | 55 | Intake items below this score are ignored unless labelled `lead`. |
| `VITE_CURRENCY` (frontend build) | ₹ | |

## Bringing leads across from ai-marketing-os

**Existing leads, once:**

```bash
cd backend
.venv/Scripts/python -m app.cli import-marketing-os "path/to/marketing_os.db"
```

Reads the file read-only and keeps each lead's stage, score, owner and who qualified it. Safe to re-run. In
ai-marketing-os's Docker setup the database is at `/data/marketing_os.db` inside the `api-data` volume; copy it
out first with `docker compose cp api:/data/marketing_os.db .`

**New leads, ongoing:** have ai-marketing-os post triaged inbox items to the intake endpoint instead of
promoting them internally:

```bash
curl -X POST http://localhost:8000/api/v1/intake/leads \
  -H "Content-Type: application/json" -H "X-Intake-Token: $INTAKE_TOKEN" \
  -d '{"items":[{"external_ref":"marketing-os:engagement:412","name":"Priya Nair","handle":"priya",
       "platform":"instagram","kind":"message","message":"What does the course cost?",
       "score":82,"score_reason":"Asks for price","category":"lead"}]}'
```

`external_ref` makes re-sending harmless; a second message from someone already in the CRM is added to their
timeline rather than creating a second lead. In ai-marketing-os the natural hook is
`leads_service.promote_from_inbox` — map each `EngagementItem` to an item above (`lead_score` → `score`,
`category`, `kind`, `author_name`/`author_handle`, `ai_analysis` → `analysis`).

## Project documents

1. [Requirements](docs/01-requirements.md) — what was carried over, what was added, and what is out of scope
2. [Design](docs/02-design.md) — architecture, data model, decisions, API
3. [Testing](docs/03-testing.md) — test coverage, manual checks, known gaps
4. [Changelog](CHANGELOG.md)

## Tests

```bash
cd backend && .venv/Scripts/python -m pytest -q      # SQLite, throwaway file
cd frontend && npm run build
```

**End-to-end check with dummy data.** Loads about 60 realistic leads into the *running* app over HTTP: intake,
CSV import, manual entry, then owners, follow-ups, calls and stage moves. It then checks the dashboard, filters,
board and export agree with what it loaded. Dummy leads are marked (`dummy:` refs, `@dummy.example` emails) so
they can be removed cleanly:

```bash
cd backend
.venv/Scripts/python scripts/dummy_data.py            # load + verify
.venv/Scripts/python scripts/dummy_data.py --reset    # reload from scratch
.venv/Scripts/python scripts/dummy_data.py --remove   # remove only the dummy leads
```

Against Postgres, use the separate `crm_test` database — the tests delete every lead in whatever database
they are given:

```bash
TEST_DATABASE_URL=postgresql+psycopg://crm:<password>@127.0.0.1:5434/crm_test .venv/Scripts/python -m pytest -q
```
