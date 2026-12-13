"""Regression tests for CSRF token initialization and fresh browser sessions."""

from __future__ import annotations

import re
from datetime import date, timedelta

import pyotp


def _extract_meta_csrf(html: str) -> str:
    match = re.search(r'<meta\s+name="csrf-token"\s+content="([^"]+)"', html)
    assert match is not None, "Expected <meta name='csrf-token'> in HTML"
    return match.group(1)


def _extract_form_csrf(html: str) -> str:
    match = re.search(r'<input\s+type="hidden"\s+name="csrf_token"\s+value="([^"]+)"', html)
    assert match is not None, "Expected hidden csrf_token input in HTML form"
    return match.group(1)


def test_fresh_visitor_public_pages_sync_csrf_cookie_and_html(client, seed_data):
    """First-time visitor on /, /exam-resources, and /login gets synced cookie and HTML tokens."""
    assert client.cookies.get("csrf_token") is None

    home = client.get("/", headers={"Accept": "text/html"})
    assert home.status_code == 200
    cookie_token = client.cookies.get("csrf_token")
    assert cookie_token and len(cookie_token) >= 16
    assert _extract_meta_csrf(home.text) == cookie_token

    # Navigating between public pages preserves the same CSRF token
    exam_page = client.get("/exam-resources", headers={"Accept": "text/html"})
    assert exam_page.status_code == 200
    assert client.cookies.get("csrf_token") == cookie_token
    assert _extract_meta_csrf(exam_page.text) == cookie_token

    login_page = client.get("/login", headers={"Accept": "text/html"})
    assert login_page.status_code == 200
    assert client.cookies.get("csrf_token") == cookie_token
    assert _extract_meta_csrf(login_page.text) == cookie_token
    assert _extract_form_csrf(login_page.text) == cookie_token


def test_fresh_browser_login_using_html_form_token_succeeds(client, seed_data):
    """Opening /login with zero cookies and submitting the HTML form's csrf_token must succeed."""
    assert client.cookies.get("csrf_token") is None

    login_get = client.get("/login", headers={"Accept": "text/html"})
    assert login_get.status_code == 200

    cookie_token = client.cookies.get("csrf_token")
    form_token = _extract_form_csrf(login_get.text)
    meta_token = _extract_meta_csrf(login_get.text)
    assert cookie_token == form_token == meta_token

    # Wrong password first (renders 422 via _render_auth_template) must keep CSRF tokens synced
    bad_login = client.post(
        "/auth/login",
        data={
            "email": "cadet1@cadence.ncc",
            "password": "WrongPassword!",
            "csrf_token": form_token,
        },
        headers={"Accept": "text/html"},
        follow_redirects=False,
    )
    assert bad_login.status_code == 422
    assert client.cookies.get("csrf_token") == cookie_token
    retry_form_token = _extract_form_csrf(bad_login.text)
    assert retry_form_token == cookie_token

    # Valid login with the HTML form's CSRF token succeeds and reaches dashboard
    ok_login = client.post(
        "/auth/login",
        data={
            "email": "cadet1@cadence.ncc",
            "password": "CadencePass123!",
            "csrf_token": retry_form_token,
        },
        headers={"Accept": "text/html"},
        follow_redirects=False,
    )
    assert ok_login.status_code == 303
    assert ok_login.headers["location"] == "/dashboard/cadet"

    dash = client.get("/dashboard/cadet", headers={"Accept": "text/html"})
    assert dash.status_code == 200
    dash_meta_csrf = _extract_meta_csrf(dash.text)
    assert dash_meta_csrf == client.cookies.get("csrf_token")

    # Authenticated state-changing HTMX request using <meta name="csrf-token"> succeeds
    leave_page = client.get("/leave/apply", headers={"Accept": "text/html"})
    assert leave_page.status_code == 200
    leave_meta_csrf = _extract_meta_csrf(leave_page.text)
    assert leave_meta_csrf == client.cookies.get("csrf_token")

    leave_res = client.post(
        "/api/leave",
        data={
            "from_date": (date.today() + timedelta(days=3)).isoformat(),
            "to_date": (date.today() + timedelta(days=4)).isoformat(),
            "reason": "Fresh browser session leave request",
        },
        headers={"HX-Request": "true", "X-CSRF-Token": leave_meta_csrf},
    )
    assert leave_res.status_code == 200
    assert leave_res.headers.get("hx-redirect", "").startswith("/leave/")

    # Logout using hidden csrf_token embedded in navbar form succeeds
    logout_form_csrf = _extract_form_csrf(dash.text)
    logout_res = client.post(
        "/auth/logout",
        data={"csrf_token": logout_form_csrf},
        headers={"Accept": "text/html"},
        follow_redirects=False,
    )
    assert logout_res.status_code == 303
    assert logout_res.headers["location"] == "/login"


