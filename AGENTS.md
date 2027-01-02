# AGENTS.md — cremob (Phase 1: Brand Deals)

Context file for AI agents and developers working on **cremob**. Keep this file updated as steps are completed.

## Project Overview

**cremob** is a web app for content creators with large audiences on **YouTube**, **Instagram**, and **TikTok**.
**Phase 1** covers **ONLY the brand deals section**: one deal card carries a brand deal from agreement to payment.

### In Scope (Phase 1)
1. **Create deal**: brand name, platforms (`youtube`, `instagram`, `tiktok`), amount, currency (default `INR`).
2. **Set deadlines**: draft due date, feedback due date, posting due date.
3. **Add links & promo codes**: per-platform brand destination URL (turned into an in-app redirect link `/r/{short_code}` with UTM parameters) and promo code.
4. **Attach draft link & draft sent to brand**: the creator attaches a link to the actual draft (video/file URL) first; the draft can only be marked as sent once a draft link is attached. Attaching the draft link instantly generates a separate unguessable brand review link (`/b/{token}`, token reused across revisions) which the creator sends to the brand, then logs "draft sent".
5. **Brand approval on its own link**: the brand opens `/b/{token}` (no login required), sees the draft link, and approves (`approved`, ready to post) or requests a revision (`revision_needed`, loops back to step 4; event logged with optional note). The creator tab has no brand approval controls.
6. **Posted on each platform**: save live post URLs. Deal moves to `posted` once every platform on the deal has a live post URL.
7. **Manual tracking metrics (optional, diagram step 7)**: clicks are counted automatically by `/r/{short_code}`; `views` and `retention_pct` are entered by hand on each platform.
8. **Sent for payment (diagram step 9)**: track `payment_status` (`not_sent` → `sent` → `paid`) on the deal card.

### Explicitly Out of Scope (Do NOT Build in Phase 1)
- Brand approval UI inside the creator tab (approval happens on the separate `/b/{token}` link)
- Manager role or multi-role permissions (only keep `user_id` on `deals` for future extensibility)
- Public signup or `/setup` HTTP route
- Editor approval loop
- Performance dashboard / charts / analytics
- Social platform APIs (YouTube/Instagram/TikTok)
- AI contract reading
- Contract file storage
- Automated PDF report (diagram step 8)
- Payment reminders
- Deal rate tracker

## Tech Stack
- **Backend**: FastAPI (Python)
- **Database**: PostgreSQL (Neon) with SQLAlchemy 2.x; SQLite (`cremob.db`) still works for local dev and tests. Schema is managed by Alembic migrations only.
- **UI**: Jinja2 templates + HTMX served by FastAPI (no separate frontend framework in Phase 1)
- **Auth**: Signed HTTP-only session cookie (`SessionMiddleware` / `itsdangerous`) + `bcrypt` password hashing. Works for Jinja2/HTMX now and React/Next.js later via `credentials: "include"`.
- **Creator Account**: Created exclusively via a CLI script (`python -m scripts.create_creator`) that prompts for the password using `getpass.getpass()` and stores only the hash. **Never add a `/setup` route.**
- **Brand Access**: No brand accounts or sign-in; the brand opens a private unguessable token link (`/b/{token}`) generated when the creator attaches the draft link.
- **Default Currency**: `INR` (supports 3-letter ISO currency codes such as `INR`, `USD`, `EUR`).

## Architecture Rules (Strict)
The app must be easy to migrate to React or Next.js later:
1. **All business logic lives in `app/services/`** (`auth_service.py`, `deal_service.py`, `tracking_service.py`).
2. **HTML/HTMX routes (`app/routes/pages.py`) must be thin** — parse form input, call a service function, render a template/partial or redirect. No DB queries or business rules in routes.
3. **Never put business logic inside Jinja2 templates** — only display values and computed fields returned by services.
4. **Every service function has a matching JSON API route (`app/routes/api.py`)** from day one so a future React/Next.js frontend can plug in without changing services.
5. **Keep code simple and readable** — the owner knows basic Python and FastAPI. Avoid unnecessary abstractions, repositories, or complex class hierarchies.

## Data Model (4 Tables)

### `users`
- `id`: Integer PK
- `email`: String (unique, not null, indexed)
- `password_hash`: String (not null)
- `display_name`: String (not null)
- `created_at`: DateTime (UTC, not null)

