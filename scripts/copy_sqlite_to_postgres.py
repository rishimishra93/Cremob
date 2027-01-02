r"""Copy data from an existing SQLite cremob DB into a Postgres database.

Usage (run from project root):
    python -m scripts.copy_sqlite_to_postgres path/to/cremob.db

The target is DATABASE_URL from your .env/environment (Neon Postgres).
This script never modifies the source SQLite file.

Before running:
- Run migrations against the target first: alembic upgrade head
- Use Neon's direct (non-pooler) connection URL for this copy.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import create_engine, inspect, text

from app.config import DATABASE_URL

TABLES_IN_ORDER = ("users", "deals", "deal_platforms", "draft_events")
EXPECTED_COLUMNS = {
    "users": ["id", "email", "password_hash", "display_name", "created_at"],
    "deals": [
        "id",
        "user_id",
        "brand_name",
        "amount",
        "currency",
        "status",
        "draft_due_date",
        "feedback_due_date",
        "posting_due_date",
        "draft_link",
        "brand_review_token",
        "payment_status",
        "notes",
        "created_at",
        "updated_at",
    ],
    "deal_platforms": [
        "id",
        "deal_id",
        "platform",
        "destination_url",
        "short_code",
        "promo_code",
        "click_count",
        "live_post_url",
        "posted_at",
        "views",
        "retention_pct",
    ],
    "draft_events": ["id", "deal_id", "event_type", "note", "created_at"],
}
DATETIME_COLUMNS = {
    "users": {"created_at"},
    "deals": {"created_at", "updated_at"},
    "deal_platforms": {"posted_at"},
    "draft_events": {"created_at"},
}


def _normalize_datetime(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)
    if isinstance(value, str):
        # SQLite may return datetimes as strings.
        text_value = value.strip()
        if not text_value:
            return None
        if text_value.endswith("Z"):
            text_value = text_value[:-1] + "+00:00"
        parsed = datetime.fromisoformat(text_value)
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    return value


def _source_rows(source_conn, table: str) -> list[dict]:
    columns = EXPECTED_COLUMNS[table]
    rows = source_conn.execute(text(f'SELECT {", ".join(columns)} FROM "{table}" ORDER BY id')).mappings().all()
    result = []
    for row in rows:
        item = dict(row)
        for col in DATETIME_COLUMNS[table]:
            item[col] = _normalize_datetime(item[col])
        result.append(item)
    return result


def _ensure_source_has_columns(source_engine) -> None:
    inspector = inspect(source_engine)
    for table, columns in EXPECTED_COLUMNS.items():
        if not inspector.has_table(table):
            raise RuntimeError(f"Source SQLite DB is missing table '{table}'.")
        present = {col["name"] for col in inspector.get_columns(table)}
        missing = [col for col in columns if col not in present]
        if missing:
            raise RuntimeError(
                f"Source table '{table}' is missing columns: {', '.join(missing)}. "
                "Update/migrate the source DB before copying."
            )


def _ensure_target_ready(target_engine) -> None:
    inspector = inspect(target_engine)
    for table in TABLES_IN_ORDER:
        if not inspector.has_table(table):
            raise RuntimeError(
                f"Target database is missing table '{table}'. Run 'alembic upgrade head' on the target first."
            )


def _ensure_target_empty(target_conn) -> None:
    for table in TABLES_IN_ORDER:
        count = target_conn.execute(text(f'SELECT COUNT(*) FROM "{table}"')).scalar_one()
        if count:
            raise RuntimeError(
                f"Target table '{table}' is not empty ({count} rows). "
                "Copy into a fresh, migrated database only."
            )


def _reset_postgres_sequence(target_conn, table: str) -> None:
    # Reset the serial/identity sequence so new rows get IDs after the copied max ID.
    target_conn.execute(
        text(
            """
            SELECT setval(
                pg_get_serial_sequence(:table_name, 'id'),
                COALESCE((SELECT MAX(id) FROM """ + f'"{table}"' + """), 1),
                COALESCE((SELECT MAX(id) FROM """ + f'"{table}"' + """), 0) > 0
            )
            """
        ),
        {"table_name": table},
    )


def copy_sqlite_to_postgres(sqlite_path: str, target_url: str) -> dict[str, int]:
    source_path = Path(sqlite_path)
    if not source_path.exists():
        raise RuntimeError(f"SQLite file not found: {source_path}")

    # Open source as read-only SQLite URI so this script never modifies it.
    source_uri = f"file:{source_path.resolve().as_posix()}?mode=ro"
    source_engine = create_engine(
        "sqlite://",
        creator=lambda: sqlite3.connect(source_uri, uri=True),
    )
    target_engine = create_engine(target_url)

    try:
        _ensure_source_has_columns(source_engine)
        _ensure_target_ready(target_engine)

        with source_engine.connect() as source_conn:
            table_rows = {table: _source_rows(source_conn, table) for table in TABLES_IN_ORDER}

        # Validate emptiness before requiring Postgres so guard behavior is easy to test.
        with target_engine.connect() as target_conn:
            _ensure_target_empty(target_conn)

        if target_engine.dialect.name != "postgresql":
            raise RuntimeError("Target DATABASE_URL must point to a PostgreSQL database.")

        counts: dict[str, int] = {}
        with target_engine.begin() as target_conn:
            _ensure_target_empty(target_conn)

            for table in TABLES_IN_ORDER:
                rows = table_rows[table]
                if rows:
                    columns = EXPECTED_COLUMNS[table]
                    placeholders = ", ".join(f":{col}" for col in columns)
                    column_list = ", ".join(f'"{col}"' for col in columns)
                    target_conn.execute(
                        text(f'INSERT INTO "{table}" ({column_list}) VALUES ({placeholders})'),
                        rows,
                    )
                counts[table] = len(rows)

            # Compare row counts before committing.
            for table in TABLES_IN_ORDER:
                actual = target_conn.execute(text(f'SELECT COUNT(*) FROM "{table}"')).scalar_one()
                if actual != counts[table]:
                    raise RuntimeError(
                        f"Row count mismatch for '{table}': copied {counts[table]} but target has {actual}."
                    )

            for table in TABLES_IN_ORDER:
                _reset_postgres_sequence(target_conn, table)

        return counts
    finally:
        source_engine.dispose()
        target_engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Copy a SQLite cremob DB into the Postgres DATABASE_URL.")
    parser.add_argument("sqlite_path", help="Path to the source SQLite .db file")
    args = parser.parse_args(argv)

    if not DATABASE_URL or DATABASE_URL.startswith("sqlite"):
        print("Error: DATABASE_URL must point to the target PostgreSQL database.")
        return 1

    try:
        counts = copy_sqlite_to_postgres(args.sqlite_path, DATABASE_URL)
    except Exception as exc:
        print(f"Error: {exc}")
        return 1

    total = sum(counts.values())
    print("Copy complete.")
    for table in TABLES_IN_ORDER:
        print(f"  {table}: {counts[table]}")
    print(f"  total rows: {total}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
