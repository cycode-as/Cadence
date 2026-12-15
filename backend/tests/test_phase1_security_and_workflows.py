"""Phase 1 Emergency Sprint regression tests covering auth, authz, leave, and attendance."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pyotp
from database.base import new_uuid
from database.models import (
    AttendanceSheet,
    AttendanceStatus,
    AuditLog,
    CadetProfile,
    Company,
    Contingent,
    ExamLevel,
    ExamResource,
    LeaveRequest,
    LeaveStatus,
    Notice,
    Parade,
    RefreshToken,
    Role,
    RoleAssignment,
    ScopeType,
    Squad,
    Unit,
    User,
)

from core.security import create_mfa_pending_token, hash_password
from tests.conftest import auth_headers_for


def _create_second_contingent(db_session, unit_id: str):
    cont2 = Contingent(id=new_uuid(), unit_id=unit_id, name="Contingent Bravo")
    db_session.add(cont2)
    db_session.flush()
    comp2 = Company(id=new_uuid(), unit_id=unit_id, contingent_id=cont2.id, name="Company Bravo")
    db_session.add(comp2)
    db_session.flush()
    sq2 = Squad(
        id=new_uuid(),
        unit_id=unit_id,
        contingent_id=cont2.id,
        company_id=comp2.id,
        name="Charlie Squad",
    )
    db_session.add(sq2)
    db_session.flush()
    return cont2, comp2, sq2


def test_ano_password_reset_privilege_escalation_blocked_and_audited(client, seed_data, db_session):
    """ANO cannot reset CO, other ANOs, or other-contingent cadets; CO reset revokes tokens."""
    unit = seed_data["unit"]
    co = seed_data["co"]
    ano = seed_data["ano"]
    cadet1 = seed_data["cadet1"]

    cont2, comp2, sq2 = _create_second_contingent(db_session, unit.id)
    other_ano = User(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=cont2.id,
        email="ano2@cadence.ncc",
        password_hash=hash_password("TempPass123!"),
        full_name="ANO Two",
        role=Role.ANO,
        is_active=True,
    )
    other_cadet = User(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=cont2.id,
        email="other.cadet@cadence.ncc",
        password_hash=hash_password("TempPass123!"),
        full_name="Other Cadet",
        role=Role.CADET,
        is_active=True,
    )
    db_session.add_all([other_ano, other_cadet])
    db_session.flush()
    db_session.add(
        CadetProfile(
            id=new_uuid(),
            unit_id=unit.id,
            contingent_id=cont2.id,
            company_id=comp2.id,
            squad_id=sq2.id,
            user_id=other_cadet.id,
            cadet_no="NCC-2026-OTH",
        )
    )
    db_session.add(
        RefreshToken(
            id=new_uuid(),
            unit_id=unit.id,
            contingent_id=seed_data["contingent"].id,
            user_id=cadet1.id,
            token_hash="dummyhash123",
            family_id=new_uuid(),
            expires_at=datetime.now(timezone.utc) + timedelta(days=1),
            revoked_at=None,
        )
    )
    db_session.commit()

    ano_headers = auth_headers_for(ano)
    co_headers = auth_headers_for(co)

    # ANO cannot reset CO
    r_co = client.post(
        f"/auth/reset/{co.id}",
        json={"new_password": "NewStrongPassword1!"},
        headers=ano_headers,
    )
    assert r_co.status_code == 403

    # ANO cannot reset another ANO
    r_ano = client.post(
        f"/auth/reset/{other_ano.id}",
        json={"new_password": "NewStrongPassword1!"},
        headers=ano_headers,
    )
    assert r_ano.status_code == 403

    # ANO cannot reset a cadet in another contingent
    r_other = client.post(
        f"/auth/reset/{other_cadet.id}",
        json={"new_password": "NewStrongPassword1!"},
        headers=ano_headers,
    )
    assert r_other.status_code == 403

    # ANO without contingent_id fails closed
    ano.contingent_id = None
    db_session.commit()
    r_no_cont = client.post(
        f"/auth/reset/{cadet1.id}",
        json={"new_password": "NewStrongPassword1!"},
        headers=auth_headers_for(ano),
    )
    assert r_no_cont.status_code == 403

    # CO reset succeeds, revokes refresh tokens, and records AuditLog
    r_ok = client.post(
        f"/auth/reset/{cadet1.id}",
        json={"new_password": "NewStrongPassword1!"},
        headers=co_headers,
    )
    assert r_ok.status_code == 200
    db_session.refresh(cadet1)
    assert cadet1.must_change_password is True
    rt = db_session.query(RefreshToken).filter(RefreshToken.user_id == cadet1.id).first()
    assert rt.revoked_at is not None
    audit = (
        db_session.query(AuditLog)
        .filter(
            AuditLog.entity_id == cadet1.id,
            AuditLog.action == "PASSWORD_RESET_BY_ADMIN",
        )
        .first()
    )
    assert audit is not None


def test_json_mfa_enforcement_and_no_secret_overwrite(client, seed_data, db_session):
    """JSON login requires enrolled MFA + valid TOTP for officers; setup_mfa refuses overwrite."""
    co = seed_data["co"]
    # CO starts without MFA enrolled -> JSON login must fail closed with 403
    r_no_mfa = client.post(
        "/auth/login",
        json={"email": co.email, "password": "CadencePass123!"},
    )
    assert r_no_mfa.status_code == 403
    assert "MFA enrollment" in r_no_mfa.json()["detail"]

    # Initiate MFA setup via mfa_pending cookie on browser route + confirm wrong code returns QR
    pending_tok = create_mfa_pending_token(subject=str(co.id), role="CO")
    client.cookies.set("mfa_pending", pending_tok)
    setup_page = client.get("/mfa/setup")
    assert setup_page.status_code == 200
    assert "data:image/png;base64," in setup_page.text
    csrf_tok = client.cookies.get("csrf_token") or ""
    csrf_hdrs = {"X-CSRF-Token": csrf_tok}

    bad_confirm = client.post(
        "/auth/mfa/setup/confirm",
        data={"code": "000000", "csrf_token": csrf_tok},
        headers={**csrf_hdrs, "Accept": "text/html"},
    )
    assert bad_confirm.status_code == 422
    assert "data:image/png;base64," in bad_confirm.text

    # Complete setup with valid TOTP using existing secret
    db_session.refresh(co)
    secret = co.totp_secret
    valid_code = pyotp.TOTP(secret).now()
    good_confirm = client.post(
        "/auth/mfa/setup/confirm",
        data={"code": valid_code, "csrf_token": csrf_tok},
        headers=csrf_hdrs,
        follow_redirects=False,
    )
    assert good_confirm.status_code in (200, 303)
    db_session.refresh(co)
    assert co.mfa_enabled is True

    # Setup endpoint refuses overwriting an active MFA secret (409)
    co_headers = auth_headers_for(co)
    r_overwrite = client.post("/auth/mfa/setup", headers=co_headers)
    assert r_overwrite.status_code == 409
    db_session.refresh(co)
    assert co.totp_secret == secret

    # JSON login rejects missing/wrong TOTP and succeeds with valid TOTP
    r_missing_otp = client.post(
        "/auth/login",
        json={"email": co.email, "password": "CadencePass123!"},
    )
    assert r_missing_otp.status_code == 403

    r_ok_otp = client.post(
        "/auth/login",
        json={
            "email": co.email,
            "password": "CadencePass123!",
            "mfa_code": pyotp.TOTP(secret).now(),
        },
    )
    assert r_ok_otp.status_code == 200
    assert r_ok_otp.json()["access_token"]

    audit = (
        db_session.query(AuditLog)
        .filter(AuditLog.entity_id == co.id, AuditLog.action == "MFA_ENABLED")
        .first()
    )
    assert audit is not None


def test_must_change_password_blocks_protected_routes_until_changed(client, seed_data, db_session):
    """Accounts with must_change_password=True are blocked on API/pages until password change."""
    cadet1 = seed_data["cadet1"]
    cadet1.must_change_password = True
    db_session.add(
        RefreshToken(
            id=new_uuid(),
            unit_id=cadet1.unit_id,
            contingent_id=cadet1.contingent_id,
            user_id=cadet1.id,
            token_hash="revokeme",
            family_id=new_uuid(),
            expires_at=datetime.now(timezone.utc) + timedelta(days=1),
            revoked_at=None,
        )
    )
    db_session.commit()

    headers = auth_headers_for(cadet1)
    assert client.get("/tasks", headers=headers).status_code == 403
    assert client.get("/notices", headers=headers).status_code == 403

    tok = headers["Authorization"].split(" ", 1)[1]
    client.cookies.set("access_token", tok)
    dash = client.get("/dashboard/cadet", headers={"Accept": "text/html"}, follow_redirects=False)
    assert dash.status_code == 303
    assert dash.headers["location"] == "/change-password"

    # Change password succeeds, revokes refresh tokens, records AuditLog, and unlocks access
    ch = client.post(
        "/auth/change-password",
        json={"current_password": "CadencePass123!", "new_password": "UpdatedCadetPass99!"},
        headers=headers,
    )
    assert ch.status_code == 200
    db_session.refresh(cadet1)
    assert cadet1.must_change_password is False
    rt = db_session.query(RefreshToken).filter(RefreshToken.user_id == cadet1.id).first()
    assert rt.revoked_at is not None
    audit = (
        db_session.query(AuditLog)
        .filter(AuditLog.entity_id == cadet1.id, AuditLog.action == "PASSWORD_CHANGED")
        .first()
    )
    assert audit is not None
    assert client.get("/tasks", headers=auth_headers_for(cadet1)).status_code == 200


def test_reports_analytics_exam_resources_and_public_notices_authorization(
    client, seed_data, db_session
):
    """Cadet/Leader blocked from reports/analytics; exam-resources unit-scoped; public battalion."""
    unit = seed_data["unit"]
    co = seed_data["co"]
    juo = seed_data["juo"]
    leader = seed_data["leader"]
    cadet1 = seed_data["cadet1"]

    unit2 = Unit(id=new_uuid(), name="2 PB BN NCC", code="2PBBN")
    db_session.add(unit2)
    db_session.flush()
    cont_u2 = Contingent(id=new_uuid(), unit_id=unit2.id, name="Unit2 Cont")
    db_session.add(cont_u2)
    db_session.flush()
    db_session.add(
        ExamResource(
            id=new_uuid(),
            unit_id=unit.id,
            title="Unit1 Drill Guide",
            level=ExamLevel.A,
            url="https://example.org/u1",
            created_by_id=co.id,
        )
    )
    db_session.add(
        ExamResource(
            id=new_uuid(),
            unit_id=unit2.id,
            title="Unit2 Secret Guide",
            level=ExamLevel.B,
            url="https://example.org/u2",
            created_by_id=co.id,
        )
    )
    db_session.add(
        Notice(
            id=new_uuid(),
            unit_id=unit.id,
            contingent_id=seed_data["contingent"].id,
            author_id=co.id,
            title="Public Battalion Circular",
            body="Open bulletin",
            target_scope_type=ScopeType.BATTALION,
            target_scope_id=unit.id,
            is_public=True,
        )
    )
    db_session.add(
        Notice(
            id=new_uuid(),
            unit_id=unit.id,
            contingent_id=seed_data["contingent"].id,
            author_id=co.id,
            title="Squad Only Notice",
            body="Do not leak publicly",
            target_scope_type=ScopeType.SQUAD,
            target_scope_id=seed_data["squad1"].id,
            is_public=True,
        )
    )
    db_session.commit()

    # Reports and analytics reject CADET and CADET_LEADER with 403
    for usr in (cadet1, leader):
        hdrs = auth_headers_for(usr)
        assert client.get("/reports/attendance", headers=hdrs).status_code == 403
        assert client.get("/reports/leave", headers=hdrs).status_code == 403
        assert client.get("/reports/participation", headers=hdrs).status_code == 403
        assert client.get("/reports/attendance/export", headers=hdrs).status_code == 403
        assert client.get("/api/reports/attendance", headers=hdrs).status_code == 403
        assert client.get("/api/analytics/attendance", headers=hdrs).status_code == 403

    # JUO can query reports within company scope
    assert client.get("/reports/attendance", headers=auth_headers_for(juo)).status_code == 200
    assert (
        client.get("/api/analytics/attendance", headers=auth_headers_for(juo)).status_code
        == 200
    )

    # /api/exam-resources requires auth and only returns caller's unit_id
    assert client.get("/api/exam-resources").status_code == 401
    er_res = client.get("/api/exam-resources", headers=auth_headers_for(cadet1))
    assert er_res.status_code == 200
    er_payload = er_res.json()
    er_items = er_payload["items"] if isinstance(er_payload, dict) else er_payload
    titles = [r["title"] for r in er_items]
    assert "Unit1 Drill Guide" in titles
    assert "Unit2 Secret Guide" not in titles

    # /api/public/notices excludes non-battalion scoped notices
    pub = client.get(f"/api/public/notices?unit_id={unit.id}")
    assert pub.status_code == 200
    pub_payload = pub.json()
    pub_items = pub_payload["items"] if isinstance(pub_payload, dict) else pub_payload
    pub_titles = [n["title"] for n in pub_items]
    assert "Public Battalion Circular" in pub_titles
    assert "Squad Only Notice" not in pub_titles


def test_juo_company_wide_multi_squad_access_and_dashboard_fail_closed(
    client, seed_data, db_session
):
    """JUO accesses all squads in company; unassigned JUO/Leader dashboards fail closed."""
    unit = seed_data["unit"]
    contingent = seed_data["contingent"]
    company = seed_data["company"]
    squad2 = seed_data["squad2"]
    co = seed_data["co"]
    ano = seed_data["ano"]
    cadet2 = seed_data["cadet2"]

    # Create RoleAssignment-only JUO (no CadetProfile!) assigned to company Alpha
    juo_ra = User(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=contingent.id,
        email="juo.ra@cadence.ncc",
        password_hash=hash_password("CadencePass123!"),
        full_name="JUO RoleAssignment Only",
        role=Role.JUO,
        is_active=True,
    )
    unassigned_juo = User(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=contingent.id,
        email="juo.none@cadence.ncc",
        password_hash=hash_password("CadencePass123!"),
        full_name="JUO Unassigned",
        role=Role.JUO,
        is_active=True,
    )
    unassigned_leader = User(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=contingent.id,
        email="leader.none@cadence.ncc",
        password_hash=hash_password("CadencePass123!"),
        full_name="Leader Unassigned",
        role=Role.CADET_LEADER,
        is_active=True,
    )
    db_session.add_all([juo_ra, unassigned_juo, unassigned_leader])
    db_session.flush()
    db_session.add(
        RoleAssignment(
            id=new_uuid(),
            unit_id=unit.id,
            contingent_id=contingent.id,
            user_id=juo_ra.id,
            role=Role.JUO,
            scope_type=ScopeType.COMPANY,
            scope_id=company.id,
            is_active=True,
        )
    )
    # Create another contingent + leave to verify ano_dashboard filters out cross-contingent leaves
    cont2, comp2, sq2 = _create_second_contingent(db_session, unit.id)
    other_cdt = User(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=cont2.id,
        email="other.cdt.dash@cadence.ncc",
        password_hash=hash_password("CadencePass123!"),
        full_name="Other Cont Cadet",
        role=Role.CADET,
        is_active=True,
    )
    db_session.add(other_cdt)
    db_session.flush()
    other_cp = CadetProfile(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=cont2.id,
        company_id=comp2.id,
        squad_id=sq2.id,
        user_id=other_cdt.id,
        cadet_no="NCC-2026-C2",
    )
    db_session.add(other_cp)
    db_session.flush()
    db_session.add(
        LeaveRequest(
            id=new_uuid(),
            unit_id=unit.id,
            contingent_id=cont2.id,
            company_id=comp2.id,
            squad_id=sq2.id,
            cadet_id=other_cp.id,
            from_date=date.today() + timedelta(days=2),
            to_date=date.today() + timedelta(days=3),
            reason="Cross-contingent leave should not leak",
            status=LeaveStatus.PENDING_ANO,
        )
    )
    db_session.commit()

    # JUO without CadetProfile can review squad2 parade, view/approve squad2 tasks & notices
    co_headers = auth_headers_for(co)
    juo_headers = auth_headers_for(juo_ra)
    parade = client.post(
        "/attendance/parades",
        json={
            "title": "Squad2 Drill",
            "date": datetime.now(timezone.utc).isoformat(),
            "squad_id": squad2.id,
        },
        headers=co_headers,
    )
    assert parade.status_code == 201
    p_id = parade.json()["id"]
    sub = client.post(
        f"/attendance/{p_id}/submit",
        json={
            "squad_id": squad2.id,
            "records": [{"cadet_id": cadet2.id, "status": "PRESENT"}],
        },
        headers=co_headers,
    )
    assert sub.status_code == 200
    rev = client.post(
        f"/attendance/{p_id}/review",
        json={"notes": "JUO multi-squad review"},
        headers=juo_headers,
    )
    assert rev.status_code == 200

    # Squad2 task & notice visible to Company Alpha JUO
    t_res = client.post(
        "/tasks",
        json={"title": "Squad2 Gear Check", "squad_id": squad2.id, "priority": "HIGH"},
        headers=juo_headers,
    )
    assert t_res.status_code == 201
    juo_tasks = client.get("/tasks", headers=juo_headers).json()
    assert any(t["id"] == t_res.json()["id"] for t in juo_tasks)

    n_res = client.post(
        "/notices",
        json={"title": "Squad2 Alert", "content": "Report at 0600", "target_squad_id": squad2.id},
        headers=juo_headers,
    )
    assert n_res.status_code == 201
    juo_notices = client.get("/notices", headers=juo_headers).json()
    assert any(n["id"] == n_res.json()["id"] for n in juo_notices)

    # Squad1 and Squad2 dashboards work for assigned JUO; unassigned JUO/Leader get 403
    assert client.get(
        "/dashboard/juo", headers={**juo_headers, "Accept": "text/html"}
    ).status_code == 200
    assert (
        client.get(
            "/dashboard/juo",
            headers={**auth_headers_for(unassigned_juo), "Accept": "text/html"},
        ).status_code
        == 403
    )
    assert (
        client.get(
            "/dashboard/leader",
            headers={**auth_headers_for(unassigned_leader), "Accept": "text/html"},
        ).status_code
        == 403
    )

    # ANO dashboard must not display cross-contingent leaves
    ano_dash = client.get(
        "/dashboard/ano",
        headers={**auth_headers_for(ano), "Accept": "text/html"},
    )
    assert ano_dash.status_code == 200
    assert "Other Cont Cadet" not in ano_dash.text
    assert contingent.name in ano_dash.text
    assert company.name in ano_dash.text


def test_leave_workflow_reject_validation_escalation_and_co_guard(client, seed_data, db_session):
    """Validate leave dates/ID, /api/leave/reject schema, PENDING_CO guard, escalate, cancel."""
    cadet1 = seed_data["cadet1"]
    leader = seed_data["leader"]
    juo = seed_data["juo"]
    ano = seed_data["ano"]
    co = seed_data["co"]

    cadet_hdrs = auth_headers_for(cadet1)
    leader_hdrs = auth_headers_for(leader)
    juo_hdrs = auth_headers_for(juo)
    ano_hdrs = auth_headers_for(ano)
    co_hdrs = auth_headers_for(co)

    # Null dates rejected (422)
    r_null = client.post(
        "/leave",
        json={"reason": "Missing start and end dates check"},
        headers=cadet_hdrs,
    )
    assert r_null.status_code == 422

    # Profileless user cannot submit fake-UUID leave
    profileless = User(
        id=new_uuid(),
        unit_id=seed_data["unit"].id,
        contingent_id=seed_data["contingent"].id,
        email="noprofile@cadence.ncc",
        password_hash=hash_password("CadencePass123!"),
        full_name="No Profile",
        role=Role.CADET,
        is_active=True,
    )
    db_session.add(profileless)
    db_session.commit()
    r_no_prof = client.post(
        "/leave",
        json={
            "start_date": (date.today() + timedelta(days=5)).isoformat(),
            "end_date": (date.today() + timedelta(days=6)).isoformat(),
            "reason": "Missing cadet profile test",
        },
        headers=auth_headers_for(profileless),
    )
    assert r_no_prof.status_code == 400

    # Valid leave request -> reject via /api/leave/{id}/reject (schema fix!)
    lr1 = client.post(
        "/leave",
        json={
            "start_date": (date.today() + timedelta(days=10)).isoformat(),
            "end_date": (date.today() + timedelta(days=11)).isoformat(),
            "reason": "Family event requiring formal leave",
        },
        headers=cadet_hdrs,
    )
    assert lr1.status_code == 201
    lr1_id = lr1.json()["id"]

    short_rej = client.post(
        f"/api/leave/{lr1_id}/reject",
        json={"reason": "no"},
        headers=ano_hdrs,
    )
    assert short_rej.status_code == 422

    ok_rej = client.post(
        f"/api/leave/{lr1_id}/reject",
        json={"reason": "Insufficient justification for parade absence"},
        headers=ano_hdrs,
    )
    assert ok_rej.status_code == 200
    assert ok_rej.json()["status"] == "REJECTED"

    # Second request -> role transitions + PENDING_CO guard + escalation state validation
    lr2 = client.post(
        "/leave",
        json={
            "start_date": (date.today() + timedelta(days=15)).isoformat(),
            "end_date": (date.today() + timedelta(days=16)).isoformat(),
            "reason": "Medical examination scheduled outstation",
        },
        headers=cadet_hdrs,
    ).json()
    lr2_id = lr2["id"]

    # Leader reviews PENDING_LEADER -> PENDING_JUO; JUO cannot review already-escalated twice
    rev1 = client.post(
        f"/leave/{lr2_id}/review",
        json={"notes": "Leader verified squad roster"},
        headers=leader_hdrs,
    )
    assert rev1.status_code == 200
    assert rev1.json()["status"] == "PENDING_JUO"
    assert client.post(
        f"/leave/{lr2_id}/review",
        json={"notes": "Duplicate leader review"},
        headers=leader_hdrs,
    ).status_code == 400

    # JUO reviews -> PENDING_ANO
    rev2 = client.post(
        f"/leave/{lr2_id}/review",
        json={"notes": "JUO forwarded to ANO"},
        headers=juo_hdrs,
    )
    assert rev2.status_code == 200
    assert rev2.json()["status"] == "PENDING_ANO"

    # Escalate PENDING_ANO -> PENDING_CO; re-escalating PENDING_CO fails (409)
    esc = client.post(
        f"/api/leave/{lr2_id}/escalate",
        json={"reason": "Requires CO approval for camp overlap"},
        headers=ano_hdrs,
    )
    assert esc.status_code == 200
    assert esc.json()["status"] == "PENDING_CO"
    assert (
        client.post(
            f"/api/leave/{lr2_id}/escalate",
            json={"reason": "Repeat escalate"},
            headers=ano_hdrs,
        ).status_code
        == 409
    )

    # Non-CO (ANO) cannot approve or reject a PENDING_CO request (403)
    assert (
        client.post(
            f"/leave/{lr2_id}/approve",
            json={"notes": "ANO override attempt"},
            headers=ano_hdrs,
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/leave/{lr2_id}/reject",
            json={"rejection_reason": "ANO reject attempt on PENDING_CO"},
            headers=ano_hdrs,
        ).status_code
        == 403
    )
    # CO approves PENDING_CO
    co_app = client.post(
        f"/leave/{lr2_id}/approve",
        json={"notes": "Sanctioned by CO"},
        headers=co_hdrs,
    )
    assert co_app.status_code == 200
    assert co_app.json()["status"] == "APPROVED"

    # Third request -> cadet cancels via /api/leave/{id}/cancel
    lr3 = client.post(
        "/leave",
        json={
            "start_date": (date.today() + timedelta(days=20)).isoformat(),
            "end_date": (date.today() + timedelta(days=21)).isoformat(),
            "reason": "Self cancel test request",
        },
        headers=cadet_hdrs,
    ).json()
    can_res = client.post(f"/api/leave/{lr3['id']}/cancel", headers=cadet_hdrs)
    assert can_res.status_code == 200
    assert can_res.json()["status"] == "CANCELLED"


def test_attendance_squad_integrity_and_invalid_status_rejected(client, seed_data, db_session):
    """Out-of-squad cadets and invalid statuses are rejected rather than saved or marked PRESENT."""
    co = seed_data["co"]
    squad1 = seed_data["squad1"]
    cadet1 = seed_data["cadet1"]
    cadet2 = seed_data["cadet2"]  # belongs to squad2!

    co_headers = auth_headers_for(co)
    parade = client.post(
        "/attendance/parades",
        json={
            "title": "Integrity Parade",
            "date": datetime.now(timezone.utc).isoformat(),
            "squad_id": squad1.id,
        },
        headers=co_headers,
    )
    assert parade.status_code == 201
    p_id = parade.json()["id"]

    # Find the created AttendanceSheet id
    parade_obj = db_session.query(Parade).filter(Parade.id == p_id).first()
    sheet = (
        db_session.query(AttendanceSheet)
        .filter(AttendanceSheet.parade_id == parade_obj.id, AttendanceSheet.squad_id == squad1.id)
        .first()
    )
    assert sheet is not None

    # 1. Submitting squad2 cadet on squad1 sheet fails even as CO (400)
    bad_cadet = client.post(
        f"/attendance/{p_id}/submit",
        json={
            "squad_id": squad1.id,
            "records": [{"cadet_id": cadet2.id, "status": "PRESENT"}],
        },
        headers=co_headers,
    )
    assert bad_cadet.status_code == 400

    # 2. Saving out-of-squad cadet on contract API /api/attendance/sheets/{id}/records fails (400)
    bad_api_cadet = client.put(
        f"/api/attendance/sheets/{sheet.id}/records",
        json={"records": [{"cadet_id": cadet2.id, "status": "PRESENT"}]},
        headers=co_headers,
    )
    assert bad_api_cadet.status_code == 400

    # 3. Invalid attendance statuses rejected with 422 (not silently stored as PRESENT)
    bad_status_main = client.post(
        f"/attendance/{p_id}/submit",
        json={
            "squad_id": squad1.id,
            "records": [{"cadet_id": cadet1.id, "status": "INVALID_STATUS"}],
        },
        headers=co_headers,
    )
    assert bad_status_main.status_code == 422

    bad_status_contract = client.put(
        f"/api/attendance/sheets/{sheet.id}/records",
        json={"records": [{"cadet_id": cadet1.id, "status": "BOGUS_VALUE"}]},
        headers=co_headers,
    )
    assert bad_status_contract.status_code == 422

    bad_submit_contract = client.post(
        f"/api/attendance/sheets/{sheet.id}/submit",
        json={"records": [{"cadet_id": cadet1.id, "status": "UNKNOWN_STATE"}]},
        headers=co_headers,
    )
    assert bad_submit_contract.status_code == 422

    # 4. Valid submission + correction rejects invalid status too
    ok_sub = client.post(
        f"/attendance/{p_id}/submit",
        json={
            "squad_id": squad1.id,
            "records": [{"cadet_id": cadet1.id, "status": AttendanceStatus.PRESENT.value}],
        },
        headers=co_headers,
    )
    assert ok_sub.status_code == 200
    rec_id = ok_sub.json()["records"][0]["id"]
    bad_patch = client.patch(
        f"/attendance/{p_id}/records/{rec_id}",
        json={"status": "FAKE_STATUS", "reason": "Correction test reason"},
        headers=co_headers,
    )
    assert bad_patch.status_code == 422
