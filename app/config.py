import os
from dotenv import load_dotenv

load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./cremob.db")

_BAD_SECRET_KEYS = {
    "",
    "dev-change-me-before-deploy",
    "replace-this-with-a-long-random-string",
}


def validate_secret_key(value: str | None) -> str:
    """Return a usable SECRET_KEY or stop with a clear error."""
    clean = (value or "").strip()
    if clean in _BAD_SECRET_KEYS:
        raise RuntimeError(
            "SECRET_KEY is missing or still set to a placeholder. "
            "Set SECRET_KEY to a long random value in your environment or .env (see .env.example)."
        )
    return clean


SECRET_KEY = validate_secret_key(os.getenv("SECRET_KEY"))
BASE_URL = os.getenv("BASE_URL", "http://127.0.0.1:8000").rstrip("/")
DEFAULT_CURRENCY = os.getenv("DEFAULT_CURRENCY", "INR").upper()
COOKIE_SECURE = os.getenv("COOKIE_SECURE", "false").lower() == "true"
