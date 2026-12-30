from datetime import date
from pathlib import Path

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request, status
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app.config import DEFAULT_CURRENCY
from app.database import get_db
from app.dependencies import get_current_user_optional, require_user_page
from app.models import User
from app.services import deal_service
from app.services.auth_service import authenticate_user

router = APIRouter(tags=["pages"])

TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

PLATFORM_OPTIONS = [
    ("youtube", "YouTube"),
    ("instagram", "Instagram"),
    ("tiktok", "TikTok"),
]

STATUS_OPTIONS = list(deal_service.STATUS_LABELS.items())

WORKFLOW_STEPS = [
    (1, "Created"),
    (2, "Deadlines"),
    (3, "Links & codes"),
    (4, "Draft sent"),
    (5, "Brand review"),
    (6, "Posted"),
    (7, "Payment"),
]


def _parse_optional_date(raw: str) -> date | None:
    cleaned = raw.strip()
    if not cleaned:
        return None
    try:
        return date.fromisoformat(cleaned)
    except ValueError:
        raise ValueError(f"Invalid date format: '{cleaned}'.")


def _parse_optional_int(raw: str) -> int | None:
    cleaned = raw.strip()
    if not cleaned:
        return None
    try:
        return int(cleaned)
    except ValueError:
        raise ValueError(f"Expected a whole number, got '{cleaned}'.")


def _parse_optional_float(raw: str) -> float | None:
    cleaned = raw.strip()
    if not cleaned:
        return None
    try:
        return float(cleaned)
    except ValueError:
        raise ValueError(f"Expected a number, got '{cleaned}'.")


def _render_deal_card(
    request: Request,
    current_user: User,
    deal: dict,
    error: str | None = None,
    notice: str | None = None,
    status_code: int = status.HTTP_200_OK,
):
    is_htmx = request.headers.get("HX-Request") == "true"
    template_name = "partials/deal_card_body.html" if is_htmx else "deal_detail.html"
    return templates.TemplateResponse(
        request=request,
        name=template_name,
        context={
            "user": current_user,
            "deal": deal,
            "workflow_steps": WORKFLOW_STEPS,
            "error": error,
            "notice": notice,
        },
        status_code=status_code,
    )


def _handle_deal_action(
    request: Request,
    db: Session,
    current_user: User,
    deal_id: int,
    action,
    success_notice: str,
):
    try:
        deal = action()
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except ValueError as exc:
        try:
            deal = deal_service.get_deal(db, user_id=current_user.id, deal_id=deal_id)
        except LookupError:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Deal not found.")
        return _render_deal_card(
            request,
            current_user,
            deal,
            error=str(exc),
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    if request.headers.get("HX-Request") == "true":
        return _render_deal_card(request, current_user, deal, notice=success_notice)
    return RedirectResponse(url=f"/deals/{deal_id}", status_code=status.HTTP_303_SEE_OTHER)


@router.get("/")
def home(current_user: User | None = Depends(get_current_user_optional)):
    if not current_user:
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)
    return RedirectResponse(url="/deals", status_code=status.HTTP_303_SEE_OTHER)


@router.get("/login")
def login_page(request: Request, current_user: User | None = Depends(get_current_user_optional)):
    if current_user:
        return RedirectResponse(url="/deals", status_code=status.HTTP_303_SEE_OTHER)
    return templates.TemplateResponse(
        request=request,
        name="login.html",
        context={"error": None, "email": ""},
    )


@router.post("/login")
def login_submit(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    db: Session = Depends(get_db),
):
    user = authenticate_user(db, email=email, password=password)
    if not user:
        return templates.TemplateResponse(
            request=request,
            name="login.html",
            context={"error": "Invalid email or password.", "email": email},
            status_code=status.HTTP_401_UNAUTHORIZED,
        )
    request.session["user_id"] = user.id
    return RedirectResponse(url="/deals", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/logout")
def logout_submit(request: Request):
    request.session.clear()
    return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)


@router.get("/deals")
def deals_list_page(
    request: Request,
    status_filter: str | None = Query(default=None, alias="status"),
    current_user: User = Depends(require_user_page),
    db: Session = Depends(get_db),
):
    error = None
    try:
        deals = deal_service.list_deals(db, user_id=current_user.id, status_filter=status_filter)
    except ValueError as exc:
        deals = []
        error = str(exc)

    context = {
        "user": current_user,
        "deals": deals,
        "active_status": status_filter or "",
        "status_options": STATUS_OPTIONS,
        "status_counts": deal_service.get_deal_status_counts(db, user_id=current_user.id),
        "error": error,
    }
    if request.headers.get("HX-Request") == "true":
        return templates.TemplateResponse(
            request=request,
            name="partials/deals_table.html",
            context=context,
        )
    return templates.TemplateResponse(
        request=request,
        name="deals_list.html",
        context=context,
    )


