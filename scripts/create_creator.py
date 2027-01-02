r"""CLI script to create the creator account.

Run from the project root (D:\Cremob):
    .venv\Scripts\python.exe -m scripts.create_creator

Uses a hidden password prompt and stores only the bcrypt hash.
"""

import getpass
import sys

from sqlalchemy import inspect
from sqlalchemy.exc import OperationalError

from app.database import SessionLocal, engine
from app.services.auth_service import register_creator


def _prompt_password(prompt: str) -> str:
    """Prompt for a password without revealing it (shows '*' on Python 3.14+)."""
    try:
        return getpass.getpass(prompt, echo_char="*")
    except TypeError:
        return getpass.getpass(prompt)


def main() -> int:
    try:
        tables_ready = inspect(engine).has_table("users")
    except OperationalError:
        print("Error: Cannot connect to the database. Check DATABASE_URL in .env.")
        return 1
    if not tables_ready:
        print("Error: Database tables are missing. Run migrations first:")
        print("    alembic upgrade head")
        return 1

    print("Create cremob creator account")
    print("-" * 32)

    email = input("Email: ").strip()
    display_name = input("Display name: ").strip()
    print("Note: Password is hidden (shown as *). Minimum 8 characters.")
    password = _prompt_password("Password:")
    confirm = _prompt_password("Confirm password:")

    if not password:
        print("Error: No password was received. Please type it in a regular Windows PowerShell or Terminal window.")
        return 1

    if password != confirm:
        print("Error: Passwords do not match.")
        return 1

    db = SessionLocal()
    try:
        user = register_creator(
            db=db,
            email=email,
            password=password,
            display_name=display_name,
        )
    except ValueError as exc:
        print(f"Error: {exc}")
        return 1
    finally:
        db.close()

    print(f"Created creator account: {user.display_name} <{user.email}> (id={user.id})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
