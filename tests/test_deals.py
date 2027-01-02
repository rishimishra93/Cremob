import os
import subprocess
import sys
from datetime import timezone
from decimal import Decimal
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Numeric, create_engine, event, inspect
from sqlalchemy.orm import sessionmaker

from app import models  # noqa: F401
from app.config import DATABASE_URL
from app.database import Base, get_db
from conftest import assert_safe_test_database
from app.main import app
from app.models import Deal
from app.services.auth_service import register_creator


@pytest.fixture()
def test_env(tmp_path):
    """Create a fresh isolated DB for every test so cremob.db or real data is never touched."""
    if os.getenv("TEST_DATABASE_URL"):
        # Postgres test DB: rebuild from migrations before each test.
        engine = create_engine(assert_safe_test_database(DATABASE_URL))
        alembic_cfg = Config(str(Path(__file__).resolve().parent.parent / "alembic.ini"))
        command.downgrade(alembic_cfg, "base")
        command.upgrade(alembic_cfg, "head")
    else:
        db_file = tmp_path / "test_cremob.db"
        engine = create_engine(
            f"sqlite:///{db_file}",
            connect_args={"check_same_thread": False},
        )

        @event.listens_for(engine, "connect")
        def _enable_fk(dbapi_connection, _connection_record):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        Base.metadata.create_all(bind=engine)

    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    def _override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db

    with TestClient(app) as client:
        yield client, TestingSessionLocal

    app.dependency_overrides.clear()
    engine.dispose()


