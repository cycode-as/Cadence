"""Comprehensive end-to-end integration tests for unified Frontend + Backend + Database."""

from __future__ import annotations

import base64
import hashlib
import json
from datetime import date, datetime, timedelta, timezone

import pyotp
from database.base import new_uuid
from database.models import (
    AttendanceSheet,
    ExamLevel,
    ExamResource,
    LeaveRequest,
    Notice,
    NoticeReceipt,
    RankHistory,
    ScopeType,
    SheetStatus,
)

from tests.conftest import auth_headers_for


def _browser_login(client, email: str, password: str):
    """Perform realistic browser GET /login -> POST /auth/login with CSRF token."""
    login_get = client.get("/login")
    assert login_get.status_code == 200
    csrf = client.cookies.get("csrf_token")
    assert csrf
    return client.post(
        "/auth/login",
        data={"email": email, "password": password, "csrf_token": csrf},
        follow_redirects=False,
    )


def test_guest_portal_uses_real_database(client, seed_data, db_session):
    unit = seed_data["unit"]
    ano = seed_data["ano"]

    db_session.add(
        Notice(
            id=new_uuid(),
            unit_id=unit.id,
            contingent_id=seed_data["contingent"].id,
            author_id=ano.id,
            title="Public Republic Day Parade Notice",
            body="Report to the battalion parade ground by 0630 hrs.",
            target_scope_type=ScopeType.BATTALION,
            target_scope_id=unit.id,
            is_public=True,
        )
    )
    db_session.add(
        ExamResource(
            id=new_uuid(),
            unit_id=unit.id,
            contingent_id=None,
            title="NCC B Certificate Drill Manual",
            description="Official drill syllabus",
            level=ExamLevel.B,
            url="https://indiancc.nic.in/b-cert",
            created_by_id=ano.id,
        )
    )
    db_session.commit()

    home = client.get("/", headers={"Accept": "text/html"})
    assert home.status_code == 200
    assert "Public Republic Day Parade Notice" in home.text
    assert "NCC B Certificate Drill Manual" in home.text

    pub_api = client.get("/api/public/notices")
    assert pub_api.status_code == 200
    assert any(n["title"] == "Public Republic Day Parade Notice" for n in pub_api.json())

    res_page = client.get("/exam-resources", headers={"Accept": "text/html"})
    assert res_page.status_code == 200
    assert "NCC B Certificate Drill Manual" in res_page.text


def test_unauthenticated_protected_pages_redirect_to_login(client):
    for path in ["/dashboard", "/leave/apply", "/notices", "/admin/roster", "/reports"]:
        resp = client.get(path, headers={"Accept": "text/html"}, follow_redirects=False)
        assert resp.status_code == 302
        assert resp.headers["location"].startswith("/login")


def test_csrf_enforced_on_cookie_authenticated_mutations(client, seed_data):
    resp = _browser_login(client, "cadet1@cadence.ncc", "CadencePass123!")
    assert resp.status_code == 303
    assert resp.headers["location"] == "/dashboard/cadet"

    # Missing CSRF header/field must be rejected with 403
    bad = client.post(
        "/api/leave",
        json={
            "from_date": (date.today() + timedelta(days=2)).isoformat(),
            "to_date": (date.today() + timedelta(days=3)).isoformat(),
            "reason": "Missing CSRF attempt",
        },
        follow_redirects=False,
    )
    assert bad.status_code == 403


def test_browser_pbkdf2_login_and_argon2_upgrade(client, seed_data, db_session):
    cadet1 = seed_data["cadet1"]
    salt = b"0123456789abcdef"
    digest = hashlib.pbkdf2_hmac("sha256", b"SeedPassword123!", salt, 600_000)
    pbkdf2_hash = (
        "$pbkdf2-sha256$600000$"
        f"{base64.b64encode(salt).decode()}${base64.b64encode(digest).decode()}"
    )
    cadet1.password_hash = pbkdf2_hash
    db_session.add(cadet1)
    db_session.commit()

    resp = _browser_login(client, cadet1.email, "SeedPassword123!")
    assert resp.status_code == 303
    assert resp.headers["location"] == "/dashboard/cadet"

    db_session.refresh(cadet1)
    assert cadet1.password_hash.startswith("$argon2id$")

    # Logout clears cookies and revokes session
    csrf = client.cookies.get("csrf_token")
    logout_res = client.post(
        "/auth/logout",
        data={"csrf_token": csrf},
        headers={"Accept": "text/html"},
        follow_redirects=False,
    )
    assert logout_res.status_code == 303
    assert logout_res.headers["location"] == "/login"


