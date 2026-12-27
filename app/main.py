from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.orm import Session
from starlette.middleware.sessions import SessionMiddleware

from app import models  # noqa: F401 - ensures models are registered on Base.metadata
from app.config import COOKIE_SECURE, SECRET_KEY
from app.database import Base, engine, ensure_deal_columns, get_db
from app.routes import api, pages, redirect

STATIC_DIR = Path(__file__).resolve().parent / "static"


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Create SQLite tables automatically on startup if they don't exist yet.
    Base.metadata.create_all(bind=engine)
    ensure_deal_columns()
    yield


app = FastAPI(title="cremob", lifespan=lifespan)

# Signed HTTP-only session cookie (works for Jinja2/HTMX now and React later via credentials: "include").
app.add_middleware(
    SessionMiddleware,
    secret_key=SECRET_KEY,
    session_cookie="cremob_session",
    max_age=60 * 60 * 24 * 7,
    same_site="lax",
    https_only=COOKIE_SECURE,
)

STATIC_DIR.mkdir(exist_ok=True)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

app.include_router(api.router)
app.include_router(redirect.router)
app.include_router(pages.router)


@app.get("/health")
def health_check(db: Session = Depends(get_db)):
    db.execute(text("SELECT 1"))
    return {"status": "ok", "database": "connected"}
