from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import (
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import TypeDecorator

from app.config import DEFAULT_CURRENCY
from app.database import Base

VALID_PLATFORMS = ("youtube", "instagram", "tiktok")

VALID_DEAL_STATUSES = (
    "created",
    "deadlines_set",
    "links_ready",
    "draft_sent",
    "revision_needed",
    "approved",
    "posted",
    "payment_sent",
)

VALID_PAYMENT_STATUSES = ("not_sent", "sent", "paid")

VALID_DRAFT_EVENT_TYPES = ("sent", "approved", "revision_requested")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class UTCDateTime(TypeDecorator):
    """Return timezone-aware UTC datetimes on both SQLite and Postgres.

    SQLite strips timezone info on DateTime(timezone=True); Postgres returns an
    aware datetime in the connection's timezone. Normalizing here keeps both
    databases consistent for templates and JSON responses.
    """

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    def process_result_value(self, value: datetime | None, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)


class User(Base):
    """Single creator account now; kept separate so manager roles can be added later."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)

    deals: Mapped[list["Deal"]] = relationship("Deal", back_populates="user")


class Deal(Base):
    """One deal card carrying a brand deal from agreement to payment."""

    __tablename__ = "deals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    brand_name: Mapped[str] = mapped_column(String(200), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default=DEFAULT_CURRENCY, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="created", nullable=False, index=True)

    # Step 2: deadlines
    draft_due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    feedback_due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    posting_due_date: Mapped[date | None] = mapped_column(Date, nullable=True)

    # Step 4: link to the actual draft + unguessable token for the brand's review page
    draft_link: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    brand_review_token: Mapped[str | None] = mapped_column(String(64), unique=True, index=True, nullable=True)

    # Step 7 (diagram step 9): payment tracking
    payment_status: Mapped[str] = mapped_column(String(20), default="not_sent", nullable=False)

    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    user: Mapped["User"] = relationship("User", back_populates="deals")
    platforms: Mapped[list["DealPlatform"]] = relationship(
        "DealPlatform",
        back_populates="deal",
        cascade="all, delete-orphan",
        order_by="DealPlatform.id",
    )
    draft_events: Mapped[list["DraftEvent"]] = relationship(
        "DraftEvent",
        back_populates="deal",
        cascade="all, delete-orphan",
        order_by="DraftEvent.created_at",
    )


class DealPlatform(Base):
    """Per-platform tracking link, promo code, live post URL, and manual metrics."""

    __tablename__ = "deal_platforms"
    __table_args__ = (UniqueConstraint("deal_id", "platform", name="uq_deal_platform"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    deal_id: Mapped[int] = mapped_column(ForeignKey("deals.id", ondelete="CASCADE"), nullable=False, index=True)
    platform: Mapped[str] = mapped_column(String(20), nullable=False)

    # Step 3: tracking link + promo code
    destination_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    short_code: Mapped[str | None] = mapped_column(String(32), unique=True, index=True, nullable=True)
    promo_code: Mapped[str | None] = mapped_column(String(100), nullable=True)
    click_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    # Step 6: live post
    live_post_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    posted_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)

    # Diagram step 7 (optional, entered by hand)
    views: Mapped[int | None] = mapped_column(Integer, nullable=True)
    retention_pct: Mapped[float | None] = mapped_column(Float, nullable=True)

    deal: Mapped["Deal"] = relationship("Deal", back_populates="platforms")


class DraftEvent(Base):
    """History log of Step 4 (sent) and Step 5 (approved / revision_requested)."""

    __tablename__ = "draft_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    deal_id: Mapped[int] = mapped_column(ForeignKey("deals.id", ondelete="CASCADE"), nullable=False, index=True)
    event_type: Mapped[str] = mapped_column(String(30), nullable=False)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)

    deal: Mapped["Deal"] = relationship("Deal", back_populates="draft_events")
