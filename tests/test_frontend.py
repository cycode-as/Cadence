"""Automated tests for CADENCE Frontend Dev Server, page rendering, roles, and components."""

from __future__ import annotations

import json
from collections.abc import Generator

import pytest
from fastapi.testclient import TestClient

from frontend.dev_server import app
from frontend.pages.common import format_ist, load_fixture

ALL_ROLES = ["CADET", "CADET_LEADER", "JUO", "ANO", "CO", "GUEST"]

PAGE_ROUTES = [
    ("/", 200),
    ("/login", 200),
    ("/mfa/setup", 200),
    ("/mfa/verify", 200),
    ("/change-password", 200),
    ("/dashboard", 302),
    ("/dashboard/cadet", 200),
    ("/dashboard/leader", 200),
    ("/dashboard/juo", 200),
    ("/dashboard/ano", 200),
    ("/dashboard/co", 200),
    ("/fragments/dashboard/cards", 200),
    ("/attendance/sheet/sheet-1", 200),
    ("/attendance/review", 200),
    ("/attendance/history", 200),
    ("/leave/apply", 200),
    ("/leave", 200),
    ("/leave/leave-1", 200),
    ("/notices", 200),
    ("/notices/new", 200),
    ("/exam-resources", 200),
    ("/guest", 200),
    ("/reports", 200),
    ("/admin/roster", 200),
    ("/admin/import", 200),
    ("/admin/squads", 200),
    ("/admin/audit", 200),
    ("/api/analytics/attendance", 200),
    ("/api/analytics/drill-table", 200),
    ("/fragments/bell", 200),
    ("/dev/live", 200),
    ("/fragments/attendance/sheet/sheet-1/timeline", 200),
    ("/fragments/leave/leave-1/timeline", 200),
    ("/fragments/presence/sheet/sheet-1", 200),
]

ERROR_ROUTES = [
    ("/errors/403", 403),
    ("/errors/404", 404),
    ("/errors/500", 500),
]


@pytest.fixture(scope="module")
def client() -> Generator[TestClient, None, None]:
    """Test client instance for dev_server."""
    with TestClient(app, raise_server_exceptions=True) as c:
        yield c


@pytest.mark.parametrize("path,expected_status", PAGE_ROUTES)
@pytest.mark.parametrize("role", ALL_ROLES)
def test_page_renders_successfully_across_roles(
    client: TestClient, path: str, expected_status: int, role: str
) -> None:
    """Ensure every page renders with the correct status code without raising 500."""
    url = f"{path}?role={role}" if "?" not in path else f"{path}&role={role}"
    resp = client.get(url, follow_redirects=False)
    assert resp.status_code == expected_status, (
        f"Route {path} failed for role {role} with status {resp.status_code}"
    )
    if expected_status == 200:
        assert len(resp.content) > 0


@pytest.mark.parametrize("path,expected_status", ERROR_ROUTES)
def test_error_pages_render_expected_status(
    client: TestClient, path: str, expected_status: int
) -> None:
    """Ensure error pages return designated HTTP error status codes and render properly."""
    resp = client.get(path, follow_redirects=False)
    assert resp.status_code == expected_status
    assert len(resp.content) > 0


def test_auth_login_success(client: TestClient) -> None:
    """POST /auth/login with valid cadet credentials redirects to dashboard."""
    resp = client.post(
        "/auth/login?role=CADET",
        data={"email": "cadet@cadence.ncc", "password": "password123"},
        follow_redirects=False,
    )
    assert resp.status_code == 303
    assert resp.headers["location"] == "/dashboard"


def test_auth_login_mfa_redirect_for_officers(client: TestClient) -> None:
    """POST /auth/login with ANO or CO role redirects to MFA verify."""
    resp = client.post(
        "/auth/login?role=ANO",
        data={"email": "ano@cadence.ncc", "password": "password123"},
        follow_redirects=False,
    )
    assert resp.status_code == 303
    assert resp.headers["location"] == "/mfa/verify"


def test_auth_login_validation_failure(client: TestClient) -> None:
    """POST /auth/login with empty credentials returns 422 with error message."""
    resp = client.post(
        "/auth/login",
        data={"email": "", "password": ""},
        follow_redirects=False,
    )
    assert resp.status_code == 422
    assert "Email and password are required" in resp.text


