from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation

from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from app.config import DEFAULT_CURRENCY
from app.models import (
    VALID_DEAL_STATUSES,
    VALID_PAYMENT_STATUSES,
    VALID_PLATFORMS,
    Deal,
    DealPlatform,
    DraftEvent,
)
from app.services.tracking_service import (
    build_brand_review_url,
    build_tracking_url,
    build_utm_url,
    generate_brand_review_token,
    generate_short_code,
    validate_http_url,
)

STATUS_LABELS = {
    "created": "Created",
    "deadlines_set": "Deadlines set",
    "links_ready": "Links ready",
    "draft_sent": "Draft sent",
    "revision_needed": "Revision needed",
    "approved": "Approved",
    "posted": "Posted",
    "payment_sent": "Payment sent",
}

STATUS_STEPS = {
    "created": 1,
    "deadlines_set": 2,
    "links_ready": 3,
    "draft_sent": 4,
    "revision_needed": 4,
    "approved": 5,
    "posted": 6,
    "payment_sent": 7,
}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _get_deal_entity(db: Session, user_id: int, deal_id: int) -> Deal:
    deal = (
        db.query(Deal)
        .options(joinedload(Deal.platforms), joinedload(Deal.draft_events))
        .filter(Deal.id == deal_id, Deal.user_id == user_id)
        .first()
    )
    if not deal:
        raise LookupError("Deal not found.")
    return deal


def _get_platform_entity(deal: Deal, platform_id: int) -> DealPlatform:
    for platform in deal.platforms:
        if platform.id == platform_id:
            return platform
    raise LookupError("Platform not found on this deal.")


def _draft_send_block_reason(deal: Deal) -> str | None:
    """Return why draft-send is blocked, or None when the action is allowed."""
    if deal.status not in ("links_ready", "draft_sent", "revision_needed"):
        if not any((deal.draft_due_date, deal.feedback_due_date, deal.posting_due_date)):
            return "Set at least one deadline before marking the draft as sent."
        if not (deal.platforms and all(bool(p.destination_url) for p in deal.platforms)):
            return "Add a destination URL for every platform before marking the draft as sent."
        return "Finish setting deadlines and platform links before marking the draft as sent."
    if not any((deal.draft_due_date, deal.feedback_due_date, deal.posting_due_date)):
        return "Set at least one deadline before marking the draft as sent."
    if not (deal.platforms and all(bool(p.destination_url) for p in deal.platforms)):
        return "Add a destination URL for every platform before marking the draft as sent."
    if not deal.draft_link:
        return "Attach a draft link before marking the draft as sent to the brand."
    return None


def _compute_next_deadline(deal: Deal) -> tuple[date | None, str | None]:
    if deal.status in ("created", "deadlines_set", "links_ready", "revision_needed"):
        candidates = (
            (deal.draft_due_date, "Draft due"),
            (deal.feedback_due_date, "Feedback due"),
            (deal.posting_due_date, "Posting due"),
        )
    elif deal.status == "draft_sent":
        candidates = (
            (deal.feedback_due_date, "Feedback due"),
            (deal.posting_due_date, "Posting due"),
        )
    elif deal.status == "approved":
        candidates = ((deal.posting_due_date, "Posting due"),)
    else:
        return None, None

    for due_date, label in candidates:
        if due_date is not None:
            return due_date, label
    return None, None


def _compute_next_action(deal: Deal) -> str:
    if deal.status == "created":
        return "Set deadlines"
    if deal.status == "deadlines_set":
        return "Add links & promo codes"
    if deal.status == "links_ready":
        return "Attach draft link & send to brand"
    if deal.status == "draft_sent":
        return "Waiting for brand decision on their review link"
    if deal.status == "revision_needed":
        return "Send revised draft to brand"
    if deal.status == "approved":
        return "Save live post URLs"
    if deal.status == "posted":
        return "Send for payment"
    if deal.status == "payment_sent":
        if deal.payment_status == "paid":
            return "Paid — deal complete"
        return "Mark payment as paid"
    return "Review deal"


