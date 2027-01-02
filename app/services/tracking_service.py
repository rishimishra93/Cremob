import re
import secrets
import string
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy import update
from sqlalchemy.orm import Session

from app.config import BASE_URL
from app.models import Deal, DealPlatform

_SHORT_CODE_ALPHABET = string.ascii_lowercase + string.digits


MAX_URL_LENGTH = 2048


def validate_http_url(url: str) -> str:
    """Allow only http:// and https:// URLs with a valid hostname."""
    cleaned = url.strip()
    parts = urlsplit(cleaned)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError("URL must start with http:// or https:// and include a valid domain.")
    if len(cleaned) > MAX_URL_LENGTH:
        raise ValueError(f"URL must be {MAX_URL_LENGTH} characters or fewer.")
    return cleaned


def generate_short_code(db: Session, length: int = 7) -> str:
    """Generate a unique short code for /r/{short_code} tracking links."""
    for _ in range(20):
        code = "".join(secrets.choice(_SHORT_CODE_ALPHABET) for _ in range(length))
        exists = db.query(DealPlatform.id).filter(DealPlatform.short_code == code).first()
        if not exists:
            return code
    raise RuntimeError("Could not generate a unique short code. Please try again.")


def slugify_brand(brand_name: str) -> str:
    """Convert a brand name into a URL-safe campaign slug."""
    slug = re.sub(r"[^a-z0-9]+", "_", brand_name.strip().lower()).strip("_")
    return slug[:30] or "deal"


def build_tracking_url(short_code: str | None) -> str | None:
    """Return the full in-app redirect URL for a platform short code."""
    if not short_code:
        return None
    return f"{BASE_URL}/r/{short_code}"


def generate_brand_review_token() -> str:
    """Generate an unguessable token for the brand's draft review link."""
    return secrets.token_urlsafe(24)


def build_brand_review_url(token: str | None) -> str | None:
    """Return the full brand-facing review URL for a deal."""
    if not token:
        return None
    return f"{BASE_URL}/b/{token}"


def build_utm_url(destination_url: str, platform: str, brand_name: str, deal_id: int) -> str:
    """Append cremob UTM parameters to the brand URL while preserving existing query params."""
    parts = urlsplit(destination_url)
    query_items = dict(parse_qsl(parts.query, keep_blank_values=True))
    query_items["utm_source"] = platform
    query_items["utm_medium"] = "influencer"
    query_items["utm_campaign"] = f"cremob_{deal_id}_{slugify_brand(brand_name)}"
    new_query = urlencode(query_items)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, new_query, parts.fragment))


def count_link_click(db: Session, short_code: str) -> dict:
    """Increment click_count for a tracking link and return the UTM redirect target."""
    row = (
        db.query(DealPlatform, Deal)
        .join(Deal, DealPlatform.deal_id == Deal.id)
        .filter(DealPlatform.short_code == short_code)
        .first()
    )
    if not row:
        raise LookupError("Tracking link not found.")

    platform, deal = row
    if not platform.destination_url:
        raise LookupError("Tracking link has no destination URL.")

    # Atomic increment avoids lost counts if two clicks arrive at the same time.
    db.execute(
        update(DealPlatform)
        .where(DealPlatform.id == platform.id)
        .values(click_count=DealPlatform.click_count + 1)
    )
    db.commit()
    db.refresh(platform)

    redirect_url = build_utm_url(
        destination_url=platform.destination_url,
        platform=platform.platform,
        brand_name=deal.brand_name,
        deal_id=deal.id,
    )

    return {
        "short_code": platform.short_code,
        "platform": platform.platform,
        "destination_url": platform.destination_url,
        "redirect_url": redirect_url,
        "click_count": platform.click_count,
    }