def test_auth_logout(client: TestClient) -> None:
    """POST /auth/logout redirects to login page."""
    resp = client.post("/auth/logout", follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/login"


def test_mfa_setup_confirm(client: TestClient) -> None:
    """POST /auth/mfa/setup/confirm validates 6-digit code."""
    valid_resp = client.post("/auth/mfa/setup/confirm", data={"code": "123456"})
    assert valid_resp.status_code == 200
    assert "MFA authenticator confirmed" in valid_resp.text

    invalid_resp = client.post("/auth/mfa/setup/confirm", data={"code": "abc"})
    assert invalid_resp.status_code == 422
    assert "Enter a valid 6-digit" in invalid_resp.text


def test_mfa_verify_flow(client: TestClient) -> None:
    """POST /auth/mfa/verify redirects on valid code and returns 422 on invalid."""
    valid_resp = client.post(
        "/auth/mfa/verify", data={"code": "123456"}, follow_redirects=False
    )
    assert valid_resp.status_code == 303
    assert valid_resp.headers["location"] == "/dashboard"

    invalid_resp = client.post(
        "/auth/mfa/verify", data={"code": "00"}, follow_redirects=False
    )
    assert invalid_resp.status_code == 422
    assert "Invalid 6-digit code" in invalid_resp.text


def test_mfa_email_otp(client: TestClient) -> None:
    """POST /auth/mfa/email-otp returns success message snippet."""
    resp = client.post("/auth/mfa/email-otp")
    assert resp.status_code == 200
    assert "One-time 6-digit code dispatched" in resp.text


def test_change_password(client: TestClient) -> None:
    """POST /auth/change-password validates length and confirmation."""
    valid_resp = client.post(
        "/auth/change-password",
        data={
            "current_password": "oldpassword123",
            "new_password": "newpassword123",
            "confirm_password": "newpassword123",
        },
    )
    assert valid_resp.status_code == 200
    assert "Password updated successfully" in valid_resp.text

    invalid_resp = client.post(
        "/auth/change-password",
        data={
            "current_password": "oldpassword123",
            "new_password": "short",
            "confirm_password": "mismatch",
        },
    )
    assert invalid_resp.status_code == 422


def test_dev_emit_broadcast(client: TestClient) -> None:
    """POST /dev/emit simulates live WebSocket event push."""
    resp = client.post(
        "/dev/emit", json={"type": "notice.created", "payload": {"id": "1"}}
    )
    assert resp.status_code == 200
    assert resp.json().get("ok") is True
    assert "emitted" in resp.json()


def test_static_assets_serving(client: TestClient) -> None:
    """Ensure static files are served with status 200."""
    static_files = [
        "/static/css/app.css",
        "/static/js/charts.js",
        "/static/js/toast.js",
        "/static/js/ws.js",
        "/static/js/dnd.js",
        "/static/js/presence.js",
        "/static/js/scroll-cache.js",
    ]
    for asset in static_files:
        resp = client.get(asset)
        assert resp.status_code == 200, f"Static asset {asset} failed"


def test_websocket_presence(client: TestClient) -> None:
    """Ensure WebSocket connection handles presence events."""
    with client.websocket_connect("/ws") as ws:
        ws.send_text(
            json.dumps(
                {"type": "presence.join", "entity": "sheet", "entity_id": "sheet-1"}
            )
        )
        msg = ws.receive_json()
        assert msg.get("event") == "presence.updated"
        ws.close()


def test_format_ist_helper() -> None:
    """Ensure format_ist formats UTC timestamps to IST with custom formats and fallbacks."""
    assert format_ist(None) == "—"
    assert format_ist("") == "—"
    assert format_ist("invalid-date") == "invalid-date"

    utc_iso = "2026-11-29T10:00:00Z"
    formatted_default = format_ist(utc_iso)
    assert "IST" in formatted_default
    assert "2026" in formatted_default

    custom_fmt = format_ist(utc_iso, "%Y-%m-%d")
    assert custom_fmt == "2026-11-29"


def test_load_fixture_no_bom_error() -> None:
    """Ensure load_fixture cleanly reads JSON fixtures without BOM issues."""
    shared = load_fixture("_shared.json")
    assert "roles" in shared
    assert "csrf_token" in shared

    # Test one of the previously BOM-affected fixtures
    roster = load_fixture("admin/roster.json")
    assert "cadets" in roster or "columns" in roster or isinstance(roster, dict)
