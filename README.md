# CRM Lead Management

Capture, qualify and follow up on leads. Extracted from the Leads module of **ai-marketing-os** and grown into
a standalone CRM: a pipeline board, follow-up tracking, a full activity timeline per lead, CSV import/export,
and an intake API so ai-marketing-os (or any web form) can keep feeding it.

The rule it keeps from the original: **the AI scores, a human qualifies.** A score never moves a lead; every
stage change records who made it, and closing a lead as disqualified or lost needs a reason.

It is hosted on **WorkflowHub** as an application. People sign in with their WorkflowHub account. See
[Deploy to WorkflowHub](#deploy-to-workflowhub).

## Sign-in and roles

| | `user` | `admin` |
|---|---|---|
| Sees | Leads they created or that are assigned to them | Every lead |
| Add leads, edit, move stages, log activity | ✓ (their own leads) | ✓ |
| Assign / reassign owners | — | ✓ |
| Delete leads | — | ✓ |
| CSV import and export | — | ✓ |
| Change settings | — | ✓ |

- **Who is an admin:** anyone whose email is in `CRM_ADMIN_EMAILS`. Everyone else who signs in is a `user`.
- **Leads from intake** arrive unassigned, so only admins see them until an admin assigns them.

**`AUTH_MODE`** decides how sign-in works:

- `platform` is the default and what WorkflowHub runs. Every request must carry a WorkflowHub token, and the
  API checks each token with the platform's auth service. Opened from WorkflowHub, people are signed in
  automatically. Opened directly, they get a sign-in form that checks their WorkflowHub email and password.
- `dev` is for local development only. There is no sign-in; every request acts as `BOOTSTRAP_EMAIL` with
  the role `DEV_ROLE`. The UI shows a banner, and the API logs a warning at startup.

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
| `INTAKE_TOKEN` | *(blank)* | Required `X-Intake-Token` for the intake endpoint. Blank turns intake **off**, except in dev mode. |
| `PROMOTE_THRESHOLD` | 55 | Intake items below this score are ignored unless labelled `lead`. |
| `VITE_CURRENCY` (frontend build) | ₹ | |

## Deploy to WorkflowHub

The CRM is uploaded as an **application**: [node.yaml](node.yaml) (key `crm-lead-management`, which must never
change) plus [docker-compose.yml](docker-compose.yml), with `web` as the user-facing service on port 80.

1. Build the settings file once:

   ```bash
   python scripts/package_workflowhub.py
   ```

   The first run creates `deploy/workflowhub.env` from
   [deploy/workflowhub.env.example](deploy/workflowhub.env.example), with a generated database password and
   intake token. It then stops and asks you to fill in the settings. The file is gitignored.
2. Put the admins' emails in `CRM_ADMIN_EMAILS` in that file. Do **not** set `WFH_AUTH_SERVICE_URL`; the
   platform supplies it.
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
```

The tests stand in a fake WorkflowHub auth service, so they need no network.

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