### `deals`
- `id`: Integer PK
- `user_id`: Integer FK → `users.id` (not null)
- `brand_name`: String (not null)
- `amount`: Numeric(12, 2) (not null)
- `currency`: String(3) (not null, default `"INR"`)
- `status`: String (not null, default `"created"`)
  - Valid values: `created`, `deadlines_set`, `links_ready`, `draft_sent`, `revision_needed`, `approved`, `posted`, `payment_sent`
- `draft_due_date`: Date (nullable)
- `feedback_due_date`: Date (nullable)
- `posting_due_date`: Date (nullable)
- `draft_link`: String (nullable) — creator's link to the actual draft (video/file URL)
- `brand_review_token`: String (unique, nullable, indexed) — unguessable token for `/b/{token}`, created on attaching `draft_link` and reused across revisions
- `payment_status`: String (not null, default `"not_sent"`)
  - Valid values: `not_sent`, `sent`, `paid`
- `notes`: Text (nullable)
- `created_at`: DateTime (UTC, not null)
- `updated_at`: DateTime (UTC, not null)

### `deal_platforms`
- `id`: Integer PK
- `deal_id`: Integer FK → `deals.id` (not null, cascade delete)
- `platform`: String (not null — `youtube`, `instagram`, `tiktok`)
- Unique constraint: `(deal_id, platform)`
- `destination_url`: String (nullable) — brand's original URL
- `short_code`: String (unique, nullable, indexed) — used by `/r/{short_code}`
- `promo_code`: String (nullable)
- `click_count`: Integer (not null, default `0`) — incremented by redirect link
- `live_post_url`: String (nullable) — filled at step 6
- `posted_at`: DateTime (UTC, nullable)
- `views`: Integer (nullable) — entered manually
- `retention_pct`: Float (nullable) — entered manually (e.g. `42.5` for 42.5%)

### `draft_events`
- `id`: Integer PK
- `deal_id`: Integer FK → `deals.id` (not null, cascade delete)
- `event_type`: String (not null — `sent`, `approved`, `revision_requested`)
- `note`: Text (nullable)
- `created_at`: DateTime (UTC, not null)

## Service Functions & Route Contract

| Service Function | Module | JSON API Route | HTML / HTMX Route |
|---|---|---|---|
| `authenticate_user` | `auth_service` | `POST /api/auth/login` | `POST /login` |
| `get_user_by_id` | `auth_service` | `GET /api/auth/me` | Dependency guard |
| `register_creator` | `auth_service` | *(CLI script only — no HTTP route)* | *(none)* |
| `list_deals` | `deal_service` | `GET /api/deals` | `GET /deals` |
| `get_deal_status_counts` | `deal_service` | `GET /api/deals/status-counts` | Included in `GET /deals` filter tabs |
| `create_deal` | `deal_service` | `POST /api/deals` | `POST /deals` |
| `get_deal` | `deal_service` | `GET /api/deals/{id}` | `GET /deals/{id}` |
| `set_deal_deadlines` | `deal_service` | `PATCH /api/deals/{id}/deadlines` | `POST /deals/{id}/deadlines` |
| `set_platform_link_and_code` | `deal_service` | `PATCH /api/deals/{id}/platforms/{platform_id}/tracking` | `POST /deals/{id}/platforms/{platform_id}/tracking` |
| `attach_draft_link` | `deal_service` | `PATCH /api/deals/{id}/draft/link` | `POST /deals/{id}/draft/link` |
| `log_draft_sent` | `deal_service` | `POST /api/deals/{id}/draft/send` | `POST /deals/{id}/draft/send` |
| `log_draft_decision` | `deal_service` | `POST /api/deals/{id}/draft/decision` | *(JSON API only — creator tab has no approval UI)* |
| `get_brand_review` | `deal_service` | `GET /api/brand/{token}` | `GET /b/{token}` |
| `record_brand_decision` | `deal_service` | `POST /api/brand/{token}/decision` | `POST /b/{token}/decision` |
| `save_live_post_url` | `deal_service` | `PATCH /api/deals/{id}/platforms/{platform_id}/post` | `POST /deals/{id}/platforms/{platform_id}/post` |
| `update_manual_metrics` | `deal_service` | `PATCH /api/deals/{id}/platforms/{platform_id}/metrics` | `POST /deals/{id}/platforms/{platform_id}/metrics` |
| `update_payment_status` | `deal_service` | `PATCH /api/deals/{id}/payment` | `POST /deals/{id}/payment` |
| `move_deal_to_next_step` | `deal_service` | `POST /api/deals/{id}/next` | `POST /deals/{id}/next` |
| `count_link_click` | `tracking_service` | `GET /api/tracking/{short_code}` | `GET /r/{short_code}` (307 redirect) |

