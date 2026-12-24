from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.database import get_db
from app.services.tracking_service import count_link_click

router = APIRouter(tags=["tracking"])


@router.get("/r/{short_code}")
def redirect_tracking_link(short_code: str, db: Session = Depends(get_db)):
    """Increment click count for short_code and redirect (307) with UTM params."""
    try:
        result = count_link_click(db, short_code=short_code)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))

    return RedirectResponse(url=result["redirect_url"], status_code=status.HTTP_307_TEMPORARY_REDIRECT)