def test_officer_mfa_setup_and_email_otp_browser_flow(client, seed_data, db_session):
    ano = seed_data["ano"]
    ano.mfa_enabled = False
    ano.totp_secret = None
    db_session.add(ano)
    db_session.commit()

    # Step 1: Login as ANO -> redirects to /mfa/setup
    login_res = _browser_login(client, ano.email, "CadencePass123!")
    assert login_res.status_code == 303
    assert login_res.headers["location"] == "/mfa/setup"

    # Step 2: Visit /mfa/setup -> generates secret & QR
    setup_page = client.get("/mfa/setup")
    assert setup_page.status_code == 200
    assert "data:image/png;base64," in setup_page.text
    db_session.refresh(ano)
    assert ano.totp_secret is not None

    # Step 3: Confirm setup with real TOTP code -> gets full cookies & redirects to /dashboard/ano
    code = pyotp.TOTP(ano.totp_secret).now()
    csrf = client.cookies.get("csrf_token")
    confirm_res = client.post(
        "/auth/mfa/setup/confirm",
        data={"code": code, "csrf_token": csrf},
        follow_redirects=False,
    )
    assert confirm_res.status_code == 303
    assert confirm_res.headers["location"] == "/dashboard/ano"

    dash = client.get("/dashboard/ano", headers={"Accept": "text/html"})
    assert dash.status_code == 200
    assert "Contingent Alpha" in dash.text


def test_role_boundaries_across_integrated_pages(client, seed_data):
    _browser_login(client, "cadet1@cadence.ncc", "CadencePass123!")
    assert client.get("/dashboard/cadet").status_code == 200
    assert client.get("/attendance/history").status_code == 200
    assert client.get("/leave/apply").status_code == 200
    assert client.get("/dashboard/co", headers={"Accept": "text/html"}).status_code == 403
    assert client.get("/admin/roster", headers={"Accept": "text/html"}).status_code == 403
    assert client.get("/admin/audit", headers={"Accept": "text/html"}).status_code == 403