@router.get("/deals/new")
def deal_new_page(request: Request, current_user: User = Depends(require_user_page)):
    return templates.TemplateResponse(
        request=request,
        name="deal_new.html",
        context={
            "user": current_user,
            "platform_options": PLATFORM_OPTIONS,
            "error": None,
            "form_data": {
                "brand_name": "",
                "platforms": [],
                "amount": "",
                "currency": DEFAULT_CURRENCY,
                "notes": "",
            },
        },
    )


@router.post("/deals")
def deal_create_submit(
    request: Request,
    brand_name: str = Form(""),
    platforms: list[str] = Form(default=[]),
    amount: str = Form(""),
    currency: str = Form(DEFAULT_CURRENCY),
    notes: str = Form(""),
    current_user: User = Depends(require_user_page),
    db: Session = Depends(get_db),
):
    try:
        deal = deal_service.create_deal(
            db,
            user_id=current_user.id,
            brand_name=brand_name,
            platforms=platforms,
            amount=amount,
            currency=currency,
            notes=notes,
        )
    except ValueError as exc:
        return templates.TemplateResponse(
            request=request,
            name="deal_new.html",
            context={
                "user": current_user,
                "platform_options": PLATFORM_OPTIONS,
                "error": str(exc),
                "form_data": {
                    "brand_name": brand_name,
                    "platforms": platforms,
                    "amount": amount,
                    "currency": currency,
                    "notes": notes,
                },
            },
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    return RedirectResponse(url=f"/deals/{deal['id']}", status_code=status.HTTP_303_SEE_OTHER)


@router.get("/deals/{deal_id}")
def deal_detail_page(
    request: Request,
    deal_id: int,
    current_user: User = Depends(require_user_page),
    db: Session = Depends(get_db),
):
    try:
        deal = deal_service.get_deal(db, user_id=current_user.id, deal_id=deal_id)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))

    return _render_deal_card(request, current_user, deal)


@router.post("/deals/{deal_id}/deadlines")
def deal_deadlines_submit(
    request: Request,
    deal_id: int,
    draft_due_date: str = Form(""),
    feedback_due_date: str = Form(""),
    posting_due_date: str = Form(""),
    current_user: User = Depends(require_user_page),
    db: Session = Depends(get_db),
):
    return _handle_deal_action(
        request,
        db,
        current_user,
        deal_id,
        lambda: deal_service.set_deal_deadlines(
            db,
            user_id=current_user.id,
            deal_id=deal_id,
            draft_due_date=_parse_optional_date(draft_due_date),
            feedback_due_date=_parse_optional_date(feedback_due_date),
            posting_due_date=_parse_optional_date(posting_due_date),
        ),
        success_notice="Deadlines saved.",
    )


@router.post("/deals/{deal_id}/platforms/{platform_id}/tracking")
def deal_platform_tracking_submit(
    request: Request,
    deal_id: int,
    platform_id: int,
    destination_url: str = Form(""),
    promo_code: str = Form(""),
    current_user: User = Depends(require_user_page),
    db: Session = Depends(get_db),
):
    return _handle_deal_action(
        request,
        db,
        current_user,
        deal_id,
        lambda: deal_service.set_platform_link_and_code(
            db,
            user_id=current_user.id,
            deal_id=deal_id,
            platform_id=platform_id,
            destination_url=destination_url,
            promo_code=promo_code,
        ),
        success_notice="Tracking link and promo code saved.",
    )


@router.post("/deals/{deal_id}/draft/link")
def deal_draft_link_submit(
    request: Request,
    deal_id: int,
    draft_link: str = Form(""),
    current_user: User = Depends(require_user_page),
    db: Session = Depends(get_db),
):
    return _handle_deal_action(
        request,
        db,
        current_user,
        deal_id,
        lambda: deal_service.attach_draft_link(
            db,
            user_id=current_user.id,
            deal_id=deal_id,
            draft_link=draft_link,
        ),
        success_notice="Draft link attached. Share the brand review link with the brand.",
    )


@router.post("/deals/{deal_id}/draft/send")
def deal_draft_send_submit(
    request: Request,
    deal_id: int,
    note: str = Form(""),
    current_user: User = Depends(require_user_page),
    db: Session = Depends(get_db),
):
    return _handle_deal_action(
        request,
        db,
        current_user,
        deal_id,
        lambda: deal_service.log_draft_sent(db, user_id=current_user.id, deal_id=deal_id, note=note),
        success_notice="Draft marked as sent to brand.",
    )