def serialize_platform(platform: DealPlatform, deal: Deal) -> dict:
    utm_preview = None
    if platform.destination_url:
        utm_preview = build_utm_url(
            destination_url=platform.destination_url,
            platform=platform.platform,
            brand_name=deal.brand_name,
            deal_id=deal.id,
        )
    return {
        "id": platform.id,
        "deal_id": platform.deal_id,
        "platform": platform.platform,
        "destination_url": platform.destination_url,
        "short_code": platform.short_code,
        "tracking_url": build_tracking_url(platform.short_code),
        "utm_preview_url": utm_preview,
        "promo_code": platform.promo_code,
        "click_count": platform.click_count,
        "live_post_url": platform.live_post_url,
        "posted_at": platform.posted_at,
        "views": platform.views,
        "retention_pct": platform.retention_pct,
    }


def serialize_draft_event(event: DraftEvent) -> dict:
    return {
        "id": event.id,
        "deal_id": event.deal_id,
        "event_type": event.event_type,
        "note": event.note,
        "created_at": event.created_at,
    }


def serialize_deal(deal: Deal) -> dict:
    next_deadline, next_deadline_label = _compute_next_deadline(deal)
    all_have_links = bool(deal.platforms) and all(bool(p.destination_url) for p in deal.platforms)
    all_posted = bool(deal.platforms) and all(bool(p.live_post_url) for p in deal.platforms)
    status_label = "Paid" if deal.payment_status == "paid" else STATUS_LABELS.get(deal.status, deal.status)
    draft_send_block_reason = _draft_send_block_reason(deal)

    return {
        "id": deal.id,
        "user_id": deal.user_id,
        "brand_name": deal.brand_name,
        "amount": deal.amount,
        "currency": deal.currency,
        "formatted_amount": f"{deal.currency} {deal.amount:,.2f}",
        "status": deal.status,
        "status_label": status_label,
        "step_number": STATUS_STEPS.get(deal.status, 1),
        "draft_due_date": deal.draft_due_date,
        "feedback_due_date": deal.feedback_due_date,
        "posting_due_date": deal.posting_due_date,
        "next_deadline": next_deadline,
        "next_deadline_label": next_deadline_label,
        "next_action": _compute_next_action(deal),
        "draft_link": deal.draft_link,
        "brand_review_token": deal.brand_review_token,
        "brand_review_url": build_brand_review_url(deal.brand_review_token),
        "payment_status": deal.payment_status,
        "notes": deal.notes,
        "all_platforms_have_links": all_have_links,
        "all_platforms_posted": all_posted,
        "can_send_draft": draft_send_block_reason is None,
        "draft_send_block_reason": draft_send_block_reason,
        "can_edit_draft_link": deal.status not in ("approved", "posted", "payment_sent"),
        "created_at": deal.created_at,
        "updated_at": deal.updated_at,
        "platforms": [serialize_platform(p, deal) for p in deal.platforms],
        "draft_events": [serialize_draft_event(e) for e in deal.draft_events],
    }


def list_deals(db: Session, user_id: int, status_filter: str | None = None) -> list[dict]:
    """List all deals for a creator, optionally filtered by status."""
    query = (
        db.query(Deal)
        .options(joinedload(Deal.platforms), joinedload(Deal.draft_events))
        .filter(Deal.user_id == user_id)
    )
    if status_filter:
        clean_status = status_filter.strip().lower()
        if clean_status not in VALID_DEAL_STATUSES:
            raise ValueError(f"Invalid status filter '{status_filter}'.")
        query = query.filter(Deal.status == clean_status)

    deals = query.order_by(Deal.created_at.desc(), Deal.id.desc()).all()
    return [serialize_deal(deal) for deal in deals]


def get_deal_status_counts(db: Session, user_id: int) -> dict[str, int]:
    """Count a creator's deals per status, plus the total under 'all' (never affected by tab filter)."""
    rows = (
        db.query(Deal.status, func.count(Deal.id))
        .filter(Deal.user_id == user_id)
        .group_by(Deal.status)
        .all()
    )
    counts = {"all": 0, **{status: 0 for status in VALID_DEAL_STATUSES}}
    for status_value, count in rows:
        counts["all"] += count
        if status_value in counts:
            counts[status_value] = count
    return counts


