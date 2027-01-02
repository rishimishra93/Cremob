from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.config import DATABASE_URL

IS_SQLITE = DATABASE_URL.startswith("sqlite")

# SQLite needs check_same_thread=False because FastAPI can handle requests across
# multiple threads. Postgres uses UTC session time so TIMESTAMPTZ values come back
# in UTC regardless of the server's timezone setting.
connect_args = (
    {"check_same_thread": False} if IS_SQLITE else {"options": "-c timezone=UTC"}
)

# pool_pre_ping avoids stale connections on hosted Postgres (e.g. Neon) that closes idle ones.
engine = create_engine(
    DATABASE_URL,
    connect_args=connect_args,
    pool_pre_ping=not IS_SQLITE,
)


# SQLite-specific: turn on foreign key enforcement so cascade deletes work.
if IS_SQLITE:
    @event.listens_for(engine, "connect")
    def _enable_sqlite_foreign_keys(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class Base(DeclarativeBase):
    pass


def get_db():
    """FastAPI dependency that opens a DB session per request and closes it after."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