def test_end_to_end_attendance_leave_notices_admin_and_analytics(client, seed_data, db_session):
    ano = seed_data["ano"]
    juo = seed_data["juo"]
    leader = seed_data["leader"]
    cadet1 = seed_data["cadet1"]
    co = seed_data["co"]

    # 1. ANO creates a Parade (via Bearer API)
    ano_headers = auth_headers_for(ano)
    parade_res = client.post(
        "/api/parades",
        json={
            "title": "Integration Morning Parade",
            "date": datetime.now(timezone.utc).isoformat(),
            "squad_id": seed_data["squad1"].id,
        },
        headers=ano_headers,
    )
    assert parade_res.status_code == 201
    parade_id = parade_res.json()["id"]
    sheet = db_session.query(AttendanceSheet).filter(AttendanceSheet.parade_id == parade_id).first()
    assert sheet is not None

    # 2. Leader logs into browser, opens marking sheet, saves & submits attendance via HTMX
    _browser_login(client, leader.email, "CadencePass123!")
    assert client.get("/dashboard/leader").status_code == 200
    sheet_page = client.get(f"/attendance/sheet/{sheet.id}")
    assert sheet_page.status_code == 200
    assert "Integration Morning Parade" in sheet_page.text

    csrf = client.cookies.get("csrf_token")
    submit_res = client.post(
        f"/api/attendance/sheets/{sheet.id}/submit",
        data={
            f"status_{cadet1.id}": "PRESENT",
            f"remark_{cadet1.id}": "Smart turnout",
        },
        headers={"X-CSRF-Token": csrf, "HX-Request": "true"},
    )
    assert submit_res.status_code == 200
    assert submit_res.headers.get("hx-redirect") == f"/attendance/sheet/{sheet.id}"
    db_session.refresh(sheet)
    assert sheet.status == SheetStatus.SUBMITTED

    # 3. JUO logs in, opens dashboard + approval view, forwards sheet
    _browser_login(client, juo.email, "CadencePass123!")
    assert client.get("/dashboard/juo").status_code == 200
    csrf = client.cookies.get("csrf_token")
    rev_res = client.post(
        f"/api/attendance/sheets/{sheet.id}/review",
        headers={"X-CSRF-Token": csrf, "HX-Request": "true"},
    )
    assert rev_res.status_code == 200
    db_session.refresh(sheet)
    assert sheet.status == SheetStatus.JUO_REVIEWED

    # 4. ANO approves & locks sheet, checks admin roster, squad move, rank update, CSV import, audit
    ano_csrf_headers = auth_headers_for(ano)
    app_res = client.post(f"/api/attendance/sheets/{sheet.id}/approve", headers=ano_csrf_headers)
    assert app_res.status_code == 200
    db_session.refresh(sheet)
    assert sheet.status == SheetStatus.LOCKED

    # Squad move via /api/cadets/{id}/move (dnd.js contract)
    move_res = client.post(
        f"/api/cadets/{seed_data['profile_cadet1'].id}/move",
        json={"to_squad_id": seed_data["squad2"].id},
        headers=ano_csrf_headers,
    )
    assert move_res.status_code == 200
    assert move_res.json()["success"] is True
    db_session.refresh(seed_data["profile_cadet1"])
    assert seed_data["profile_cadet1"].squad_id == seed_data["squad2"].id

    # Rank update -> writes RankHistory
    rank_res = client.patch(
        f"/api/cadets/{seed_data['profile_cadet1'].id}/rank",
        json={"rank": "LCPL", "reason": "Passed drill test"},
        headers=ano_csrf_headers,
    )
    assert rank_res.status_code == 200
    assert (
        db_session.query(RankHistory)
        .filter(RankHistory.cadet_id == seed_data["profile_cadet1"].id)
        .count()
        >= 1
    )

    # Publish a notice via /api/notices
    notice_res = client.post(
        "/api/notices",
        json={
            "title": "Camp Briefing",
            "content": "Attendance mandatory at 0800 hrs.",
            "is_public": False,
        },
        headers=ano_csrf_headers,
    )
    assert notice_res.status_code == 201
    notice_id = notice_res.json()["id"]

    # 5. Cadet logs into browser, reads notice, applies for leave via HTML form
    _browser_login(client, cadet1.email, "CadencePass123!")
    csrf = client.cookies.get("csrf_token")
    notices_page = client.get("/notices", headers={"Accept": "text/html"})
    assert notices_page.status_code == 200
    assert "Camp Briefing" in notices_page.text

    read_res = client.post(f"/api/notices/{notice_id}/read", headers={"X-CSRF-Token": csrf})
    assert read_res.status_code == 200
    assert (
        db_session.query(NoticeReceipt)
        .filter(NoticeReceipt.notice_id == notice_id, NoticeReceipt.user_id == cadet1.id)
        .first()
        is not None
    )

    leave_form_res = client.post(
        "/api/leave",
        data={
            "from_date": (date.today() + timedelta(days=5)).isoformat(),
            "to_date": (date.today() + timedelta(days=7)).isoformat(),
            "reason": "Inter-college sports tournament",
        },
        headers={"X-CSRF-Token": csrf, "HX-Request": "true"},
    )
    assert leave_form_res.status_code == 200
    hx_redir = leave_form_res.headers["hx-redirect"]
    assert hx_redir.startswith("/leave/")
    leave_id = hx_redir.split("/")[-1]
    assert db_session.query(LeaveRequest).filter(LeaveRequest.id == leave_id).first() is not None

    # Check Cadet HTMX fragments & attendance history
    assert client.get("/attendance/history").status_code == 200
    assert client.get(hx_redir, headers={"Accept": "text/html"}).status_code == 200
    assert client.get("/fragments/bell").status_code == 200
    assert client.get("/fragments/dashboard/cards").status_code == 200
    assert client.get("/fragments/notices/list").status_code == 200
    assert client.get("/fragments/leave/queue").status_code == 200
    assert client.get(f"/fragments/leave/{leave_id}/timeline").status_code == 200

    # 6. CO accesses battalion dashboard, reports CSV, analytics drill-down, and audit log
    co_headers = auth_headers_for(co)
    assert (
        client.get("/api/analytics/attendance?level=battalion", headers=co_headers).status_code
        == 200
    )
    assert (
        client.get("/api/analytics/drill-table?level=battalion", headers=co_headers).status_code
        == 200
    )
    csv_res = client.get("/api/reports/attendance?format=csv", headers=co_headers)
    assert csv_res.status_code == 200
    assert "Integration Morning Parade" in csv_res.text
    audit_res = client.get("/api/audit", headers=co_headers)
    assert audit_res.status_code == 200
    assert len(audit_res.json()["items"]) > 0