def create_deal(
    db: Session,
    user_id: int,
    brand_name: str,
    platforms: list[str],
    amount: Decimal | str | int | float,
    currency: str = DEFAULT_CURRENCY,
    notes: str | None = None,
) -> dict:
    """Step 1: Create a new brand deal card with selected platforms."""
    clean_brand = brand_name.strip()
    if not clean_brand:
        raise ValueError("Brand name is required.")
    if len(clean_brand) > 200:
        raise ValueError("Brand name must be 200 characters or fewer.")

    unique_platforms: list[str] = []
    for raw_platform in platforms:
        name = raw_platform.strip().lower()
        if name not in VALID_PLATFORMS:
            raise ValueError(f"Unsupported platform '{raw_platform}'. Choose from: {', '.join(VALID_PLATFORMS)}.")
        if name not in unique_platforms:
            unique_platforms.append(name)

    if not unique_platforms:
        raise ValueError("Select at least one platform (YouTube, Instagram, or TikTok).")

    try:
        decimal_amount = Decimal(str(amount))
    except (InvalidOperation, ValueError):
        raise ValueError("Amount must be a valid number.")

    if not decimal_amount.is_finite():
        raise ValueError("Amount must be a finite number.")

    max_amount = Decimal("9999999999.99")
    if abs(decimal_amount) > max_amount:
        raise ValueError("Amount must be 9999999999.99 or less.")

    try:
        decimal_amount = decimal_amount.quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        raise ValueError("Amount must be a valid number.")

    if decimal_amount <= 0:
        raise ValueError("Amount must be greater than zero.")
    if decimal_amount > max_amount:
        raise ValueError("Amount must be 9999999999.99 or less.")

    clean_currency = (currency or DEFAULT_CURRENCY).strip().upper()
    if len(clean_currency) != 3 or not clean_currency.isalpha():
        raise ValueError("Currency must be a 3-letter ISO code (e.g. INR, USD, EUR).")

    clean_notes = notes.strip() if notes and notes.strip() else None

    deal = Deal(
        user_id=user_id,
        brand_name=clean_brand,
        amount=decimal_amount,
        currency=clean_currency,
        status="created",
        payment_status="not_sent",
        notes=clean_notes,
    )
    for platform_name in unique_platforms:
        deal.platforms.append(DealPlatform(platform=platform_name))

    db.add(deal)
    db.commit()
    return get_deal(db, user_id, deal.id)


def get_deal(db: Session, user_id: int, deal_id: int) -> dict:
    """Fetch a single deal card with computed workflow fields."""
    deal = _get_deal_entity(db, user_id, deal_id)
    return serialize_deal(deal)


def set_deal_deadlines(
    db: Session,
    user_id: int,
    deal_id: int,
    draft_due_date: date | None,
    feedback_due_date: date | None,
    posting_due_date: date | None,
) -> dict:
    """Step 2: Save draft, feedback, and posting deadlines on a deal card."""
    if not any((draft_due_date, feedback_due_date, posting_due_date)):
        raise ValueError("Enter at least one deadline date.")

    if draft_due_date and feedback_due_date and feedback_due_date < draft_due_date:
        raise ValueError("Feedback due date cannot be earlier than the draft due date.")
    if feedback_due_date and posting_due_date and posting_due_date < feedback_due_date:
        raise ValueError("Posting due date cannot be earlier than the feedback due date.")
    if draft_due_date and posting_due_date and posting_due_date < draft_due_date:
        raise ValueError("Posting due date cannot be earlier than the draft due date.")

    deal = _get_deal_entity(db, user_id, deal_id)
    deal.draft_due_date = draft_due_date
    deal.feedback_due_date = feedback_due_date
    deal.posting_due_date = posting_due_date

    if deal.status == "created":
        deal.status = "deadlines_set"

    deal.updated_at = _utcnow()
    db.commit()
    return get_deal(db, user_id, deal_id)


def set_platform_link_and_code(
    db: Session,
    user_id: int,
    deal_id: int,
    platform_id: int,
    destination_url: str | None,
    promo_code: str | None,
) -> dict:
    """Step 3: Save a platform's brand destination URL (creates /r/{short_code}) and promo code."""
    deal = _get_deal_entity(db, user_id, deal_id)
    platform = _get_platform_entity(deal, platform_id)

    clean_url = destination_url.strip() if destination_url else ""
    if clean_url:
        validated_url = validate_http_url(clean_url)
        platform.destination_url = validated_url
        if not platform.short_code:
            platform.short_code = generate_short_code(db)
    else:
        if platform.live_post_url:
            raise ValueError("Cannot clear the destination URL after a live post URL is saved.")
        if platform.short_code:
            raise ValueError("Cannot clear the destination URL once a short_code has been created.")
        platform.destination_url = None

    clean_code = promo_code.strip() if promo_code and promo_code.strip() else None
    if clean_code and len(clean_code) > 100:
        raise ValueError("Promo code must be 100 characters or fewer.")
    platform.promo_code = clean_code

    all_have_links = bool(deal.platforms) and all(bool(p.destination_url) for p in deal.platforms)
    if all_have_links and deal.status in ("created", "deadlines_set"):
        deal.status = "links_ready"

    deal.updated_at = _utcnow()
    db.commit()
    return get_deal(db, user_id, deal_id)