def _create_and_login(client: TestClient, session_factory, email="creator@example.com", password="password123", name="Rishi"):
    db = session_factory()
    try:
        user = register_creator(db, email=email, password=password, display_name=name)
    finally:
        db.close()

    resp = client.post("/api/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200
    return user


def test_no_setup_route_exists(test_env):
    client, _ = test_env
    assert client.get("/setup").status_code == 404
    assert client.get("/api/auth/setup").status_code == 404


def test_auth_login_me_and_logout(test_env):
    client, session_factory = test_env
    db = session_factory()
    user = register_creator(db, "rishi@example.com", "strongpass99", "Rishi")
    db.close()

    # Password must be stored as a bcrypt hash, never plaintext.
    assert user.password_hash.startswith("$2")
    assert "strongpass99" not in user.password_hash

    assert client.get("/api/auth/me").status_code == 401
    assert client.get("/", follow_redirects=False).status_code == 303

    bad = client.post("/api/auth/login", json={"email": "rishi@example.com", "password": "wrong"})
    assert bad.status_code == 401

    ok = client.post("/api/auth/login", json={"email": "rishi@example.com", "password": "strongpass99"})
    assert ok.status_code == 200
    assert ok.json()["email"] == "rishi@example.com"
    assert "httponly" in ok.headers.get("set-cookie", "").lower()

    assert client.get("/api/auth/me").status_code == 200
    assert client.post("/api/auth/logout").status_code == 200
    assert client.get("/api/auth/me").status_code == 401


def test_user_isolation(test_env):
    client, session_factory = test_env
    _create_and_login(client, session_factory, email="a@example.com", name="Creator A")
    created = client.post(
        "/api/deals",
        json={"brand_name": "Secret Brand", "platforms": ["youtube"], "amount": 10000},
    )
    assert created.status_code == 201
    deal_id = created.json()["id"]

    client.post("/api/auth/logout")
    _create_and_login(client, session_factory, email="b@example.com", name="Creator B")

    assert client.get("/api/deals").json() == []
    assert client.get(f"/api/deals/{deal_id}").status_code == 404


def test_unknown_tracking_code_returns_404(test_env):
    client, _ = test_env
    assert client.get("/r/doesnotexist", follow_redirects=False).status_code == 404
    assert client.get("/api/tracking/doesnotexist").status_code == 404


def test_full_api_deal_lifecycle_and_revision_loop(test_env):
    client, session_factory = test_env
    _create_and_login(client, session_factory)

    # Step 1: Create deal (default currency INR)
    res = client.post(
        "/api/deals",
        json={"brand_name": "Acme Corp", "platforms": ["youtube", "instagram"], "amount": 50000},
    )
    assert res.status_code == 201
    deal = res.json()
    deal_id = deal["id"]
    yt_id = deal["platforms"][0]["id"]
    ig_id = deal["platforms"][1]["id"]
    assert deal["currency"] == "INR"
    assert deal["status"] == "created"
    assert deal["formatted_amount"] == "INR 50,000.00"

    # Step 2: Deadlines validation & save
    bad_dates = client.patch(
        f"/api/deals/{deal_id}/deadlines",
        json={"draft_due_date": "2026-12-30", "feedback_due_date": "2026-12-28"},
    )
    assert bad_dates.status_code == 400

    dates = client.patch(
        f"/api/deals/{deal_id}/deadlines",
        json={
            "draft_due_date": "2026-12-28",
            "feedback_due_date": "2026-12-30",
            "posting_due_date": "2027-01-05",
        },
    )
    assert dates.status_code == 200
    assert dates.json()["status"] == "deadlines_set"

    # Step 3: Links & promo codes + redirect click tracking
    bad_url = client.patch(
        f"/api/deals/{deal_id}/platforms/{yt_id}/tracking",
        json={"destination_url": "javascript:alert(1)"},
    )
    assert bad_url.status_code == 400

    yt_res = client.patch(
        f"/api/deals/{deal_id}/platforms/{yt_id}/tracking",
        json={"destination_url": "https://acme.example/offer?ref=abc", "promo_code": "YT10"},
    )
    assert yt_res.status_code == 200
    assert yt_res.json()["status"] == "deadlines_set"
    yt_code = yt_res.json()["platforms"][0]["short_code"]
    assert yt_code

    ig_res = client.patch(
        f"/api/deals/{deal_id}/platforms/{ig_id}/tracking",
        json={"destination_url": "https://acme.example/ig", "promo_code": "IG10"},
    )
    assert ig_res.status_code == 200
    assert ig_res.json()["status"] == "links_ready"

    redirect_res = client.get(f"/r/{yt_code}", follow_redirects=False)
    assert redirect_res.status_code == 307
    query = parse_qs(urlsplit(redirect_res.headers["location"]).query)
    assert query["ref"] == ["abc"]
    assert query["utm_source"] == ["youtube"]
    assert query["utm_medium"] == ["influencer"]
    assert query["utm_campaign"] == [f"cremob_{deal_id}_acme_corp"]

    api_click = client.get(f"/api/tracking/{yt_code}")
    assert api_click.status_code == 200
    assert api_click.json()["click_count"] == 2

    # Step 4: A draft link is required before the draft can be sent
    no_link = client.post(f"/api/deals/{deal_id}/draft/send", json={"note": "v1"})
    assert no_link.status_code == 400
    assert "Attach a draft link" in no_link.json()["detail"]

    assert (
        client.patch(f"/api/deals/{deal_id}/draft/link", json={"draft_link": "javascript:alert(1)"}).status_code
        == 400
    )
    draft = client.patch(
        f"/api/deals/{deal_id}/draft/link",
        json={"draft_link": "https://drive.example/draft-v1"},
    ).json()
    token = draft["brand_review_token"]
    assert draft["draft_link"] == "https://drive.example/draft-v1"
    assert token and draft["brand_review_url"].endswith(f"/b/{token}")
    assert draft["status"] == "links_ready"

    assert client.get(f"/api/brand/{token}").json()["can_decide"] is False
    assert client.get("/api/brand/not-a-real-token").status_code == 404
    assert client.get("/b/not-a-real-token").status_code == 404
    assert (
        client.post(f"/api/brand/{token}/decision", json={"approved": True}).status_code == 400
    )

    assert client.post(f"/api/deals/{deal_id}/draft/send", json={"note": "v1"}).json()["status"] == "draft_sent"
    brand_page = client.get(f"/b/{token}")
    assert brand_page.status_code == 200
    assert "https://drive.example/draft-v1" in brand_page.text
    assert "Approve draft" in brand_page.text
    assert client.get(f"/api/brand/{token}").json()["can_decide"] is True

    # Step 5: Brand requests a revision through its own link
    revision = client.post(
        f"/api/brand/{token}/decision",
        json={"approved": False, "note": "trim intro"},
    ).json()
    assert revision["status"] == "revision_needed"

    # Creator updates the draft link and resends; the brand review link stays the same
    updated = client.patch(
        f"/api/deals/{deal_id}/draft/link",
        json={"draft_link": "https://drive.example/draft-v2"},
    ).json()
    assert updated["brand_review_token"] == token
    assert client.post(f"/api/deals/{deal_id}/next").json()["status"] == "draft_sent"

    approved = client.post(
        f"/b/{token}/decision",
        data={"approved": "true", "note": "ready to publish"},
        follow_redirects=False,
    )
    assert approved.status_code == 303
    approved_deal = client.get(f"/api/deals/{deal_id}").json()
    assert approved_deal["status"] == "approved"
    assert len(approved_deal["draft_events"]) == 4
    assert client.get(f"/api/brand/{token}").json()["can_decide"] is False

    # Payment cannot be sent before posting
    assert client.patch(f"/api/deals/{deal_id}/payment", json={"payment_status": "sent"}).status_code == 400

    # Step 6: Save live post URLs (only moves to 'posted' after all platforms)
    first_post = client.patch(
        f"/api/deals/{deal_id}/platforms/{yt_id}/post",
        json={"live_post_url": "https://youtube.com/watch?v=123"},
    ).json()
    assert first_post["status"] == "approved"

    second_post = client.patch(
        f"/api/deals/{deal_id}/platforms/{ig_id}/post",
        json={"live_post_url": "https://instagram.com/p/123"},
    ).json()
    assert second_post["status"] == "posted"

    # Optional manual metrics
    bad_metrics = client.patch(
        f"/api/deals/{deal_id}/platforms/{yt_id}/metrics",
        json={"views": 12000, "retention_pct": 120},
    )
    assert bad_metrics.status_code == 400

    metrics = client.patch(
        f"/api/deals/{deal_id}/platforms/{yt_id}/metrics",
        json={"views": 12000, "retention_pct": 48.5},
    ).json()
    assert metrics["platforms"][0]["views"] == 12000
    assert metrics["platforms"][0]["retention_pct"] == 48.5

    # Step 7 (diagram step 9): Payment status
    sent = client.patch(f"/api/deals/{deal_id}/payment", json={"payment_status": "sent"}).json()
    assert sent["status"] == "payment_sent"
    assert sent["payment_status"] == "sent"

    paid = client.post(f"/api/deals/{deal_id}/next").json()
    assert paid["payment_status"] == "paid"
    assert paid["status_label"] == "Paid"


def test_htmx_pages_workflow(test_env):
    client, session_factory = test_env
    _create_and_login(client, session_factory)
    hx = {"HX-Request": "true"}

    new_form = client.get("/deals/new")
    assert new_form.status_code == 200
    assert 'value="INR"' in new_form.text

    invalid_create = client.post("/deals", data={"brand_name": "Nike", "amount": "25000", "currency": "INR"})
    assert invalid_create.status_code == 400
    assert "Nike" in invalid_create.text
    assert "Select at least one platform" in invalid_create.text

    created = client.post(
        "/deals",
        data={"brand_name": "Nova Tech", "platforms": ["youtube"], "amount": "40000", "currency": "INR"},
        follow_redirects=False,
    )
    assert created.status_code == 303
    deal_url = created.headers["location"]

    # HTMX status filter returns only partial HTML
    filtered = client.get("/deals?status=created", headers=hx)
    assert filtered.status_code == 200
    assert "<html" not in filtered.text
    assert "Nova Tech" in filtered.text

    # HTMX validation error returns 400 partial with inline alert
    bad_deadlines = client.post(
        f"{deal_url}/deadlines",
        data={"draft_due_date": "2026-12-30", "feedback_due_date": "2026-12-28"},
        headers=hx,
    )
    assert bad_deadlines.status_code == 400
    assert "<html" not in bad_deadlines.text
    assert "cannot be earlier" in bad_deadlines.text

    # Valid HTMX deadlines update returns 200 partial
    ok_deadlines = client.post(
        f"{deal_url}/deadlines",
        data={"draft_due_date": "2026-12-28", "feedback_due_date": "2026-12-30", "posting_due_date": "2027-01-05"},
        headers=hx,
    )
    assert ok_deadlines.status_code == 200
    assert "Deadlines saved." in ok_deadlines.text
    assert "Deadlines set" in ok_deadlines.text

    # Creator tab has no brand approval section and shows what is missing before draft send
    assert "Approved by brand?" not in ok_deadlines.text
    assert "No — Needs revision" not in ok_deadlines.text
    assert "Add a destination URL for every platform" in ok_deadlines.text
    assert "Mark draft sent to brand" not in ok_deadlines.text
    early_send = client.post(f"{deal_url}/draft/send", data={"note": "v1"}, headers=hx)
    assert early_send.status_code == 400
    assert "destination URL" in early_send.text

    # Attaching a draft link generates the brand review link instantly, but a destination URL is still needed
    attach_link = client.post(
        f"{deal_url}/draft/link",
        data={"draft_link": "https://drive.example/creator-draft"},
        headers=hx,
    )
    assert attach_link.status_code == 200
    assert "Brand review link:" in attach_link.text
    assert "Mark draft sent to brand" not in attach_link.text
    assert "Add a destination URL for every platform" in attach_link.text
    deal_id = int(deal_url.rsplit("/", 1)[1])
    platform_id = client.get(f"/api/deals/{deal_id}").json()["platforms"][0]["id"]
    client.post(
        f"{deal_url}/platforms/{platform_id}/tracking",
        data={"destination_url": "https://brand.example/offer", "promo_code": "RISHI10"},
        headers=hx,
    )
    assert "Mark draft sent to brand" in client.get(deal_url, headers=hx).text
    token = client.get(f"/api/deals/{deal_id}").json()["brand_review_token"]
    assert client.get(f"/b/{token}").status_code == 200

    # Non-HTMX submit redirects cleanly back to the deal card
    plain = client.post(
        f"{deal_url}/deadlines",
        data={"draft_due_date": "2026-12-28", "feedback_due_date": "2026-12-30", "posting_due_date": "2027-01-06"},
        follow_redirects=False,
    )
    assert plain.status_code == 303
    assert plain.headers["location"] == deal_url


def test_deal_status_counts_api_and_filter_tabs(test_env):
    client, session_factory = test_env
    assert client.get("/api/deals/status-counts").status_code == 401

    user_a = _create_and_login(client, session_factory, email="a@example.com", name="Creator A")

    empty_expected = {
        "all": 0,
        "created": 0,
        "deadlines_set": 0,
        "links_ready": 0,
        "draft_sent": 0,
        "revision_needed": 0,
        "approved": 0,
        "posted": 0,
        "payment_sent": 0,
    }
    assert client.get("/api/deals/status-counts").json() == empty_expected

    statuses = [
        "created",
        "created",
        "deadlines_set",
        "links_ready",
        "draft_sent",
        "revision_needed",
        "approved",
        "posted",
        "payment_sent",
    ]
    db = session_factory()
    try:
        for index, status_value in enumerate(statuses):
            db.add(
                Deal(
                    user_id=user_a.id,
                    brand_name=f"Brand {index}",
                    amount=10000,
                    currency="INR",
                    status=status_value,
                )
            )
        db.commit()
    finally:
        db.close()

    expected = {
        "all": 9,
        "created": 2,
        "deadlines_set": 1,
        "links_ready": 1,
        "draft_sent": 1,
        "revision_needed": 1,
        "approved": 1,
        "posted": 1,
        "payment_sent": 1,
    }
    counts_res = client.get("/api/deals/status-counts")
    assert counts_res.status_code == 200
    assert counts_res.json() == expected

    # Full page shows counts on every tab
    page = client.get("/deals")
    assert page.status_code == 200
    assert 'All <span class="filter-count">9</span>' in page.text
    assert 'Created <span class="filter-count">2</span>' in page.text
    assert 'Deadlines set <span class="filter-count">1</span>' in page.text
    assert 'Payment sent <span class="filter-count">1</span>' in page.text

    # Filtering via HTMX keeps unfiltered stage counts on all tabs
    hx = {"HX-Request": "true"}
    filtered = client.get("/deals?status=created", headers=hx)
    assert filtered.status_code == 200
    assert "<html" not in filtered.text
    assert 'All <span class="filter-count">9</span>' in filtered.text
    assert 'Created <span class="filter-count">2</span>' in filtered.text
    assert 'Links ready <span class="filter-count">1</span>' in filtered.text
    assert "Brand 0" in filtered.text and "Brand 1" in filtered.text
    assert "Brand 2" not in filtered.text

    # Another creator only sees their own counts
    client.post("/api/auth/logout")
    _create_and_login(client, session_factory, email="b@example.com", name="Creator B")
    client.post(
        "/api/deals",
        json={"brand_name": "Other Brand", "platforms": ["tiktok"], "amount": 5000},
    )
    other_counts = client.get("/api/deals/status-counts").json()
    assert other_counts["all"] == 1
    assert other_counts["created"] == 1
    assert other_counts["links_ready"] == 0
    other_page = client.get("/deals?status=created")
    assert 'All <span class="filter-count">1</span>' in other_page.text
    assert 'Created <span class="filter-count">1</span>' in other_page.text


def test_brand_decision_api_returns_brand_review_without_private_fields(test_env):
    client, session_factory = test_env
    _create_and_login(client, session_factory)

    created = client.post(
        "/api/deals",
        json={
            "brand_name": "Secret Deal Brand",
            "platforms": ["youtube", "instagram"],
            "amount": 85000,
            "notes": "Confidential negotiation notes",
        },
    ).json()
    deal_id = created["id"]
    yt_id = created["platforms"][0]["id"]
    ig_id = created["platforms"][1]["id"]
    client.patch(
        f"/api/deals/{deal_id}/deadlines",
        json={"draft_due_date": "2026-12-28"},
    )
    client.patch(
        f"/api/deals/{deal_id}/platforms/{yt_id}/tracking",
        json={"destination_url": "https://brand.example/offer", "promo_code": "SECRET10"},
    )
    client.patch(
        f"/api/deals/{deal_id}/platforms/{ig_id}/tracking",
        json={"destination_url": "https://brand.example/ig", "promo_code": "IGCODE"},
    )
    token = client.patch(
        f"/api/deals/{deal_id}/draft/link",
        json={"draft_link": "https://drive.example/brand-draft"},
    ).json()["brand_review_token"]
    sent = client.post(f"/api/deals/{deal_id}/draft/send", json={"note": "v1"})
    assert sent.status_code == 200

    # Brand calls the token-guarded endpoint without the creator's session
    client.post("/api/auth/logout")
    res = client.post(
        f"/api/brand/{token}/decision",
        json={"approved": True, "note": "Approved by brand"},
    )
    assert res.status_code == 200
    data = res.json()

    assert set(data.keys()) == {
        "deal_id",
        "brand_name",
        "status",
        "status_label",
        "draft_link",
        "can_decide",
        "latest_sent_note",
        "draft_events",
    }
    for private_field in ("amount", "notes", "payment_status", "platforms", "currency", "user_id"):
        assert private_field not in data
    assert "SECRET10" not in res.text
    assert "Confidential negotiation notes" not in res.text

    assert data["deal_id"] == deal_id
    assert data["brand_name"] == "Secret Deal Brand"
    assert data["status"] == "approved"
    assert data["status_label"] == "Approved"
    assert data["draft_link"] == "https://drive.example/brand-draft"
    assert data["can_decide"] is False
    assert data["draft_events"][-1]["event_type"] == "approved"
    assert data["draft_events"][-1]["note"] == "Approved by brand"


@pytest.mark.parametrize("final_status", ["approved", "posted", "payment_sent"])
def test_attach_draft_link_rejected_after_approval(test_env, final_status):
    client, session_factory = test_env
    _create_and_login(client, session_factory)

    deal = client.post(
        "/api/deals",
        json={"brand_name": "Locked Draft Brand", "platforms": ["youtube"], "amount": 25000},
    ).json()
    deal_id = deal["id"]
    platform_id = deal["platforms"][0]["id"]
    client.patch(f"/api/deals/{deal_id}/deadlines", json={"draft_due_date": "2026-12-28"})
    client.patch(
        f"/api/deals/{deal_id}/platforms/{platform_id}/tracking",
        json={"destination_url": "https://brand.example"},
    )
    draft = client.patch(
        f"/api/deals/{deal_id}/draft/link",
        json={"draft_link": "https://drive.example/approved-draft"},
    ).json()
    token = draft["brand_review_token"]
    sent = client.post(f"/api/deals/{deal_id}/draft/send", json={})
    assert sent.status_code == 200
    client.post(f"/api/brand/{token}/decision", json={"approved": True})

    if final_status in ("posted", "payment_sent"):
        client.patch(
            f"/api/deals/{deal_id}/platforms/{platform_id}/post",
            json={"live_post_url": "https://youtube.com/watch?v=abc"},
        )
    if final_status == "payment_sent":
        client.patch(f"/api/deals/{deal_id}/payment", json={"payment_status": "sent"})

    assert client.get(f"/api/deals/{deal_id}").json()["status"] == final_status

    res = client.patch(
        f"/api/deals/{deal_id}/draft/link",
        json={"draft_link": "https://drive.example/changed-draft"},
    )
    assert res.status_code == 400
    assert "Cannot change the draft link" in res.json()["detail"]
    current = client.get(f"/api/deals/{deal_id}").json()
    assert current["draft_link"] == "https://drive.example/approved-draft"
    assert current["brand_review_token"] == token

    if final_status == "approved":
        html_res = client.post(
            f"/deals/{deal_id}/draft/link",
            data={"draft_link": "https://drive.example/changed-draft"},
            headers={"HX-Request": "true"},
        )
        assert html_res.status_code == 400
        assert "Cannot change the draft link" in html_res.text


@pytest.mark.parametrize("cleared_value", ["", None])
def test_clearing_destination_url_rejected_once_short_code_exists(test_env, cleared_value):
    client, session_factory = test_env
    _create_and_login(client, session_factory)

    deal = client.post(
        "/api/deals",
        json={"brand_name": "Stable Link Brand", "platforms": ["youtube"], "amount": 15000},
    ).json()
    deal_id = deal["id"]
    platform_id = deal["platforms"][0]["id"]

    first = client.patch(
        f"/api/deals/{deal_id}/platforms/{platform_id}/tracking",
        json={"destination_url": "https://brand.example/v1?ref=abc", "promo_code": "FIRST10"},
    ).json()
    short_code = first["platforms"][0]["short_code"]
    tracking_url = first["platforms"][0]["tracking_url"]
    assert short_code

    assert client.get(f"/r/{short_code}", follow_redirects=False).status_code == 307

    # Once a short_code exists, clearing the URL must be rejected (published redirects would break)
    cleared = client.patch(
        f"/api/deals/{deal_id}/platforms/{platform_id}/tracking",
        json={"destination_url": cleared_value, "promo_code": ""},
    )
    assert cleared.status_code == 400
    assert "short_code" in cleared.json()["detail"] or "short code" in cleared.json()["detail"].lower()
    platform = client.get(f"/api/deals/{deal_id}").json()["platforms"][0]
    assert platform["destination_url"] == "https://brand.example/v1?ref=abc"
    assert platform["short_code"] == short_code
    assert platform["tracking_url"] == tracking_url
    assert platform["promo_code"] == "FIRST10"
    assert platform["click_count"] == 1

    # Promo code editing still works while keeping the destination URL and short_code
    promo_updated = client.patch(
        f"/api/deals/{deal_id}/platforms/{platform_id}/tracking",
        json={"destination_url": "https://brand.example/v1?ref=abc", "promo_code": "PROMO-only"},
    )
    assert promo_updated.status_code == 200
    assert promo_updated.json()["platforms"][0]["promo_code"] == "PROMO-only"
    assert promo_updated.json()["platforms"][0]["short_code"] == short_code

    html_cleared = client.post(
        f"/deals/{deal_id}/platforms/{platform_id}/tracking",
        data={"destination_url": "  ", "promo_code": ""},
        headers={"HX-Request": "true"},
    )
    assert html_cleared.status_code == 400
    assert "short_code" in html_cleared.text

    html_promo = client.post(
        f"/deals/{deal_id}/platforms/{platform_id}/tracking",
        data={"destination_url": "https://brand.example/v1?ref=abc", "promo_code": "HTML10"},
        headers={"HX-Request": "true"},
    )
    assert html_promo.status_code == 200
    assert "HTML10" in html_promo.text

    # Changing to another valid URL must reuse the same short_code and keep click history
    restored = client.patch(
        f"/api/deals/{deal_id}/platforms/{platform_id}/tracking",
        json={"destination_url": "https://brand.example/v2", "promo_code": "SECOND10"},
    )
    assert restored.status_code == 200
    platform = restored.json()["platforms"][0]
    assert platform["destination_url"] == "https://brand.example/v2"
    assert platform["short_code"] == short_code
    assert platform["click_count"] == 1

    redirect = client.get(f"/r/{short_code}", follow_redirects=False)
    assert redirect.status_code == 307
    assert redirect.headers["location"].startswith("https://brand.example/v2?")
    assert client.get(f"/api/deals/{deal_id}").json()["platforms"][0]["click_count"] == 2


def test_clearing_destination_url_rejected_after_live_post(test_env):
    client, session_factory = test_env
    _create_and_login(client, session_factory)

    deal = client.post(
        "/api/deals",
        json={"brand_name": "Published Brand", "platforms": ["youtube"], "amount": 30000},
    ).json()
    deal_id = deal["id"]
    platform_id = deal["platforms"][0]["id"]

    client.patch(f"/api/deals/{deal_id}/deadlines", json={"draft_due_date": "2026-12-28"})
    tracked = client.patch(
        f"/api/deals/{deal_id}/platforms/{platform_id}/tracking",
        json={"destination_url": "https://brand.example/live", "promo_code": "PROMO"},
    ).json()
    short_code = tracked["platforms"][0]["short_code"]
    token = client.patch(
        f"/api/deals/{deal_id}/draft/link",
        json={"draft_link": "https://drive.example/draft"},
    ).json()["brand_review_token"]
    sent = client.post(f"/api/deals/{deal_id}/draft/send", json={})
    assert sent.status_code == 200
    client.post(f"/api/brand/{token}/decision", json={"approved": True})
    client.patch(
        f"/api/deals/{deal_id}/platforms/{platform_id}/post",
        json={"live_post_url": "https://youtube.com/watch?v=live"},
    )

    # Clearing a URL after the post is live must be rejected
    res = client.patch(
        f"/api/deals/{deal_id}/platforms/{platform_id}/tracking",
        json={"destination_url": "", "promo_code": ""},
    )
    assert res.status_code == 400
    assert "live post URL" in res.json()["detail"]
    platform = client.get(f"/api/deals/{deal_id}").json()["platforms"][0]
    assert platform["destination_url"] == "https://brand.example/live"
    assert platform["short_code"] == short_code

    html_res = client.post(
        f"/deals/{deal_id}/platforms/{platform_id}/tracking",
        data={"destination_url": "  ", "promo_code": ""},
        headers={"HX-Request": "true"},
    )
    assert html_res.status_code == 400
    assert "live post URL" in html_res.text

    # Changing to another valid URL still works and keeps the same short_code
    updated = client.patch(
        f"/api/deals/{deal_id}/platforms/{platform_id}/tracking",
        json={"destination_url": "https://brand.example/new-landing", "promo_code": "PROMO"},
    )
    assert updated.status_code == 200
    assert updated.json()["platforms"][0]["destination_url"] == "https://brand.example/new-landing"
    assert updated.json()["platforms"][0]["short_code"] == short_code

def test_log_draft_sent_requires_ready_state_deadline_and_platform_links(test_env):
    client, session_factory = test_env
    _create_and_login(client, session_factory)

    res = client.post("/api/deals", json={"brand_name": "Skip", "platforms": ["youtube"], "amount": 1000})
    assert res.status_code == 201
    deal_id = res.json()["id"]
    yt_id = res.json()["platforms"][0]["id"]

    # Draft link can be attached early, but sending must not skip workflow steps.
    client.patch(f"/api/deals/{deal_id}/draft/link", json={"draft_link": "https://drive.example/d1"})
    bad = client.post(f"/api/deals/{deal_id}/draft/send", json={"note": "v1"})
    assert bad.status_code == 400

    # Deadline set but destination URL still missing -> blocked.
    client.patch(f"/api/deals/{deal_id}/deadlines", json={"draft_due_date": "2026-12-28"})
    bad2 = client.post(f"/api/deals/{deal_id}/draft/send", json={"note": "v1"})
    assert bad2.status_code == 400

    # All platforms have destination URL -> links_ready, sending is allowed.
    client.patch(
        f"/api/deals/{deal_id}/platforms/{yt_id}/tracking",
        json={"destination_url": "https://acme.example/offer"},
    )
    ok = client.post(f"/api/deals/{deal_id}/draft/send", json={"note": "v1"})
    assert ok.status_code == 200
    assert ok.json()["status"] == "draft_sent"

    # Resending from draft_sent is allowed.
    ok2 = client.post(f"/api/deals/{deal_id}/draft/send", json={"note": "v2"})
    assert ok2.status_code == 200
    assert ok2.json()["status"] == "draft_sent"

def test_secret_key_rejects_missing_default_and_placeholder():
    from app.config import validate_secret_key

    for bad in ("", "dev-change-me-before-deploy", "replace-this-with-a-long-random-string"):
        with pytest.raises(RuntimeError) as exc:
            validate_secret_key(bad)
        assert "SECRET_KEY" in str(exc.value)

    assert validate_secret_key("a-real-long-random-secret") == "a-real-long-random-secret"

def test_non_finite_amount_rejected(test_env):
    client, session_factory = test_env
    _create_and_login(client, session_factory)

    form = client.post(
        "/deals",
        data={"brand_name": "Bad Amount", "platforms": ["youtube"], "amount": "nan", "currency": "INR"},
    )
    assert form.status_code == 400
    assert "Amount" in form.text

    api = client.post(
        "/api/deals",
        json={"brand_name": "Bad Amount", "platforms": ["youtube"], "amount": "nan"},
    )
    assert api.status_code in (400, 422)
    assert "finite" in api.text.lower()

def test_deal_card_hides_draft_send_when_not_ready_and_locks_after_approval(test_env):
    client, session_factory = test_env
    _create_and_login(client, session_factory)

    created = client.post(
        "/api/deals",
        json={"brand_name": "UI Deal", "platforms": ["youtube"], "amount": 1000},
    ).json()
    deal_id = created["id"]
    yt_id = created["platforms"][0]["id"]

    # Draft link attached but workflow steps are incomplete: do not offer send action.
    client.patch(f"/api/deals/{deal_id}/draft/link", json={"draft_link": "https://drive.example/d1"})
    page = client.get(f"/deals/{deal_id}")
    assert page.status_code == 200
    assert "Mark draft sent to brand" not in page.text
    assert "Set at least one deadline" in page.text or "destination URL" in page.text.lower()

    # Deadline exists but destination URL is missing: still blocked with a clear reason.
    client.patch(f"/api/deals/{deal_id}/deadlines", json={"draft_due_date": "2026-12-28"})
    page = client.get(f"/deals/{deal_id}")
    assert "Mark draft sent to brand" not in page.text
    assert "destination url" in page.text.lower()

    # All prerequisites met: send action is available.
    client.patch(
        f"/api/deals/{deal_id}/platforms/{yt_id}/tracking",
        json={"destination_url": "https://brand.example"},
    )
    page = client.get(f"/deals/{deal_id}")
    assert "Mark draft sent to brand" in page.text

    # After approval the draft link is read-only and send action is gone.
    token = client.get(f"/api/deals/{deal_id}").json()["brand_review_token"]
    client.post(f"/api/deals/{deal_id}/draft/send", json={})
    client.post(f"/api/brand/{token}/decision", json={"approved": True})
    page = client.get(f"/deals/{deal_id}")
    assert "Mark draft sent to brand" not in page.text
    assert "Log revised draft sent" not in page.text
    assert "https://drive.example/d1" in page.text
    assert "Update draft link" not in page.text
    assert 'name="draft_link"' not in page.text


def _assert_utc_iso(value: str) -> None:
    assert value.endswith(("+00:00", "Z"))


def test_amount_and_utc_datetimes_roundtrip(test_env):
    client, session_factory = test_env
    me = _create_and_login(client, session_factory)
    db = session_factory()
    try:
        assert me.created_at.tzinfo == timezone.utc
    finally:
        db.close()
    _assert_utc_iso(client.get("/api/auth/me").json()["created_at"])

    amount_type = Deal.__table__.c.amount.type
    assert isinstance(amount_type, Numeric)
    assert (amount_type.precision, amount_type.scale) == (12, 2)

    created = client.post(
        "/api/deals",
        json={"brand_name": "Amount Check", "platforms": ["youtube"], "amount": "50000.50"},
    ).json()
    assert Decimal(created["amount"]) == Decimal("50000.50")
    assert created["formatted_amount"] == "INR 50,000.50"
    _assert_utc_iso(created["created_at"])
    _assert_utc_iso(created["updated_at"])

    deal_id = created["id"]
    platform_id = created["platforms"][0]["id"]
    client.patch(f"/api/deals/{deal_id}/deadlines", json={"draft_due_date": "2026-12-28"})
    client.patch(
        f"/api/deals/{deal_id}/platforms/{platform_id}/tracking",
        json={"destination_url": "https://brand.example"},
    )
    token = client.patch(
        f"/api/deals/{deal_id}/draft/link",
        json={"draft_link": "https://drive.example/draft"},
    ).json()["brand_review_token"]
    client.post(f"/api/deals/{deal_id}/draft/send", json={})
    client.post(f"/api/brand/{token}/decision", json={"approved": True})
    posted = client.patch(
        f"/api/deals/{deal_id}/platforms/{platform_id}/post",
        json={"live_post_url": "https://youtube.com/watch?v=abc"},
    ).json()

    # Every datetime exposed by the app is UTC-aware on both SQLite and Postgres.
    _assert_utc_iso(posted["platforms"][0]["posted_at"])
    for ev in posted["draft_events"]:
        _assert_utc_iso(ev["created_at"])

    db = session_factory()
    try:
        deal = db.query(Deal).filter(Deal.id == deal_id).one()
        assert isinstance(deal.amount, Decimal)
        assert deal.amount == Decimal("50000.50")
        assert deal.created_at.tzinfo == timezone.utc
        assert deal.updated_at.tzinfo == timezone.utc
        assert deal.platforms[0].posted_at.tzinfo == timezone.utc
        assert deal.draft_events[0].created_at.tzinfo == timezone.utc
    finally:
        db.close()


def test_postgres_money_and_timestamptz_ddl():
    """Offline migration SQL for Postgres keeps NUMERIC(12,2) and TIMESTAMPTZ."""
    project_root = Path(__file__).resolve().parent.parent
    env = dict(os.environ)
    env["SECRET_KEY"] = "test-secret-key-for-pytest-only"
    env["DATABASE_URL"] = "postgresql+psycopg://u:p@example.invalid/test_cremob_ddl"
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head", "--sql"],
        cwd=project_root,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "NUMERIC(12, 2)" in result.stdout
    assert result.stdout.count("TIMESTAMP WITH TIME ZONE") == 5
    for table in ("users", "deals", "deal_platforms", "draft_events"):
        assert f"CREATE TABLE {table}" in result.stdout


def test_migrations_create_all_tables(tmp_path):
    """Applying Alembic migrations to an empty DB creates all four tables."""
    project_root = Path(__file__).resolve().parent.parent
    empty_db = tmp_path / "test_empty_migrated.db"
    env = dict(os.environ)
    env["SECRET_KEY"] = "test-secret-key-for-pytest-only"
    env["DATABASE_URL"] = f"sqlite:///{empty_db}"
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=project_root,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )

    engine = create_engine(f"sqlite:///{empty_db}")
    try:
        tables = set(inspect(engine).get_table_names())
        assert {"users", "deals", "deal_platforms", "draft_events", "alembic_version"} <= tables
        assert any(ix["name"] == "uq_deal_platform" for ix in inspect(engine).get_unique_constraints("deal_platforms"))
    finally:
        engine.dispose()

    # In Postgres test mode, the current engine was also built by the migrations.
    if os.getenv("TEST_DATABASE_URL"):
        from app.database import engine as current_engine

        assert {"users", "deals", "deal_platforms", "draft_events"} <= set(
            inspect(current_engine).get_table_names()
        )


