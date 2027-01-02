from sqlalchemy.orm import Session
import bcrypt

from app.models import User


def hash_password(password: str) -> str:
    """Hash a plaintext password using bcrypt. Never store plaintext passwords."""
    password_bytes = password.encode("utf-8")
    if len(password_bytes) > 72:
        raise ValueError("Password must be 72 bytes or fewer.")
    hashed = bcrypt.hashpw(password_bytes, bcrypt.gensalt())
    return hashed.decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    """Check a plaintext password against a stored bcrypt hash."""
    password_bytes = password.encode("utf-8")
    if len(password_bytes) > 72:
        return False
    return bcrypt.checkpw(password_bytes, password_hash.encode("utf-8"))


def register_creator(db: Session, email: str, password: str, display_name: str) -> User:
    """Create a creator user account (used only by the CLI script, never by an HTTP route)."""
    normalized_email = email.strip().lower()
    clean_name = display_name.strip()

    if not normalized_email or "@" not in normalized_email:
        raise ValueError("Please enter a valid email address.")
    if len(normalized_email) > 255:
        raise ValueError("Email must be 255 characters or fewer.")
    if not clean_name:
        raise ValueError("Display name is required.")
    if len(clean_name) > 120:
        raise ValueError("Display name must be 120 characters or fewer.")
    if len(password) < 8:
        raise ValueError("Password must be at least 8 characters.")

    existing = db.query(User).filter(User.email == normalized_email).first()
    if existing:
        raise ValueError(f"A user with email '{normalized_email}' already exists.")

    user = User(
        email=normalized_email,
        password_hash=hash_password(password),
        display_name=clean_name,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def authenticate_user(db: Session, email: str, password: str) -> User | None:
    """Verify login credentials and return the User, or None if invalid."""
    normalized_email = email.strip().lower()
    user = db.query(User).filter(User.email == normalized_email).first()
    if not user:
        return None
    if not verify_password(password, user.password_hash):
        return None
    return user


def get_user_by_id(db: Session, user_id: int) -> User | None:
    """Look up a user by ID."""
    return db.query(User).filter(User.id == user_id).first()