def attach_draft_link(db: Session, user_id: int, deal_id: int, draft_link: str) -> dict:
    """Step 4: Attach the draft URL and instantly create the brand's review link (reused on revisions)."""
    if not draft_link or not draft_link.strip():
        raise ValueError("Draft link is required.")
    clean_link = validate_http_url(draft_link)

    deal = _get_deal_entity(db, user_id, deal_id)
    if deal.status in ("approved", "posted", "payment_sent"):
        raise ValueError("Cannot change the draft link after the draft has been approved.")
    deal.draft_link = clean_link
    if not deal.brand_review_token:
        deal.brand_review_token = generate_brand_review_token()
    deal.updated_at = _utcnow()
    db.commit()
    return get_deal(db, user_id, deal_id)


def log_draft_sent(db: Session, user_id: int, deal_id: int, note: str | None = None) -> dict:
    """Step 4: Manually log that a draft (or revised draft) was sent to the brand."""
    deal = _get_deal_entity(db, user_id, deal_id)
    block_reason = _draft_send_block_reason(deal)
    if block_reason:
        raise ValueError(block_reason)
    if not deal.brand_review_token:
        deal.brand_review_token = generate_brand_review_token()

    clean_note = note.strip() if note and note.strip() else None
    deal.draft_events.append(DraftEvent(event_type="sent", note=clean_note))
    deal.status = "draft_sent"
    deal.updated_at = _utcnow()
    db.commit()
    return get_deal(db, user_id, deal_id)


def log_draft_decision(
    db: Session,
    user_id: int,
    deal_id: int,
    approved: bool,
    note: str | None = None,
) -> dict:
    """Step 5: Record brand approval (Yes -> approved) or rejection (No -> revision_needed)."""
    deal = _get_deal_entity(db, user_id, deal_id)
    if deal.status != "draft_sent":
        raise ValueError("Log 'draft sent' before the brand can approve or request a revision.")

    clean_note = note.strip() if note and note.strip() else None
    if approved:
        deal.draft_events.append(DraftEvent(event_type="approved", note=clean_note))
        deal.status = "approved"
    else:
        deal.draft_events.append(DraftEvent(event_type="revision_requested", note=clean_note))
        deal.status = "revision_needed"

    deal.updated_at = _utcnow()
    db.commit()
    return get_deal(db, user_id, deal_id)


def get_brand_review(db: Session, token: str) -> dict:
    """Return the brand-facing review state for an unguessable brand review token."""
    deal = (
        db.query(Deal)
        .options(joinedload(Deal.draft_events))
        .filter(Deal.brand_review_token == token)
        .first()
    )
    if not deal:
        raise LookupError("This brand review link is not valid.")

    latest_sent_note = next(
        (event.note for event in reversed(deal.draft_events) if event.event_type == "sent" and event.note),
        None,
    )
    return {
        "deal_id": deal.id,
        "brand_name": deal.brand_name,
        "status": deal.status,
        "status_label": STATUS_LABELS.get(deal.status, deal.status),
        "draft_link": deal.draft_link,
        "can_decide": deal.status == "draft_sent" and bool(deal.draft_link),
        "latest_sent_note": latest_sent_note,
        "draft_events": [serialize_draft_event(e) for e in deal.draft_events],
    }


def record_brand_decision(db: Session, token: str, approved: bool, note: str | None = None) -> dict:
    """Step 5: Brand approves or requests a revision through its review link; returns brand review state."""
    deal = db.query(Deal).filter(Deal.brand_review_token == token).first()
    if not deal:
        raise LookupError("This brand review link is not valid.")
    log_draft_decision(db, user_id=deal.user_id, deal_id=deal.id, approved=approved, note=note)
    return get_brand_review(db, token=token)