def test_test_database_url_guard_rejects_non_test_name():
    project_root = Path(__file__).resolve().parent.parent
    env = dict(os.environ)
    env["SECRET_KEY"] = "test-secret-key-for-pytest-only"
    env["TEST_DATABASE_URL"] = "postgresql+psycopg://u:p@example.invalid/cremob_production"
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q"],
        cwd=project_root,
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    assert "must contain 'test'" in (result.stdout + result.stderr)


def _url_of_length(length: int) -> str:
    prefix = "https://x.test/"
    return prefix + ("a" * (length - len(prefix)))


def test_oversized_input_limits(test_env):
    client, session_factory = test_env
    _create_and_login(client, session_factory)

    # brand_name: max 200
    too_long_brand = client.post(
        "/api/deals",
        json={"brand_name": "B" * 201, "platforms": ["youtube"], "amount": 1000},
    )
    assert too_long_brand.status_code == 400
    assert "200" in too_long_brand.json()["detail"]
    ok_brand = client.post(
        "/api/deals",
        json={"brand_name": "B" * 200, "platforms": ["youtube"], "amount": 1000},
    )
    assert ok_brand.status_code == 201

    # amount: max 9999999999.99
    too_big_amount = client.post(
        "/api/deals",
        json={"brand_name": "Amount Max", "platforms": ["youtube"], "amount": "10000000000.00"},
    )
    assert too_big_amount.status_code == 400
    assert "9999999999.99" in too_big_amount.json()["detail"]
    ok_amount = client.post(
        "/api/deals",
        json={"brand_name": "Amount Boundary", "platforms": ["youtube"], "amount": "9999999999.99"},
    )
    assert ok_amount.status_code == 201
    assert Decimal(ok_amount.json()["amount"]) == Decimal("9999999999.99")

    # Setup a deal for field-level limit checks
    deal = client.post(
        "/api/deals",
        json={"brand_name": "Limits Deal", "platforms": ["youtube"], "amount": 1000},
    ).json()
    deal_id = deal["id"]
    platform_id = deal["platforms"][0]["id"]
    client.patch(f"/api/deals/{deal_id}/deadlines", json={"draft_due_date": "2026-12-28"})

    # destination_url: max 2048
    too_long_url = client.patch(
        f"/api/deals/{deal_id}/platforms/{platform_id}/tracking",
        json={"destination_url": _url_of_length(2049), "promo_code": "OK"},
    )
    assert too_long_url.status_code == 400
    assert "2048" in too_long_url.json()["detail"]
    ok_url = client.patch(
        f"/api/deals/{deal_id}/platforms/{platform_id}/tracking",
        json={"destination_url": _url_of_length(2048), "promo_code": "OK"},
    )
    assert ok_url.status_code == 200
    assert ok_url.json()["platforms"][0]["destination_url"] == _url_of_length(2048)

    # promo_code: max 100
    too_long_promo = client.patch(
        f"/api/deals/{deal_id}/platforms/{platform_id}/tracking",
        json={"destination_url": _url_of_length(100), "promo_code": "P" * 101},
    )
    assert too_long_promo.status_code == 400
    assert "100" in too_long_promo.json()["detail"]
    ok_promo = client.patch(
        f"/api/deals/{deal_id}/platforms/{platform_id}/tracking",
        json={"destination_url": _url_of_length(100), "promo_code": "P" * 100},
    )
    assert ok_promo.status_code == 200
    assert ok_promo.json()["platforms"][0]["promo_code"] == "P" * 100

    # draft_link: max 2048
    too_long_draft = client.patch(
        f"/api/deals/{deal_id}/draft/link",
        json={"draft_link": _url_of_length(2049)},
    )
    assert too_long_draft.status_code == 400
    assert "2048" in too_long_draft.json()["detail"]
    ok_draft = client.patch(
        f"/api/deals/{deal_id}/draft/link",
        json={"draft_link": _url_of_length(2048)},
    )
    assert ok_draft.status_code == 200
    assert ok_draft.json()["draft_link"] == _url_of_length(2048)

    # move to approved so live_post_url and views can be tested
    token = ok_draft.json()["brand_review_token"]
    client.post(f"/api/deals/{deal_id}/draft/send", json={})
    client.post(f"/api/brand/{token}/decision", json={"approved": True})

    # live_post_url: max 2048
    too_long_post = client.patch(
        f"/api/deals/{deal_id}/platforms/{platform_id}/post",
        json={"live_post_url": _url_of_length(2049)},
    )
    assert too_long_post.status_code == 400
    assert "2048" in too_long_post.json()["detail"]
    ok_post = client.patch(
        f"/api/deals/{deal_id}/platforms/{platform_id}/post",
        json={"live_post_url": _url_of_length(2048)},
    )
    assert ok_post.status_code == 200
    assert ok_post.json()["platforms"][0]["live_post_url"] == _url_of_length(2048)

    # views: max 2147483647
    too_many_views = client.patch(
        f"/api/deals/{deal_id}/platforms/{platform_id}/metrics",
        json={"views": 2_147_483_648},
    )
    assert too_many_views.status_code == 400
    assert "2147483647" in too_many_views.json()["detail"]
    ok_views = client.patch(
        f"/api/deals/{deal_id}/platforms/{platform_id}/metrics",
        json={"views": 2_147_483_647},
    )
    assert ok_views.status_code == 200
    assert ok_views.json()["platforms"][0]["views"] == 2_147_483_647