def test_fresh_browser_officer_totp_mfa_flow_with_html_tokens(client, seed_data, db_session):
    """Fresh visitor logging in as ANO completes MFA setup, email-OTP HTMX, and TOTP verify."""
    ano = seed_data["ano"]
    secret = pyotp.random_base32()
    ano.totp_secret = secret
    ano.mfa_enabled = True
    db_session.add(ano)
    db_session.commit()

    # Fresh /login
    login_get = client.get("/login", headers={"Accept": "text/html"})
    assert login_get.status_code == 200
    form_csrf = _extract_form_csrf(login_get.text)
    assert form_csrf == client.cookies.get("csrf_token")

    # Login redirects to /mfa/verify with mfa_pending cookie
    login_post = client.post(
        "/auth/login",
        data={"email": ano.email, "password": "CadencePass123!", "csrf_token": form_csrf},
        headers={"Accept": "text/html"},
        follow_redirects=False,
    )
    assert login_post.status_code == 303
    assert login_post.headers["location"] == "/mfa/verify"

    mfa_page = client.get("/mfa/verify", headers={"Accept": "text/html"})
    assert mfa_page.status_code == 200
    mfa_meta_csrf = _extract_meta_csrf(mfa_page.text)
    mfa_form_csrf = _extract_form_csrf(mfa_page.text)
    assert mfa_meta_csrf == mfa_form_csrf == client.cookies.get("csrf_token")

    # HTMX email OTP dispatch using HTML meta CSRF token
    otp_res = client.post(
        "/auth/mfa/email-otp",
        headers={"HX-Request": "true", "X-CSRF-Token": mfa_meta_csrf},
    )
    assert otp_res.status_code == 200

    # Complete TOTP verification using form CSRF token
    code = pyotp.TOTP(secret).now()
    verify_res = client.post(
        "/auth/mfa/verify",
        data={"code": code, "method": "totp", "csrf_token": mfa_form_csrf},
        headers={"Accept": "text/html"},
        follow_redirects=False,
    )
    assert verify_res.status_code == 303
    assert verify_res.headers["location"] == "/dashboard/ano"

    dash = client.get("/dashboard/ano", headers={"Accept": "text/html"})
    assert dash.status_code == 200


def test_csrf_protection_enforced_and_https_cookie_attributes(client, db_session, seed_data):
    """Mismatched/missing CSRF tokens still return 403 FORBIDDEN; HTTPS sets Secure + Path=/."""
    from fastapi.testclient import TestClient

    from core.database import get_db
    from main import app

    # HTTP session: mismatched CSRF token is rejected with 403 FORBIDDEN
    http_login_get = client.get("/login", headers={"Accept": "text/html"})
    assert http_login_get.status_code == 200
    assert "Path=/" in http_login_get.headers.get("set-cookie", "")
    assert "SameSite=lax" in http_login_get.headers.get("set-cookie", "")

    bad_http = client.post(
        "/auth/login",
        data={
            "email": "cadet1@cadence.ncc",
            "password": "CadencePass123!",
            "csrf_token": "tampered",
        },
        follow_redirects=False,
    )
    assert bad_http.status_code == 403
    payload = bad_http.json()
    assert payload["error"]["code"] == "FORBIDDEN"
    assert payload["detail"] == "Invalid or missing CSRF token."

    # HTTPS session (as on Render production): Secure + Path=/ + SameSite=lax
    def _override_db():
        yield db_session

    app.dependency_overrides[get_db] = _override_db
    try:
        with TestClient(app, base_url="https://testserver") as https_client:
            https_get = https_client.get(
                "/login",
                headers={"Accept": "text/html", "X-Forwarded-Proto": "https"},
            )
            assert https_get.status_code == 200
            set_cookie_hdr = https_get.headers.get("set-cookie", "")
            assert "csrf_token=" in set_cookie_hdr
            assert "Path=/" in set_cookie_hdr
            assert "SameSite=lax" in set_cookie_hdr
            assert "Secure" in set_cookie_hdr

            bad_https = https_client.post(
                "/auth/login",
                data={
                    "email": "cadet1@cadence.ncc",
                    "password": "CadencePass123!",
                    "csrf_token": "tampered",
                },
                follow_redirects=False,
            )
            assert bad_https.status_code == 403
            assert bad_https.json()["detail"] == "Invalid or missing CSRF token."
    finally:
        app.dependency_overrides.clear()
