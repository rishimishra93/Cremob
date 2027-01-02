# cremob (Phase 1: Brand Deals)

Minimal FastAPI + Jinja2/HTMX app for creator brand-deal tracking. Real data lives in PostgreSQL (Neon); SQLite still works for local development and tests.

## 1. Install dependencies

### macOS / Linux

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

### Windows (PowerShell)

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

## 2. Create a Neon database and configure `.env`

1. Create a project at [neon.tech](https://neon.tech). Neon creates a database (for example `neondb`) and shows a connection string like:

   ```text
   postgresql://neondb_owner:YOUR_PASSWORD@ep-example.us-east-2.aws.neon.tech/neondb?sslmode=require
   ```

   Keep `sslmode=require`. Copy the string from Neon's dashboard directly into your local `.env` as `DATABASE_URL` — never commit `.env` or paste the real URL into chat. `.env` is in `.gitignore`, and `postgres://` / `postgresql://` prefixes are rewritten to `postgresql+psycopg://` automatically.

   For migrations and the one-time data copy script, use Neon's **direct (non-pooler)** connection URL. A pooler URL can be used for normal app traffic later if you need it.

2. Set `SECRET_KEY` in `.env` to a long random value (required; startup fails if missing or still a placeholder):

```bash
# macOS / Linux
python3 -c "import secrets; print(secrets.token_hex(32))"
```

```powershell
# Windows (PowerShell)
python -c "import secrets; print(secrets.token_hex(32))"
```

For offline local development you can keep `DATABASE_URL=sqlite:///./cremob.db` in `.env` instead of Neon.

## 3. Run database migrations

The schema comes **only** from Alembic migrations — startup does not create tables. Run migrations against the Neon database (use the **direct, non-pooler** URL in `.env` for migrations):

```bash
# macOS / Linux
source .venv/bin/activate
alembic upgrade head
alembic current
```

```powershell
# Windows (PowerShell)
.\.venv\Scripts\Activate.ps1
alembic upgrade head
alembic current
```

`alembic` reads `DATABASE_URL` from `.env` via `app/config.py`.

**Existing SQLite DB that already has all current columns:** if your local `cremob.db` was already on the latest schema and you only need to mark it as migrated (not create tables), run `alembic stamp head` once instead of `alembic upgrade head`. For a fresh Neon database, use `alembic upgrade head`.

## 4. Create the creator account

Password is prompted and stored only as a bcrypt hash. Run this after migrations:

```bash
# macOS / Linux
python -m scripts.create_creator
```

```powershell
# Windows (PowerShell)
python -m scripts.create_creator
```

If tables are missing, the script tells you to run `alembic upgrade head` first.

## 4b. Copy an existing SQLite DB into Neon (one-time)

If you have existing data in a local `cremob.db`, copy it into a **fresh, migrated** Neon database. Use Neon's **direct (non-pooler)** `DATABASE_URL` in `.env`. The script never modifies the source SQLite file, refuses to copy into non-empty target tables or from a source missing columns, copies rows in FK order (users → deals → deal_platforms → draft_events), keeps IDs/tokens/password hashes, treats old datetimes without timezone as UTC, and resets Postgres ID sequences in one transaction.

```bash
# macOS / Linux
source .venv/bin/activate
alembic upgrade head
python -m scripts.copy_sqlite_to_postgres path/to/cremob.db
```

```powershell
# Windows (PowerShell)
.\.venv\Scripts\Activate.ps1
alembic upgrade head
python -m scripts.copy_sqlite_to_postgres path\to\cremob.db
```

Do not run this against a database that already has real data.

## 5. Run the app

```bash
# macOS / Linux
source .venv/bin/activate
uvicorn app.main:app --reload
```

```powershell
# Windows (PowerShell)
.\.venv\Scripts\Activate.ps1
uvicorn app.main:app --reload
```

Open `http://127.0.0.1:8000`.

## 6. Tests

Fast SQLite tests (no Postgres needed):

```bash
# macOS / Linux
source .venv/bin/activate
python -m pytest -q
```

```powershell
# Windows (PowerShell)
.\.venv\Scripts\Activate.ps1
python -m pytest -q
```

To run the **same suite against Postgres**, create a separate Neon database with `test` in its name and set `TEST_DATABASE_URL` in your shell before running pytest:

```bash
# macOS / Linux
TEST_DATABASE_URL='postgresql://neondb_owner:YOUR_PASSWORD@ep-example.us-east-2.aws.neon.tech/cremob_test?sslmode=require' python -m pytest -q
```

```powershell
# Windows (PowerShell)
$env:TEST_DATABASE_URL='postgresql://neondb_owner:YOUR_PASSWORD@ep-example.us-east-2.aws.neon.tech/cremob_test?sslmode=require'
python -m pytest -q
```

Pytest refuses to run against any database whose name does not contain `test`, so real data can never be wiped. Pytest also sets a test-only `SECRET_KEY` automatically via `tests/conftest.py`.

## Deployment

Set these environment variables on your host (platform env settings, never committed files):

- `DATABASE_URL` — your Neon connection string with `sslmode=require` (use the **direct, non-pooler** URL for migrations/data copy; a pooler URL is fine for app traffic if needed)
- `SECRET_KEY` — a long random value, kept stable across restarts so sessions survive
- `BASE_URL` — the public app URL (e.g. `https://cremob.example.com`), used to build `/r/{short_code}` and `/b/{token}` links
- `COOKIE_SECURE=true` — send the session cookie only over HTTPS

On first deploy (and with each release), run `alembic upgrade head` against the production database, then `python -m scripts.create_creator` once to create the creator account. For an existing SQLite DB that already has all current columns, run `alembic stamp head` once instead of `alembic upgrade head`; use `alembic upgrade head` for fresh Neon databases.

**Backups:** before storing real creators' data, check Neon's **Backups / Point-in-Time Restore (PITR)** settings for your project and make sure they are enabled (retention depends on your Neon plan).