### Brand Review Link Rules
- `attach_draft_link` validates the draft URL (http/https only), stores `deals.draft_link`, and generates `brand_review_token` immediately if missing. Updating the draft link keeps the same token/link, and is rejected once the deal is `approved`, `posted`, or `payment_sent`.
- `log_draft_sent` is allowed only from `links_ready`, `draft_sent`, or `revision_needed`. It requires at least one deadline, a destination URL on every platform, and a draft link. `serialize_deal` exposes `can_send_draft`, `draft_send_block_reason`, and `can_edit_draft_link` so the deal card shows only actions the service allows; after approval the draft link is read-only.
- `/b/{token}` and `/api/brand/{token}*` are token-guarded and do **not** require the creator session. `record_brand_decision` only accepts decisions while the deal is `draft_sent`.
- `record_brand_decision` returns the brand-safe review dict (`get_brand_review`), and `POST /api/brand/{token}/decision` uses `response_model=BrandReviewResponse`. It never returns `DealResponse` or exposes `amount`, `notes`, `payment_status`, or platform promo codes.

### Tracking Redirect Rules
Visiting `GET /r/{short_code}` calls `count_link_click(db, short_code)`, which:
1. Looks up `DealPlatform` by `short_code`.
2. Increments `click_count` by 1 and commits.
3. Appends UTM params to `destination_url` (preserving any existing query params):
   - `utm_source=<platform>`
   - `utm_medium=influencer`
   - `utm_campaign=cremob_<deal_id>_<brand_slug>`
4. Redirects (HTTP 307) to the resulting URL.

A platform's `short_code` is created once with its first destination URL and is never deleted or regenerated. `set_platform_link_and_code` rejects clearing `destination_url` once a `short_code` exists (400); changing to another valid URL still works and keeps the same `short_code`, and promo code editing still works.

## Pages (Phase 1)
1. **Login** (`/login`)
2. **Deals list** (`/deals`) — shows brand, platforms, status, next deadline, and amount
3. **New deal form** (`/deals/new`) — brand, platforms, amount, currency (default `INR`)
4. **Deal card page** (`/deals/{id}`) — shows current step, next action, deadlines, platform links/codes/redirects, draft link & generated brand review link, draft history, live post URLs, manual views/retention, and payment status (no approval controls)
5. **Brand draft review page** (`/b/{token}`) — standalone page opened by the brand via its private link; shows the draft URL and Approve / Request revision buttons

## Folder Structure
```text
d:\Cremob\
├── AGENTS.md
├── alembic.ini              # Alembic config (URL comes from app/config.py)
├── migrations/
│   ├── env.py               # Reads DATABASE_URL from app/config.py
│   └── versions/            # Initial schema for users, deals, deal_platforms, draft_events
├── app/
│   ├── __init__.py
│   ├── main.py              # FastAPI app, middleware, routers
│   ├── config.py            # Simple settings loaded from env vars with defaults
│   ├── database.py          # SQLAlchemy engine, SessionLocal, Base, get_db()
│   ├── models.py            # User, Deal, DealPlatform, DraftEvent
│   ├── schemas.py           # Pydantic schemas for JSON API
│   ├── dependencies.py      # Auth guards (HTML redirect vs JSON 401)
│   ├── services/
│   │   ├── __init__.py
│   │   ├── auth_service.py
│   │   ├── deal_service.py
│   │   └── tracking_service.py
│   ├── routes/
│   │   ├── __init__.py
│   │   ├── api.py
│   │   ├── pages.py
│   │   └── redirect.py
│   ├── templates/
│   │   ├── base.html
│   │   ├── login.html
│   │   ├── deals_list.html
│   │   ├── deal_new.html
│   │   ├── deal_detail.html
│   │   ├── brand_review.html
│   │   └── partials/
│   └── static/
│       └── style.css
├── scripts/
│   ├── __init__.py
│   ├── create_creator.py    # CLI script (hidden password prompt, hash only)
│   └── copy_sqlite_to_postgres.py  # One-time SQLite -> Postgres copy (keeps IDs/tokens/hashes)
├── tests/
│   ├── conftest.py          # TEST_DATABASE_URL guard + test-only SECRET_KEY
│   └── test_deals.py
├── requirements.txt
├── .env.example
├── .gitignore
└── cremob.db                # Optional SQLite local dev DB (gitignored)
```

