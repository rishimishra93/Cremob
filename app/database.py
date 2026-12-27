from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.config import DATABASE_URL

# SQLite needs check_same_thread=False because FastAPI can handle
# requests across multiple threads.
connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}

engine = create_engine(DATABASE_URL, connect_args=connect_args)


# Turn on foreign key enforcement for SQLite so cascade deletes work.
if DATABASE_URL.startswith("sqlite"):
    @event.listens_for(engine, "connect")
    def _enable_sqlite_foreign_keys(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class Base(DeclarativeBase):
    pass


def ensure_deal_columns():
    """Add newer deal columns to an existing SQLite DB created by an earlier version."""
    if not DATABASE_URL.startswith("sqlite"):
        return
    with engine.begin() as conn:
        columns = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(deals)")}
        if "draft_link" not in columns:
            conn.exec_driver_sql("ALTER TABLE deals ADD COLUMN draft_link VARCHAR(2048)")
        if "brand_review_token" not in columns:
            conn.exec_driver_sql("ALTER TABLE deals ADD COLUMN brand_review_token VARCHAR(64)")
            conn.exec_driver_sql(
                "CREATE UNIQUE INDEX IF NOT EXISTS ix_deals_brand_review_token "
                "ON deals (brand_review_token)"
            )


def get_db():
    """FastAPI dependency that opens a DB session per request and closes it after."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