@router.post("/deals/{deal_id}/draft/decision")
def deal_draft_decision_submit(
    request: Request,
    deal_id: int,
    approved: str = Form(...),
    note: str = Form(""),
    current_user: User = Depends(require_user_page),
    db: Session = Depends(get_db),
):
    is_approved = approved.strip().lower() == "true"
    notice = "Draft approved — ready to post." if is_approved else "Revision requested — resend when updated."
    return _handle_deal_action(
        request,
        db,
        current_user,
        deal_id,
        lambda: deal_service.log_draft_decision(
            db,
            user_id=current_user.id,
            deal_id=deal_id,
            approved=is_approved,
            note=note,
        ),
        success_notice=notice,
    )


@router.post("/deals/{deal_id}/platforms/{platform_id}/post")
def deal_live_post_submit(
    request: Request,
    deal_id: int,
    platform_id: int,
    live_post_url: str = Form(""),
    current_user: User = Depends(require_user_page),
    db: Session = Depends(get_db),
):
    return _handle_deal_action(
        request,
        db,
        current_user,
        deal_id,
        lambda: deal_service.save_live_post_url(
            db,
            user_id=current_user.id,
            deal_id=deal_id,
            platform_id=platform_id,
            live_post_url=live_post_url,
        ),
        success_notice="Live post URL saved.",
    )


@router.post("/deals/{deal_id}/platforms/{platform_id}/metrics")
def deal_metrics_submit(
    request: Request,
    deal_id: int,
    platform_id: int,
    views: str = Form(""),
    retention_pct: str = Form(""),
    current_user: User = Depends(require_user_page),
    db: Session = Depends(get_db),
):
    return _handle_deal_action(
        request,
        db,
        current_user,
        deal_id,
        lambda: deal_service.update_manual_metrics(
            db,
            user_id=current_user.id,
            deal_id=deal_id,
            platform_id=platform_id,
            views=_parse_optional_int(views),
            retention_pct=_parse_optional_float(retention_pct),
        ),
        success_notice="Metrics updated.",
    )


@router.post("/deals/{deal_id}/payment")
def deal_payment_submit(
    request: Request,
    deal_id: int,
    payment_status: str = Form(...),
    current_user: User = Depends(require_user_page),
    db: Session = Depends(get_db),
):
    return _handle_deal_action(
        request,
        db,
        current_user,
        deal_id,
        lambda: deal_service.update_payment_status(
            db,
            user_id=current_user.id,
            deal_id=deal_id,
            payment_status=payment_status,
        ),
        success_notice="Payment status updated.",
    )


@router.post("/deals/{deal_id}/next")
def deal_next_step_submit(
    request: Request,
    deal_id: int,
    current_user: User = Depends(require_user_page),
    db: Session = Depends(get_db),
):
    return _handle_deal_action(
        request,
        db,
        current_user,
        deal_id,
        lambda: deal_service.move_deal_to_next_step(db, user_id=current_user.id, deal_id=deal_id),
        success_notice="Moved to the next step.",
    )


# --- Brand draft review (opens from the link generated when creator attaches a draft link) ---

def _render_brand_review(
    request: Request,
    db: Session,
    token: str,
    error: str | None = None,
    status_code: int = status.HTTP_200_OK,
):
    try:
        review = deal_service.get_brand_review(db, token=token)
    except LookupError:
        review = None
        status_code = status.HTTP_404_NOT_FOUND
    return templates.TemplateResponse(
        request=request,
        name="brand_review.html",
        context={"token": token, "review": review, "error": error},
        status_code=status_code,
    )


@router.get("/b/{token}")
def brand_review_page(request: Request, token: str, db: Session = Depends(get_db)):
    return _render_brand_review(request, db, token)


@router.post("/b/{token}/decision")
def brand_decision_submit(
    request: Request,
    token: str,
    approved: str = Form(...),
    note: str = Form(""),
    db: Session = Depends(get_db),
):
    is_approved = approved.strip().lower() == "true"
    try:
        deal_service.record_brand_decision(db, token=token, approved=is_approved, note=note)
    except LookupError:
        return _render_brand_review(request, db, token, status_code=status.HTTP_404_NOT_FOUND)
    except ValueError as exc:
        return _render_brand_review(
            request, db, token, error=str(exc), status_code=status.HTTP_400_BAD_REQUEST
        )
    return RedirectResponse(url=f"/b/{token}", status_code=status.HTTP_303_SEE_OTHER)