## Build Order & Progress
- [x] **Step 1**: Project setup, config, SQLite database & SQLAlchemy models (`requirements.txt`, `config.py`, `database.py`, `models.py`, minimal `main.py` with `/health`)
- [x] **Step 2**: Creator auth (`auth_service.py`, `scripts/create_creator.py`, `dependencies.py`, `/api/auth/*`, `/login`, `/logout` — no `/setup` route)
- [x] **Step 3**: Core deal & tracking services + JSON API + redirect route (`schemas.py`, `deal_service.py`, `tracking_service.py`, `routes/api.py`, `routes/redirect.py`)
- [x] **Step 4**: Base layout, Deals list & New deal form (`base.html`, `style.css`, `deals_list.html`, `deal_new.html`, thin `routes/pages.py`)
- [x] **Step 5**: Deal card page & HTMX step-by-step workflow (`deal_detail.html` + `partials/`)
- [x] **Step 6**: Automated smoke tests (`tests/test_deals.py`) & end-to-end verification
- [x] **Step 7**: Draft-link gate & separate brand review link (`draft_link`, `brand_review_token`, `/b/{token}`, `brand_review.html`)
- [x] **Step 8**: PostgreSQL (Neon) support, psycopg 3, Alembic initial migration, UTC datetime normalization, `TEST_DATABASE_URL` test mode, deployment docs

## Conventions
- Platform environment: Windows (`PowerShell`).
- Use UTC timezone-aware datetimes (`datetime.now(timezone.utc)`).
- Validate URLs (allow `http://` and `https://` only) before storing `draft_link`, `destination_url`, or `live_post_url`.
- Reject non-finite deal amounts (`nan`, `inf`, `-inf`) with a normal validation error (HTML 400 / API 400 or 422).
- Never log, print, or store plaintext passwords or `SECRET_KEY` values in git.
- App startup fails with a clear error if `SECRET_KEY` is missing, the default, or the `.env.example` placeholder. Set a long random `SECRET_KEY` in `.env`/environment (see `README.md`).
- Pytest sets a test-only `SECRET_KEY` via `tests/conftest.py`.
- `DATABASE_URL` in `.env`/environment selects the database; `postgres://` and `postgresql://` prefixes are normalized to `postgresql+psycopg://`. Never log, print, or commit `DATABASE_URL` or paste it into chat.
- Schema comes only from Alembic migrations (`alembic upgrade head`); never call `Base.metadata.create_all` or add startup DDL in `app/main.py` or `scripts/create_creator.py`. For an existing SQLite DB that already has all current columns, run `alembic stamp head` once (do not `upgrade head` against that SQLite DB). Use Neon's **direct (non-pooler)** URL for migrations and the one-time data copy.
- Datetimes are stored as `TIMESTAMP WITH TIME ZONE` and returned UTC-aware on both SQLite and Postgres (`UTCDateTime` in `app/models.py`, UTC session timezone for Postgres); money stays `Numeric(12, 2)`.
- `scripts/copy_sqlite_to_postgres.py` copies an existing SQLite DB into a fresh migrated Postgres target (`python -m scripts.copy_sqlite_to_postgres path/to/cremob.db`); it never modifies the source, refuses non-empty targets/missing source columns, copies in FK order, keeps IDs/tokens/password hashes, treats naive datetimes as UTC, and resets Postgres ID sequences in one transaction.
- `TEST_DATABASE_URL` runs the same test suite against Postgres; tests refuse any database whose name does not contain `test`.
- Deployment env vars: `DATABASE_URL`, `SECRET_KEY`, `BASE_URL`, `COOKIE_SECURE=true`; verify Neon backups / point-in-time restore are enabled (see `README.md`).
- Keep commits/changes scoped to the current build step and tell the user how to run and test each step before moving on.