def test_websocket_cookie_auth_and_presence(client, seed_data, db_session):
    from database.base import new_uuid
    from database.models import AttendanceSheet, Parade, SheetStatus

    parade = Parade(
        id=new_uuid(),
        unit_id=seed_data["unit"].id,
        contingent_id=seed_data["contingent"].id,
        company_id=seed_data["company"].id,
        title="WS Presence Parade",
        parade_date=date.today(),
        created_by_id=seed_data["ano"].id,
    )
    db_session.add(parade)
    db_session.flush()
    sheet = AttendanceSheet(
        id=new_uuid(),
        unit_id=seed_data["unit"].id,
        contingent_id=seed_data["contingent"].id,
        company_id=seed_data["company"].id,
        parade_id=parade.id,
        squad_id=seed_data["squad1"].id,
        status=SheetStatus.DRAFT,
    )
    db_session.add(sheet)
    db_session.commit()

    _browser_login(client, "cadet1@cadence.ncc", "CadencePass123!")
    with client.websocket_connect("/ws") as ws:
        ws.send_text(
            json.dumps(
                {
                    "type": "presence.join",
                    "entity": "attendance_sheet",
                    "entity_id": sheet.id,
                }
            )
        )
        msg = ws.receive_json()
        assert msg["event"] == "presence.updated"
        assert msg["entity_id"] == sheet.id
        assert len(msg["viewers"]) >= 1


def test_admin_pages_csv_import_and_exam_resources(client, seed_data, db_session):
    from database.models import User

    ano = seed_data["ano"]
    co = seed_data["co"]
    ano_headers = auth_headers_for(ano)

    # 1. Admin pages via CO browser session
    _browser_login(client, co.email, "CadencePass123!")
    mfa_page = client.get("/mfa/setup")
    assert mfa_page.status_code == 200
    assert co.totp_secret
    csrf = client.cookies.get("csrf_token")
    code = pyotp.TOTP(co.totp_secret).now()
    client.post(
        "/auth/mfa/setup/confirm",
        data={"code": code, "csrf_token": csrf},
        follow_redirects=False,
    )

    for admin_path in [
        "/dashboard/co",
        "/admin/roster",
        "/admin/squads",
        "/admin/import",
        "/admin/audit",
        "/reports",
        "/notices/new",
        "/attendance/review",
    ]:
        r = client.get(admin_path, headers={"Accept": "text/html"})
        assert r.status_code == 200, f"Failed on {admin_path}"

    # 2. CSV Import & Template
    tpl_res = client.get("/api/cadets/import/template", headers=ano_headers)
    assert tpl_res.status_code == 200
    assert "cadet_no" in tpl_res.text

    csv_body = (
        b"full_name,email,phone,cadet_no,rank,division,company,squad,"
        b"enrollment_date,guardian_name,guardian_phone\n"
        b"Cadet Priya,priya@cadence.test,9988776655,NCC-2026-0777,CADET,SW,"
        b"Company Alpha,Alpha Squad,2026-08-01,Ramesh,9988776600\n"
    )
    imp_res = client.post(
        "/api/cadets/import",
        files={"file": ("roster.csv", csv_body, "text/csv")},
        headers=ano_headers,
    )
    assert imp_res.status_code == 200
    assert imp_res.json()["imported"] == 1
    assert db_session.query(User).filter(User.email == "priya@cadence.test").first() is not None

    # 3. Exam Resources CRUD
    ex_create = client.post(
        "/api/exam-resources",
        json={
            "title": "NCC C Certificate Leadership Guide",
            "description": "Leadership theory",
            "level": "C",
            "url": "https://indiancc.nic.in/c-cert",
        },
        headers=ano_headers,
    )
    assert ex_create.status_code == 201
    ex_id = ex_create.json()["id"]

    ex_patch = client.patch(
        f"/api/exam-resources/{ex_id}",
        json={"title": "NCC C Cert Updated Guide"},
        headers=ano_headers,
    )
    assert ex_patch.status_code == 200
    assert ex_patch.json()["title"] == "NCC C Cert Updated Guide"

    ex_del = client.delete(f"/api/exam-resources/{ex_id}", headers=ano_headers)
    assert ex_del.status_code == 204


def test_health_static_and_error_pages(client):
    h = client.get("/health")
    assert h.status_code == 200
    assert h.json()["status"] == "healthy"

    for asset in ["/static/css/app.css", "/static/js/ws.js", "/static/js/dnd.js"]:
        assert client.get(asset).status_code == 200

    assert client.get("/errors/403").status_code == 403
    assert client.get("/errors/404").status_code == 404
    assert client.get("/errors/500").status_code == 500
