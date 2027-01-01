import os

from sqlalchemy.engine import make_url

# Tests need a real (non-placeholder) SECRET_KEY because app.config validates it at import time.
os.environ.setdefault("SECRET_KEY", "test-secret-key-for-pytest-only")

TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")


def assert_safe_test_database(url: str) -> str:
    """Refuse any database whose name does not contain 'test', so real data is never wiped."""
    db_name = make_url(url).database or ""
    if "test" not in db_name.lower():
        raise RuntimeError(
            "Refusing to run tests: the target database name must contain 'test'. "
            "Set TEST_DATABASE_URL to a separate test database."
        )
    return url


if TEST_DATABASE_URL:
    from app.config import normalize_database_url

    TEST_DATABASE_URL = normalize_database_url(assert_safe_test_database(TEST_DATABASE_URL))
    # Alembic's env.py reads DATABASE_URL from app/config.py, so point it at the test DB.
    os.environ["DATABASE_URL"] = TEST_DATABASE_URL