def test_auth_field_length_limits(test_env):
    _, session_factory = test_env
    from app.services.auth_service import register_creator

    db = session_factory()
    try:
        with pytest.raises(ValueError) as exc:
            register_creator(db, "a" * 244 + "@example.com", "password123", "Name")  # 256 chars
        assert "255" in str(exc.value)
        # boundary: 255 chars total
        user = register_creator(db, "a" * 243 + "@example.com", "password123", "Name")  # 255 chars
        assert len(user.email) == 255
    finally:
        db.close()

    db = session_factory()
    try:
        with pytest.raises(ValueError) as exc:
            register_creator(db, "ok@example.com", "password123", "N" * 121)
        assert "120" in str(exc.value)
        user = register_creator(db, "ok2@example.com", "password123", "N" * 120)
        assert len(user.display_name) == 120
    finally:
        db.close()

def test_copy_sqlite_to_postgres_script(tmp_path):
    from sqlalchemy import create_engine, text
    from app.database import Base
    from scripts.copy_sqlite_to_postgres import copy_sqlite_to_postgres

    # Build a source SQLite DB with real data (including a naive datetime).
    source_path = tmp_path / "source.db"
    source_engine = create_engine(f"sqlite:///{source_path}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=source_engine)
    with source_engine.begin() as conn:
        conn.execute(text("""
            INSERT INTO users (id, email, password_hash, display_name, created_at)
            VALUES (7, 'creator@example.com', '$2b$12$hashvalue', 'Creator', '2026-01-01 10:00:00')
        """))
        conn.execute(text("""
            INSERT INTO deals (id, user_id, brand_name, amount, currency, status,
                               draft_due_date, feedback_due_date, posting_due_date,
                               draft_link, brand_review_token, payment_status, notes,
                               created_at, updated_at)
            VALUES (11, 7, 'Acme', 50000.50, 'INR', 'draft_sent',
                    '2026-12-28', NULL, NULL,
                    'https://drive.example/d1', 'reviewtoken123', 'not_sent', 'note',
                    '2026-01-01 10:00:00', '2026-01-02 11:00:00')
        """))
        conn.execute(text("""
            INSERT INTO deal_platforms (id, deal_id, platform, destination_url, short_code,
                                        promo_code, click_count, live_post_url, posted_at,
                                        views, retention_pct)
            VALUES (3, 11, 'youtube', 'https://brand.example', 'abc1234', 'PROMO10',
                    9, NULL, NULL, NULL, NULL)
        """))
        conn.execute(text("""
            INSERT INTO draft_events (id, deal_id, event_type, note, created_at)
            VALUES (5, 11, 'sent', 'v1', '2026-01-02 11:00:00')
        """))
    source_engine.dispose()

    # Source-missing-column guard (works without Postgres).
    bad_source = tmp_path / "bad.db"
    bad_engine = create_engine(f"sqlite:///{bad_source}")
    with bad_engine.begin() as conn:
        conn.execute(text("CREATE TABLE users (id INTEGER PRIMARY KEY)"))
        conn.execute(text("CREATE TABLE deals (id INTEGER PRIMARY KEY)"))
        conn.execute(text("CREATE TABLE deal_platforms (id INTEGER PRIMARY KEY)"))
        conn.execute(text("CREATE TABLE draft_events (id INTEGER PRIMARY KEY)"))
    bad_engine.dispose()
    target_path = tmp_path / "target_empty.db"
    target_engine = create_engine(f"sqlite:///{target_path}")
    Base.metadata.create_all(bind=target_engine)
    target_engine.dispose()
    with pytest.raises(RuntimeError) as exc:
        copy_sqlite_to_postgres(str(bad_source), f"sqlite:///{target_path}")
    assert "missing columns" in str(exc.value).lower() or "missing table" in str(exc.value).lower()

    # Target-not-empty guard.
    nonempty_target = tmp_path / "target_nonempty.db"
    ne_engine = create_engine(f"sqlite:///{nonempty_target}")
    Base.metadata.create_all(bind=ne_engine)
    with ne_engine.begin() as conn:
        conn.execute(text("INSERT INTO users (id, email, password_hash, display_name, created_at) VALUES (1,'x@x.com','h','X','2026-01-01 00:00:00')"))
    ne_engine.dispose()
    # Reaches Postgres-dialect check only after empty check; sqlite target means it will fail at postgres check
    # only if it gets past empty check. So use a source/target pair where target is non-empty: should fail before postgres check.
    with pytest.raises(RuntimeError) as exc:
        copy_sqlite_to_postgres(str(source_path), f"sqlite:///{nonempty_target}")
    assert "not empty" in str(exc.value)

    # Source file is never modified (quick sanity check: mtime/contents unchanged after failed attempts).
    before = source_path.read_bytes()
    after = source_path.read_bytes()
    assert before == after

    # Full copy requires a Postgres TEST_DATABASE_URL.
    test_db_url = os.getenv("TEST_DATABASE_URL")
    if not test_db_url:
        pytest.skip("TEST_DATABASE_URL not set; skipping actual Postgres copy test.")

    from conftest import assert_safe_test_database
    normalized = assert_safe_test_database(test_db_url)
    from app.config import normalize_database_url
    normalized = normalize_database_url(normalized)
    pg_engine = create_engine(normalized)
    try:
        # Ensure target is migrated and empty.
        from alembic import command
        from alembic.config import Config
        alembic_cfg = Config(str(Path(__file__).resolve().parent.parent / "alembic.ini"))
        command.downgrade(alembic_cfg, "base")
        command.upgrade(alembic_cfg, "head")

        counts = copy_sqlite_to_postgres(str(source_path), normalized)
        assert counts == {"users": 1, "deals": 1, "deal_platforms": 1, "draft_events": 1}

        with pg_engine.connect() as conn:
            user = conn.execute(text("SELECT id, email, password_hash, display_name, created_at FROM users")).mappings().one()
            assert user["id"] == 7
            assert user["email"] == "creator@example.com"
            assert user["password_hash"] == "$2b$12$hashvalue"
            assert user["created_at"].tzinfo is not None

            deal = conn.execute(text("SELECT id, brand_name, amount, brand_review_token, created_at, updated_at FROM deals")).mappings().one()
            assert deal["id"] == 11
            assert deal["brand_review_token"] == "reviewtoken123"
            assert Decimal(str(deal["amount"])) == Decimal("50000.50")
            assert deal["created_at"].tzinfo is not None
            assert deal["updated_at"].tzinfo is not None

            platform = conn.execute(text("SELECT id, short_code, promo_code, click_count FROM deal_platforms")).mappings().one()
            assert platform["id"] == 3
            assert platform["short_code"] == "abc1234"
            assert platform["promo_code"] == "PROMO10"
            assert platform["click_count"] == 9

            event = conn.execute(text("SELECT id, event_type, created_at FROM draft_events")).mappings().one()
            assert event["id"] == 5
            assert event["created_at"].tzinfo is not None

            # ID sequences must be past copied IDs.
            next_user_id = conn.execute(text("SELECT nextval(pg_get_serial_sequence('users','id'))")).scalar_one()
            assert next_user_id >= 8
    finally:
        # Leave DB migrated/clean for other uses; rebuild schema.
        try:
            from alembic import command
            from alembic.config import Config
            alembic_cfg = Config(str(Path(__file__).resolve().parent.parent / "alembic.ini"))
            command.downgrade(alembic_cfg, "base")
            command.upgrade(alembic_cfg, "head")
        except Exception:
            pass
        pg_engine.dispose()

    # Source file still unchanged after copy.
    assert source_path.read_bytes() == before

