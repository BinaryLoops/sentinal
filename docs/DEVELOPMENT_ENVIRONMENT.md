# SENTINEL — development and test environment

How to recreate the local backend, frontend and PostgreSQL test environment that the
Milestone 14 (SRE intelligence) checks run in. For the product quick start see the
[README](../README.md#quick-start-local-development); this page is the reproducible
environment reference.

Paths are relative to the repository root.

## Required software

| Tool | Version | Verified with |
| --- | --- | --- |
| Operating system | Linux (Debian 12 / bash) | Debian GNU/Linux 12 (bookworm) |
| Python | 3.11 or newer | 3.11.2 |
| Node.js | 20 or newer | v24.23.0 |
| npm | ships with Node.js | 11.21.3 |
| PostgreSQL | 14 or newer | 15.20 (server and `psql` client) |
| Git | any recent | 2.39.5 |

Docker is optional. The repository ships a PostgreSQL service in `docker-compose.yml`, but a
local PostgreSQL server works just as well; use whichever is available. The backend has no
required external AI provider: the deterministic SRE fallback runs without `AI_API_KEY`.

## Backend setup

Dependencies are declared in `backend/pyproject.toml` (`[project]` plus the `dev` extra
with `pytest` and `httpx`). There is no backend lockfile.

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'
```

If `uv` is installed, `uv venv .venv && uv pip install --python .venv/bin/python -e '.[dev]'`
produces the same environment (a uv-created `.venv` has no `pip` binary; use `uv pip` in it).

Verify the environment with its own interpreter:

```bash
cd backend
.venv/bin/python --version
.venv/bin/python -c "import fastapi, sqlalchemy, alembic, psycopg, pydantic_settings, jwt, bcrypt, pytest, httpx, uvicorn; print('imports ok')"
.venv/bin/python -m pytest --version
.venv/bin/python -m alembic --version
```

## Frontend setup

The frontend is an npm project with a committed `package-lock.json`
(`frontend/package-lock.json`). Install from the lockfile without regenerating it:

```bash
cd frontend
npm ci
```

Scripts in `frontend/package.json`: `dev` (Vite), `build` (`tsc -b && vite build`),
`preview`, `typecheck` (`tsc -b`) and `test` (Vitest).

Check that the toolchain is present:

```bash
ls frontend/node_modules/.bin/tsc frontend/node_modules/.bin/vitest frontend/node_modules/.bin/vite
```

## PostgreSQL setup and test database

The backend uses PostgreSQL through the psycopg 3 driver. Test URLs use the SQLAlchemy form
`postgresql+psycopg://<user>:<password>@<host>:5432/sentinel_test`.

Start PostgreSQL with one of:

```bash
# Option A — local server (Debian example)
sudo apt-get install -y postgresql
sudo service postgresql start

# Option B — Docker Compose service from the repository
# requires SENTINEL_DB_PASSWORD in the environment; never commit it
docker compose up -d postgres
```

Create the role and the two databases on a fresh server (run as a PostgreSQL superuser):

```bash
psql -U postgres -c "CREATE USER sentinel WITH PASSWORD 'sentinel';"
psql -U postgres -c "CREATE DATABASE sentinel OWNER sentinel;"
psql -U postgres -c "CREATE DATABASE sentinel_test OWNER sentinel;"
```

`sentinel` is the development database; `sentinel_test` is the dedicated, isolated test
database. The test suite drops and recreates every table in `sentinel_test` on each run, so
never point `TEST_DATABASE_URL` at `sentinel` or any database holding real data.

Readiness checks (use `-h 127.0.0.1` when the server does not listen on the default Unix
socket):

```bash
pg_isready -h 127.0.0.1 -p 5432
psql -h 127.0.0.1 -U postgres -d postgres -Atc "select datname from pg_database where datname='sentinel_test';"
psql -h 127.0.0.1 -U postgres -d postgres -Atc "select datname, pg_get_userbyid(datdba) from pg_database where datname='sentinel_test';"
```

SQLAlchemy connection check with the project's test URL:

```bash
cd backend
.venv/bin/python -c "from sqlalchemy import create_engine, text; e = create_engine('postgresql+psycopg://sentinel:sentinel@localhost:5432/sentinel_test'); print(e.connect().execute(text('select current_user, current_database()')).one())"
```

## Environment variables

Names only. `.env` files are never committed; copy the `.example` files and fill in local
values. No `.env` file is needed to run the test suites — the test fixtures set the backend
values themselves.

Backend (`backend/.env`, see `backend/.env.example` and the README Configuration table):

- `APP_ENV` (`development`, `test`, `production`)
- `DATABASE_URL` — development database URL
- `TEST_DATABASE_URL` — read by `backend/tests/conftest.py`; defaults to
  `sentinel:sentinel@localhost:5432/sentinel_test`
- `JWT_SECRET` — required to be a strong unique value when `APP_ENV=production`; a dev-only
  default exists for local development
- Optional features: `PROMETHEUS_URL`, `ALERTMANAGER_WEBHOOK_TOKEN`, `AI_PROVIDER`,
  `AI_API_KEY`, `AI_BASE_URL`, `AI_MODEL`, `SEED_ADMIN_EMAIL`, `SEED_ADMIN_PASSWORD`

Frontend (`frontend/.env.local`, see `frontend/.env.example`):

- `VITE_API_BASE_URL`
- `VITE_API_PROXY_TARGET`
- `VITE_SHOW_DEMO_HINT`
- `VITE_DEMO_EMAIL`
- `VITE_DEMO_PASSWORD`

## Migrations

Alembic reads `DATABASE_URL` (from the environment or `backend/.env`). Run migrations
against the development database for local use, and only against `sentinel_test` when
preparing the test database:

```bash
cd backend
.venv/bin/python -m alembic heads
DATABASE_URL='postgresql+psycopg://sentinel:sentinel@localhost:5432/sentinel' .venv/bin/python -m alembic upgrade head
DATABASE_URL='postgresql+psycopg://sentinel:sentinel@localhost:5432/sentinel_test' .venv/bin/python -m alembic upgrade head
DATABASE_URL='postgresql+psycopg://sentinel:sentinel@localhost:5432/sentinel_test' .venv/bin/python -m alembic current
```

Current single head: `b8c4d2e6f901` (Milestone 14 SRE intelligence; revises `7c3b27a37a89`).
The backend tests build their schema from SQLAlchemy metadata, so migrations are not
required before running pytest; applying them to `sentinel_test` only verifies that the
migration chain applies cleanly.

## Backend test commands

Run from `backend/` with the virtual environment's Python. The suite reads
`TEST_DATABASE_URL` and drops, recreates and truncates every table in that database, so
check that the URL names `sentinel_test` before running.

```bash
cd backend

# Syntax and import checks
.venv/bin/python -m compileall -q app tests
.venv/bin/python -c "import app.main; print('app.main import ok')"

# Collection
.venv/bin/python -m pytest --collect-only -q

# Milestone 14 SRE suite (needs PostgreSQL)
TEST_DATABASE_URL='postgresql+psycopg://sentinel:sentinel@localhost:5432/sentinel_test' \
  .venv/bin/python -m pytest -q tests/test_sre.py

# Full backend suite
TEST_DATABASE_URL='postgresql+psycopg://sentinel:sentinel@localhost:5432/sentinel_test' \
  .venv/bin/python -m pytest -q
```

The full suite takes about four minutes (241 passed in 231.20s on 2026-12-27); when
iterating, scope pytest with a path or `-k` — `tests/test_sre.py` runs in about 13s and
`tests/test_twin_simulation.py` in about 8s. `backend/pytest.ini` only sets warning
filters; fixtures live in `backend/tests/conftest.py`, which overrides `DATABASE_URL` with
`TEST_DATABASE_URL` before the app is imported, sets `APP_ENV=test`,
`SIMULATOR_RUN_BACKGROUND=false` and `SIMULATOR_DEFAULT_ENABLED=true`, and relies on the
development default `JWT_SECRET` from `backend/app/core/config.py`.

## Frontend test and build commands

```bash
cd frontend
npm run typecheck          # tsc -b
npm run test -- --run      # Vitest, single run
npm run build              # tsc -b && vite build -> frontend/dist
```

`frontend/dist` is git-ignored. The build currently prints a chunk-size warning (the main
bundle is about 584 kB, above Vite's 500 kB advisory limit); it is a warning, not a failure.

## Verified baseline (2026-12-27, UTC)

| Check | Command | Result |
| --- | --- | --- |
| Backend syntax | `.venv/bin/python -m compileall -q app tests` | exit 0 |
| Backend import | `.venv/bin/python -c "import app.main"` | ok |
| Pytest collection | `.venv/bin/python -m pytest --collect-only -q` | 241 tests collected |
| M14 SRE suite | `TEST_DATABASE_URL=…sentinel_test .venv/bin/python -m pytest -q tests/test_sre.py` | 15 passed in 13.61s |
| Twin simulation suite | `TEST_DATABASE_URL=…sentinel_test .venv/bin/python -m pytest -q tests/test_twin_simulation.py` | 14 passed in 7.75s |
| Full backend suite | `TEST_DATABASE_URL=…sentinel_test .venv/bin/python -m pytest -q` | 241 passed in 231.20s |
| Migration apply | `DATABASE_URL=…sentinel_test .venv/bin/python -m alembic upgrade head` | exit 0, 82 tables |
| Migration head | `.venv/bin/python -m alembic current` | `b8c4d2e6f901 (head)` |
| Frontend typecheck | `npm run typecheck` | exit 0 |
| Frontend tests | `npm run test -- --run` | 35 passed |
| Frontend build | `npm run build` | exit 0 (chunk-size warning only) |

Tool versions at that date: Python 3.11.2, pytest 9.2.0, httpx 0.29.0, psycopg 3.3.11,
Alembic 1.20.1, Node v24.23.0, npm 11.21.3, PostgreSQL 15.20.

## Troubleshooting

- `pg_isready` reports "no response" on `/var/run/postgresql:5432` while the server runs:
  the server is listening on TCP only. Use `pg_isready -h 127.0.0.1 -p 5432` and `-h 127.0.0.1`
  on `psql`.
- `docker: command not found`: use a local PostgreSQL server (or install Docker) and set
  `TEST_DATABASE_URL` to it.
- `ModuleNotFoundError` when running `.venv/bin/python -m pytest`: the venv was built for a
  different interpreter or the editable install is missing. Recreate it with
  `uv venv .venv && uv pip install --python .venv/bin/python -e '.[dev]'` (or
  `python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'`).
- `pip: command not found` inside `backend/.venv`: uv-created venvs omit pip. Use
  `uv pip install ...` or recreate the venv with `python3 -m venv`.
- pytest connection refused or role/database errors: confirm PostgreSQL is running, the
  `sentinel` role and `sentinel_test` database exist, and that `localhost` resolves to
  `127.0.0.1` or `::1` where PostgreSQL listens. Pass an explicit
  `TEST_DATABASE_URL=postgresql+psycopg://<user>:<password>@127.0.0.1:5432/sentinel_test`.
- Do not run `alembic downgrade`, `DROP DATABASE` or schema wipes against `sentinel` or any
  unknown database. The only database the tests are allowed to rebuild is `sentinel_test`.
- Frontend `npm ci` fails on a stale `node_modules`: remove `frontend/node_modules` and run
  `npm ci` again; never delete or regenerate `package-lock.json`.
