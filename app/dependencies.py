from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import User
from app.services.auth_service import get_user_by_id


def get_current_user_optional(request: Request, db: Session = Depends(get_db)) -> User | None:
    """Return the signed-in User from the session cookie, or None if logged out."""
    user_id = request.session.get("user_id")
    if not isinstance(user_id, int):
        return None
    return get_user_by_id(db, user_id)


def get_current_user_api(user: User | None = Depends(get_current_user_optional)) -> User:
    """Auth guard for JSON API routes: returns 401 JSON if not signed in."""
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
        )
    return user


def require_user_page(user: User | None = Depends(get_current_user_optional)) -> User:
    """Auth guard for HTML routes: redirects to /login if not signed in."""
    if not user:
        raise HTTPException(
            status_code=status.HTTP_303_SEE_OTHER,
            headers={"Location": "/login"},
        )
    return user