def save_live_post_url(
    db: Session,
    user_id: int,
    deal_id: int,
    platform_id: int,
    live_post_url: str,
) -> dict:
    """Step 6: Save the live post URL for a platform. Moves deal to 'posted' once all are saved."""
    deal = _get_deal_entity(db, user_id, deal_id)
    if deal.status not in ("approved", "posted", "payment_sent"):
        raise ValueError("Draft must be approved before saving live post URLs.")

    platform = _get_platform_entity(deal, platform_id)
    platform.live_post_url = validate_http_url(live_post_url)
    platform.posted_at = _utcnow()

    if deal.status == "approved" and all(bool(p.live_post_url) for p in deal.platforms):
        deal.status = "posted"

    deal.updated_at = _utcnow()
    db.commit()
    return get_deal(db, user_id, deal_id)


def update_manual_metrics(
    db: Session,
    user_id: int,
    deal_id: int,
    platform_id: int,
    views: int | None,
    retention_pct: float | None,
) -> dict:
    """Diagram step 7 (optional): Enter views and retention % manually for a platform."""
    if views is not None:
        if not isinstance(views, int) or isinstance(views, bool):
            raise ValueError("Views must be a whole number.")
        if views < 0:
            raise ValueError("Views cannot be negative.")
        if views > 2_147_483_647:
            raise ValueError("Views must be 2147483647 or fewer.")
    if retention_pct is not None and not (0 <= retention_pct <= 100):
        raise ValueError("Retention % must be between 0 and 100.")

    deal = _get_deal_entity(db, user_id, deal_id)
    platform = _get_platform_entity(deal, platform_id)
    platform.views = views
    platform.retention_pct = round(retention_pct, 2) if retention_pct is not None else None
    deal.updated_at = _utcnow()
    db.commit()
    return get_deal(db, user_id, deal_id)


def update_payment_status(
    db: Session,
    user_id: int,
    deal_id: int,
    payment_status: str,
) -> dict:
    """Step 7 (diagram step 9): Track payment status (not_sent -> sent -> paid)."""
    clean_status = payment_status.strip().lower()
    if clean_status not in VALID_PAYMENT_STATUSES:
        raise ValueError(f"Invalid payment status. Choose from: {', '.join(VALID_PAYMENT_STATUSES)}.")

    deal = _get_deal_entity(db, user_id, deal_id)
    if clean_status in ("sent", "paid") and deal.status not in ("posted", "payment_sent"):
        raise ValueError("Save live post URLs for all platforms before updating payment status.")

    deal.payment_status = clean_status
    if clean_status in ("sent", "paid"):
        deal.status = "payment_sent"
    elif clean_status == "not_sent" and deal.status == "payment_sent":
        deal.status = "posted"

    deal.updated_at = _utcnow()
    db.commit()
    return get_deal(db, user_id, deal_id)


def move_deal_to_next_step(db: Session, user_id: int, deal_id: int) -> dict:
    """Advance the deal card one step forward when prerequisites for the current step are met."""
    deal = _get_deal_entity(db, user_id, deal_id)

    if deal.status == "created":
        if not any((deal.draft_due_date, deal.feedback_due_date, deal.posting_due_date)):
            raise ValueError("Set at least one deadline before moving to the next step.")
        deal.status = "deadlines_set"
        deal.updated_at = _utcnow()
        db.commit()
        return get_deal(db, user_id, deal_id)

    if deal.status == "deadlines_set":
        if not (deal.platforms and all(bool(p.destination_url) for p in deal.platforms)):
            raise ValueError("Add a destination URL for every platform before moving on.")
        deal.status = "links_ready"
        deal.updated_at = _utcnow()
        db.commit()
        return get_deal(db, user_id, deal_id)

    if deal.status in ("links_ready", "revision_needed"):
        return log_draft_sent(db, user_id, deal_id)

    if deal.status == "draft_sent":
        raise ValueError("Record the brand's decision (approved or revision requested) to continue.")

    if deal.status == "approved":
        if not (deal.platforms and all(bool(p.live_post_url) for p in deal.platforms)):
            raise ValueError("Save the live post URL for every platform before moving to posted.")
        deal.status = "posted"
        deal.updated_at = _utcnow()
        db.commit()
        return get_deal(db, user_id, deal_id)

    if deal.status == "posted":
        return update_payment_status(db, user_id, deal_id, "sent")

    if deal.status == "payment_sent":
        if deal.payment_status != "paid":
            return update_payment_status(db, user_id, deal_id, "paid")
        raise ValueError("This deal is already marked as paid.")

    raise ValueError("Cannot advance this deal.")
