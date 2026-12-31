from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import get_current_user_api
from app.models import User
from app.schemas import (
    BrandReviewResponse,
    DealCreateRequest,
    DealDeadlinesRequest,
    DealResponse,
    DealStatusCountsResponse,
    DraftDecisionRequest,
    DraftLinkRequest,
    DraftSendRequest,
    LivePostRequest,
    LoginRequest,
    ManualMetricsRequest,
    PaymentStatusRequest,
    PlatformTrackingRequest,
    TrackingClickResponse,
    UserResponse,
)
from app.services import deal_service, tracking_service
from app.services.auth_service import authenticate_user

router = APIRouter(prefix="/api", tags=["api"])


def _handle_service_error(exc: Exception):
    if isinstance(exc, LookupError):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, ValueError):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    raise exc


# --- Auth ---

@router.post("/auth/login", response_model=UserResponse)
def api_login(payload: LoginRequest, request: Request, db: Session = Depends(get_db)):
    user = authenticate_user(db, email=payload.email, password=payload.password)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )
    request.session["user_id"] = user.id
    return user


@router.post("/auth/logout")
def api_logout(request: Request):
    request.session.clear()
    return {"status": "logged_out"}


@router.get("/auth/me", response_model=UserResponse)
def api_me(current_user: User = Depends(get_current_user_api)):
    return current_user


# --- Deals ---

@router.get("/deals", response_model=list[DealResponse])
def api_list_deals(
    status_filter: str | None = Query(default=None, alias="status"),
    current_user: User = Depends(get_current_user_api),
    db: Session = Depends(get_db),
):
    try:
        return deal_service.list_deals(db, user_id=current_user.id, status_filter=status_filter)
    except (ValueError, LookupError) as exc:
        _handle_service_error(exc)


@router.post("/deals", response_model=DealResponse, status_code=status.HTTP_201_CREATED)
def api_create_deal(
    payload: DealCreateRequest,
    current_user: User = Depends(get_current_user_api),
    db: Session = Depends(get_db),
):
    try:
        return deal_service.create_deal(
            db,
            user_id=current_user.id,
            brand_name=payload.brand_name,
            platforms=payload.platforms,
            amount=payload.amount,
            currency=payload.currency,
            notes=payload.notes,
        )
    except (ValueError, LookupError) as exc:
        _handle_service_error(exc)


@router.get("/deals/status-counts", response_model=DealStatusCountsResponse)
def api_get_deal_status_counts(
    current_user: User = Depends(get_current_user_api),
    db: Session = Depends(get_db),
):
    return deal_service.get_deal_status_counts(db, user_id=current_user.id)


@router.get("/deals/{deal_id}", response_model=DealResponse)
def api_get_deal(
    deal_id: int,
    current_user: User = Depends(get_current_user_api),
    db: Session = Depends(get_db),
):
    try:
        return deal_service.get_deal(db, user_id=current_user.id, deal_id=deal_id)
    except (ValueError, LookupError) as exc:
        _handle_service_error(exc)


@router.patch("/deals/{deal_id}/deadlines", response_model=DealResponse)
def api_set_deal_deadlines(
    deal_id: int,
    payload: DealDeadlinesRequest,
    current_user: User = Depends(get_current_user_api),
    db: Session = Depends(get_db),
):
    try:
        return deal_service.set_deal_deadlines(
            db,
            user_id=current_user.id,
            deal_id=deal_id,
            draft_due_date=payload.draft_due_date,
            feedback_due_date=payload.feedback_due_date,
            posting_due_date=payload.posting_due_date,
        )
    except (ValueError, LookupError) as exc:
        _handle_service_error(exc)


@router.patch("/deals/{deal_id}/platforms/{platform_id}/tracking", response_model=DealResponse)
def api_set_platform_tracking(
    deal_id: int,
    platform_id: int,
    payload: PlatformTrackingRequest,
    current_user: User = Depends(get_current_user_api),
    db: Session = Depends(get_db),
):
    try:
        return deal_service.set_platform_link_and_code(
            db,
            user_id=current_user.id,
            deal_id=deal_id,
            platform_id=platform_id,
            destination_url=payload.destination_url,
            promo_code=payload.promo_code,
        )
    except (ValueError, LookupError) as exc:
        _handle_service_error(exc)


@router.patch("/deals/{deal_id}/draft/link", response_model=DealResponse)
def api_attach_draft_link(
    deal_id: int,
    payload: DraftLinkRequest,
    current_user: User = Depends(get_current_user_api),
    db: Session = Depends(get_db),
):
    try:
        return deal_service.attach_draft_link(
            db,
            user_id=current_user.id,
            deal_id=deal_id,
            draft_link=payload.draft_link,
        )
    except (ValueError, LookupError) as exc:
        _handle_service_error(exc)


