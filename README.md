# cremob (Phase 1: Brand Deals)

Minimal FastAPI + Jinja2/HTMX app for creator brand-deal tracking.

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Edit `.env` and set `SECRET_KEY` to a long random value (required). Startup fails if `SECRET_KEY` is missing or still a placeholder.

Example:

```bash
# generate a secret
python3 -c "import secrets; print(secrets.token_hex(32))"
```

Create the first creator account (password is prompted, never stored in plaintext):

```bash
python -m scripts.create_creator
```

## Run

```bash
source .venv/bin/activate
uvicorn app.main:app --reload
```

Open `http://127.0.0.1:8000`.

## Tests

```bash
source .venv/bin/activate
python -m pytest -q
```

Pytest sets a test-only `SECRET_KEY` automatically via `tests/conftest.py`.
