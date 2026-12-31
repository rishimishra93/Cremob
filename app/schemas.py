from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.config import DEFAULT_CURRENCY


class LoginRequest(BaseModel):
    email: str
    password: str


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    display_name: str
    created_at: datetime


class DealCreateRequest(BaseModel):
    brand_name: str
    platforms: list[str]
    amount: Decimal
    currency: str = DEFAULT_CURRENCY
    notes: str | None = None


class DealStatusCountsResponse(BaseModel):
    all: int
    created: int
    deadlines_set: int
    links_ready: int
    draft_sent: int
    revision_needed: int
    approved: int
    posted: int
    payment_sent: int


class DealDeadlinesRequest(BaseModel):
    draft_due_date: date | None = None
    feedback_due_date: date | None = None
    posting_due_date: date | None = None


class PlatformTrackingRequest(BaseModel):
    destination_url: str | None = None
    promo_code: str | None = None


class DraftLinkRequest(BaseModel):
    draft_link: str


class DraftSendRequest(BaseModel):
    note: str | None = None


class DraftDecisionRequest(BaseModel):
    approved: bool
    note: str | None = None


class LivePostRequest(BaseModel):
    live_post_url: str


class ManualMetricsRequest(BaseModel):
    views: int | None = None
    retention_pct: float | None = None


class PaymentStatusRequest(BaseModel):
    payment_status: Literal["not_sent", "sent", "paid"]


class DealPlatformResponse(BaseModel):
    id: int
    deal_id: int
    platform: str
    destination_url: str | None
    short_code: str | None
    tracking_url: str | None
    utm_preview_url: str | None
    promo_code: str | None
    click_count: int
    live_post_url: str | None
    posted_at: datetime | None
    views: int | None
    retention_pct: float | None


class DraftEventResponse(BaseModel):
    id: int
    deal_id: int
    event_type: str
    note: str | None
    created_at: datetime


class DealResponse(BaseModel):
    id: int
    user_id: int
    brand_name: str
    amount: Decimal
    currency: str
    formatted_amount: str
    status: str
    status_label: str
    step_number: int
    draft_due_date: date | None
    feedback_due_date: date | None
    posting_due_date: date | None
    next_deadline: date | None
    next_deadline_label: str | None
    next_action: str
    draft_link: str | None
    brand_review_token: str | None
    brand_review_url: str | None
    payment_status: str
    notes: str | None
    all_platforms_have_links: bool
    all_platforms_posted: bool
    can_send_draft: bool
    draft_send_block_reason: str | None
    can_edit_draft_link: bool
    created_at: datetime
    updated_at: datetime
    platforms: list[DealPlatformResponse]
    draft_events: list[DraftEventResponse]


class BrandReviewResponse(BaseModel):
    deal_id: int
    brand_name: str
    status: str
    status_label: str
    draft_link: str | None
    can_decide: bool
    latest_sent_note: str | None
    draft_events: list[DraftEventResponse]


class TrackingClickResponse(BaseModel):
    short_code: str
    platform: str
    destination_url: str
    redirect_url: str
    click_count: int