@router.post("/deals/{deal_id}/draft/send", response_model=DealResponse)
def api_log_draft_sent(
    deal_id: int,
    payload: DraftSendRequest | None = None,
    current_user: User = Depends(get_current_user_api),
    db: Session = Depends(get_db),
):
    try:
        note = payload.note if payload else None
        return deal_service.log_draft_sent(db, user_id=current_user.id, deal_id=deal_id, note=note)
    except (ValueError, LookupError) as exc:
        _handle_service_error(exc)


@router.post("/deals/{deal_id}/draft/decision", response_model=DealResponse)
def api_log_draft_decision(
    deal_id: int,
    payload: DraftDecisionRequest,
    current_user: User = Depends(get_current_user_api),
    db: Session = Depends(get_db),
):
    try:
        return deal_service.log_draft_decision(
            db,
            user_id=current_user.id,
            deal_id=deal_id,
            approved=payload.approved,
            note=payload.note,
        )
    except (ValueError, LookupError) as exc:
        _handle_service_error(exc)


@router.patch("/deals/{deal_id}/platforms/{platform_id}/post", response_model=DealResponse)
def api_save_live_post_url(
    deal_id: int,
    platform_id: int,
    payload: LivePostRequest,
    current_user: User = Depends(get_current_user_api),
    db: Session = Depends(get_db),
):
    try:
        return deal_service.save_live_post_url(
            db,
            user_id=current_user.id,
            deal_id=deal_id,
            platform_id=platform_id,
            live_post_url=payload.live_post_url,
        )
    except (ValueError, LookupError) as exc:
        _handle_service_error(exc)


@router.patch("/deals/{deal_id}/platforms/{platform_id}/metrics", response_model=DealResponse)
def api_update_manual_metrics(
    deal_id: int,
    platform_id: int,
    payload: ManualMetricsRequest,
    current_user: User = Depends(get_current_user_api),
    db: Session = Depends(get_db),
):
    try:
        return deal_service.update_manual_metrics(
            db,
            user_id=current_user.id,
            deal_id=deal_id,
            platform_id=platform_id,
            views=payload.views,
            retention_pct=payload.retention_pct,
        )
    except (ValueError, LookupError) as exc:
        _handle_service_error(exc)


@router.patch("/deals/{deal_id}/payment", response_model=DealResponse)
def api_update_payment_status(
    deal_id: int,
    payload: PaymentStatusRequest,
    current_user: User = Depends(get_current_user_api),
    db: Session = Depends(get_db),
):
    try:
        return deal_service.update_payment_status(
            db,
            user_id=current_user.id,
            deal_id=deal_id,
            payment_status=payload.payment_status,
        )
    except (ValueError, LookupError) as exc:
        _handle_service_error(exc)


@router.post("/deals/{deal_id}/next", response_model=DealResponse)
def api_move_deal_to_next_step(
    deal_id: int,
    current_user: User = Depends(get_current_user_api),
    db: Session = Depends(get_db),
):
    try:
        return deal_service.move_deal_to_next_step(db, user_id=current_user.id, deal_id=deal_id)
    except (ValueError, LookupError) as exc:
        _handle_service_error(exc)


# --- Brand review (token-based, no creator login) ---

@router.get("/brand/{token}", response_model=BrandReviewResponse)
def api_get_brand_review(token: str, db: Session = Depends(get_db)):
    try:
        return deal_service.get_brand_review(db, token=token)
    except (ValueError, LookupError) as exc:
        _handle_service_error(exc)


@router.post("/brand/{token}/decision", response_model=BrandReviewResponse)
def api_brand_decision(
    token: str,
    payload: DraftDecisionRequest,
    db: Session = Depends(get_db),
):
    try:
        return deal_service.record_brand_decision(
            db,
            token=token,
            approved=payload.approved,
            note=payload.note,
        )
    except (ValueError, LookupError) as exc:
        _handle_service_error(exc)


# --- Tracking ---

@router.get("/tracking/{short_code}", response_model=TrackingClickResponse)
def api_track_link_click(short_code: str, db: Session = Depends(get_db)):
    """Count a click on short_code and return the destination URL with UTM parameters."""
    try:
        return tracking_service.count_link_click(db, short_code=short_code)
    except (ValueError, LookupError) as exc:
        _handle_service_error(exc)
