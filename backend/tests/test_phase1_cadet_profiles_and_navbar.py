"""Regression tests for Phase 1: guest navbar, cadet roster, unified twin, and rank management."""

from __future__ import annotations

from datetime import date, timedelta

import pyotp
from database.base import new_uuid
from database.models import (
    AttendanceRecord,
    AttendanceSheet,
    AttendanceStatus,
    AuditLog,
    CadetProfile,
    Company,
    Contingent,
    LeaveRequest,
    LeaveStatus,
    Parade,
    Rank,
    RankHistory,
    Role,
    SheetStatus,
    Squad,
    Task,
    Unit,
    User,
)

from core.security import hash_password
from tests.conftest import auth_headers_for


def _create_second_contingent_with_cadet(db_session, unit):
    cont2 = Contingent(id=new_uuid(), unit_id=unit.id, name="Contingent Beta")
    db_session.add(cont2)
    db_session.flush()
    comp2 = Company(
        id=new_uuid(), unit_id=unit.id, contingent_id=cont2.id, name="Company Beta"
    )
    db_session.add(comp2)
    db_session.flush()
    sq_beta = Squad(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=cont2.id,
        company_id=comp2.id,
        name="Charlie Squad",
    )
    db_session.add(sq_beta)
    db_session.flush()
    cadet_b = User(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=cont2.id,
        email="cadet.beta@cadence.ncc",
        password_hash=hash_password("CadencePass123!"),
        full_name="Cdt. Beta Contingent",
        role=Role.CADET,
        is_active=True,
    )
    db_session.add(cadet_b)
    db_session.flush()
    cp_b = CadetProfile(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=cont2.id,
        company_id=comp2.id,
        squad_id=sq_beta.id,
        user_id=cadet_b.id,
        cadet_no="CADET-BETA-01",
        rank=Rank.CADET,
    )
    db_session.add(cp_b)
    db_session.commit()
    return cont2, comp2, sq_beta, cadet_b, cp_b


def _browser_login_headers(client, user: User) -> dict[str, str]:
    client.get("/login", headers={"Accept": "text/html"})
    csrf = client.cookies.get("csrf_token")
    res = client.post(
        "/auth/login",
        data={
            "email": user.email,
            "password": "CadencePass123!",
            "csrf_token": csrf,
        },
        headers={"Accept": "text/html"},
        follow_redirects=False,
    )
    assert res.status_code == 303
    if res.headers["location"] in ("/mfa/setup", "/mfa/verify"):
        if not user.totp_secret:
            user.totp_secret = pyotp.random_base32()
        code = pyotp.TOTP(user.totp_secret).now()
        confirm = client.post(
            "/auth/mfa/setup/confirm",
            data={"code": code, "csrf_token": client.cookies.get("csrf_token")},
            headers={"Accept": "text/html"},
            follow_redirects=False,
        )
        assert confirm.status_code == 303
    return {"X-CSRF-Token": client.cookies.get("csrf_token") or ""}


def test_guest_navbar_and_authenticated_navbar_distinction(client, seed_data):
    home = client.get("/", headers={"Accept": "text/html"})
    assert home.status_code == 200
    assert "NCC Unit Portal" in home.text
    assert 'aria-label="Guest navigation"' in home.text
    assert 'href="/exam-resources"' in home.text
    assert 'href="/login"' in home.text
    assert 'aria-label="Open navigation menu"' not in home.text
    assert 'aria-label="Account menu"' not in home.text

    cadet1 = seed_data["cadet1"]
    _browser_login_headers(client, cadet1)
    dash = client.get("/dashboard/cadet", headers={"Accept": "text/html"})
    assert dash.status_code == 200
    assert 'aria-label="Guest navigation"' not in dash.text
    assert 'aria-label="Open navigation menu"' in dash.text
    assert 'aria-label="Account menu"' in dash.text
    assert "/auth/logout" in dash.text
    assert 'href="/me"' in dash.text


def test_cadet_roster_enforces_scope_filters_and_active_only(client, db_session, seed_data):
    unit = seed_data["unit"]
    co = seed_data["co"]
    ano = seed_data["ano"]
    juo = seed_data["juo"]
    leader = seed_data["leader"]
    cadet1 = seed_data["cadet1"]
    cadet2 = seed_data["cadet2"]

    _, comp2, _, cadet_b, _ = _create_second_contingent_with_cadet(db_session, unit)

    # Inactive cadet must be excluded from /cadets
    inactive_u = User(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=seed_data["contingent"].id,
        email="inactive.roster@cadence.ncc",
        password_hash=hash_password("CadencePass123!"),
        full_name="Cdt. Inactive Hidden",
        role=Role.CADET,
        is_active=False,
    )
    db_session.add(inactive_u)
    db_session.flush()
    db_session.add(
        CadetProfile(
            id=new_uuid(),
            unit_id=unit.id,
            contingent_id=seed_data["contingent"].id,
            company_id=seed_data["company"].id,
            squad_id=seed_data["squad1"].id,
            user_id=inactive_u.id,
            cadet_no="CADET-INACT-99",
            rank=Rank.CADET,
        )
    )
    unassigned_ano = User(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=None,
        email="unassigned.ano.roster@cadence.ncc",
        password_hash=hash_password("CadencePass123!"),
        full_name="Lt. Unassigned ANO",
        role=Role.ANO,
        is_active=True,
    )
    db_session.add(unassigned_ano)
    db_session.commit()

    # Unauthenticated redirect
    unauth = client.get("/cadets", headers={"Accept": "text/html"}, follow_redirects=False)
    assert unauth.status_code == 302
    assert "/login" in unauth.headers["location"]

    # CADET sees only self + cannot filter out-of-scope company
    cdt_page = client.get("/cadets", headers={**auth_headers_for(cadet1), "Accept": "text/html"})
    assert cdt_page.status_code == 200
    assert cadet1.full_name in cdt_page.text
    assert cadet2.full_name not in cdt_page.text
    assert cadet_b.full_name not in cdt_page.text
    assert (
        client.get(
            f"/cadets?company_id={comp2.id}",
            headers={**auth_headers_for(cadet1), "Accept": "text/html"},
        ).status_code
        == 403
    )

    # CADET_LEADER sees only Squad 1
    ldr_page = client.get("/cadets", headers={**auth_headers_for(leader), "Accept": "text/html"})
    assert ldr_page.status_code == 200
    assert cadet1.full_name in ldr_page.text
    assert cadet2.full_name not in ldr_page.text

    # JUO sees Squad 1 and Squad 2 (same company), never Contingent Beta
    juo_page = client.get("/cadets", headers={**auth_headers_for(juo), "Accept": "text/html"})
    assert juo_page.status_code == 200
    assert cadet1.full_name in juo_page.text
    assert cadet2.full_name in juo_page.text
    assert cadet_b.full_name not in juo_page.text

    # ANO sees Contingent Alpha only; unassigned ANO -> 403
    ano_page = client.get("/cadets", headers={**auth_headers_for(ano), "Accept": "text/html"})
    assert ano_page.status_code == 200
    assert cadet1.full_name in ano_page.text
    assert cadet_b.full_name not in ano_page.text
    assert (
        client.get(
            f"/cadets?company_id={comp2.id}",
            headers={**auth_headers_for(ano), "Accept": "text/html"},
        ).status_code
        == 403
    )
    assert (
        client.get(
            "/cadets",
            headers={**auth_headers_for(unassigned_ano), "Accept": "text/html"},
        ).status_code
        == 403
    )

    # CO sees across contingents, but never inactive cadet
    co_page = client.get("/cadets", headers={**auth_headers_for(co), "Accept": "text/html"})
    assert co_page.status_code == 200
    assert cadet1.full_name in co_page.text
    assert cadet_b.full_name in co_page.text
    assert inactive_u.full_name not in co_page.text


def test_unified_cadet_twin_me_and_db_backed_metrics(client, db_session, seed_data):
    unit = seed_data["unit"]
    co = seed_data["co"]
    ano = seed_data["ano"]
    juo = seed_data["juo"]
    leader = seed_data["leader"]
    cadet1 = seed_data["cadet1"]
    cp1 = seed_data["profile_cadet1"]
    cp2 = seed_data["profile_cadet2"]
    _, _, _, _, cp_beta = _create_second_contingent_with_cadet(db_session, unit)

    # Real DB attendance, task, leave, and rank history for cadet1
    parade = Parade(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=seed_data["contingent"].id,
        company_id=seed_data["company"].id,
        title="Republic Day Drill Rehearsal",
        parade_date=date.today(),
        created_by_id=ano.id,
    )
    db_session.add(parade)
    db_session.flush()
    sheet = AttendanceSheet(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=seed_data["contingent"].id,
        company_id=seed_data["company"].id,
        parade_id=parade.id,
        squad_id=seed_data["squad1"].id,
        status=SheetStatus.ANO_APPROVED,
    )
    db_session.add(sheet)
    db_session.flush()
    db_session.add(
        AttendanceRecord(
            id=new_uuid(),
            unit_id=unit.id,
            contingent_id=seed_data["contingent"].id,
            sheet_id=sheet.id,
            cadet_id=cp1.id,
            status=AttendanceStatus.PRESENT,
            marked_by_id=leader.id,
        )
    )
    db_session.add(
        Task(
            id=new_uuid(),
            unit_id=unit.id,
            contingent_id=seed_data["contingent"].id,
            squad_id=seed_data["squad1"].id,
            created_by_id=leader.id,
            assignee_id=cadet1.id,
            title="Polish Parade Boots",
            description="Prepare ceremonial kit.",
            status="DONE",
            priority="MEDIUM",
        )
    )
    db_session.add(
        LeaveRequest(
            id=new_uuid(),
            unit_id=unit.id,
            contingent_id=seed_data["contingent"].id,
            company_id=seed_data["company"].id,
            squad_id=seed_data["squad1"].id,
            cadet_id=cp1.id,
            from_date=date.today() + timedelta(days=3),
            to_date=date.today() + timedelta(days=4),
            reason="Academic seminar attendance",
            status=LeaveStatus.APPROVED,
        )
    )
    db_session.commit()

    # CADET views /me and own /cadets/{id} with real DB records
    me_res = client.get("/me", headers={**auth_headers_for(cadet1), "Accept": "text/html"})
    assert me_res.status_code == 200
    assert cadet1.full_name in me_res.text
    assert "Republic Day Drill Rehearsal" in me_res.text
    assert "Polish Parade Boots" in me_res.text
    assert "Academic seminar attendance" in me_res.text
    assert "100.0%" in me_res.text

    # CO without CadetProfile sees clean 404 on /me
    co_me = client.get("/me", headers={**auth_headers_for(co), "Accept": "text/html"})
    assert co_me.status_code == 404

    # Cross-cadet / cross-squad / cross-contingent / cross-unit access checks
    assert (
        client.get(
            f"/cadets/{cp2.id}", headers={**auth_headers_for(cadet1), "Accept": "text/html"}
        ).status_code
        == 403
    )
    assert (
        client.get(
            f"/cadets/{cp1.id}", headers={**auth_headers_for(leader), "Accept": "text/html"}
        ).status_code
        == 200
    )
    assert (
        client.get(
            f"/cadets/{cp2.id}", headers={**auth_headers_for(leader), "Accept": "text/html"}
        ).status_code
        == 403
    )
    assert (
        client.get(
            f"/cadets/{cp2.id}", headers={**auth_headers_for(juo), "Accept": "text/html"}
        ).status_code
        == 200
    )
    assert (
        client.get(
            f"/cadets/{cp_beta.id}", headers={**auth_headers_for(juo), "Accept": "text/html"}
        ).status_code
        == 403
    )
    assert (
        client.get(
            f"/cadets/{cp_beta.id}", headers={**auth_headers_for(ano), "Accept": "text/html"}
        ).status_code
        == 403
    )
    assert (
        client.get(
            f"/cadets/{cp_beta.id}", headers={**auth_headers_for(co), "Accept": "text/html"}
        ).status_code
        == 200
    )

    # Other unit CO gets 403
    other_unit = Unit(id=new_uuid(), name="2 PB BN NCC", code="2PBBN")
    db_session.add(other_unit)
    db_session.flush()
    other_co = User(
        id=new_uuid(),
        unit_id=other_unit.id,
        contingent_id=None,
        email="co.other@cadence.ncc",
        password_hash=hash_password("CadencePass123!"),
        full_name="Col. Other Unit",
        role=Role.CO,
        is_active=True,
    )
    db_session.add(other_co)
    db_session.commit()
    assert (
        client.get(
            f"/cadets/{cp1.id}", headers={**auth_headers_for(other_co), "Accept": "text/html"}
        ).status_code
        == 403
    )


def test_rank_management_permissions_csrf_and_history_audit(client, db_session, seed_data):
    unit = seed_data["unit"]
    co = seed_data["co"]
    ano = seed_data["ano"]
    juo = seed_data["juo"]
    leader = seed_data["leader"]
    cadet1 = seed_data["cadet1"]
    cp1 = seed_data["profile_cadet1"]
    _, _, _, _, cp_beta = _create_second_contingent_with_cadet(db_session, unit)

    # Cadet / Leader / JUO can view own-scope rank history, with no promote/demote modal controls
    for viewer in (cadet1, leader, juo):
        res = client.get(
            f"/cadets/{cp1.id}/rank",
            headers={**auth_headers_for(viewer), "Accept": "text/html"},
        )
        assert res.status_code == 200
        assert "Promote Cadet" not in res.text
        assert "Demote Cadet" not in res.text
        patch_forbidden = client.patch(
            f"/api/cadets/{cp1.id}/rank",
            json={"rank": "LCPL", "reason": "Unauthorized rank escalation"},
            headers=auth_headers_for(viewer),
        )
        assert patch_forbidden.status_code == 403

    # ANO cannot view or mutate another contingent's cadet rank
    assert (
        client.get(
            f"/cadets/{cp_beta.id}/rank",
            headers={**auth_headers_for(ano), "Accept": "text/html"},
        ).status_code
        == 403
    )
    assert (
        client.patch(
            f"/api/cadets/{cp_beta.id}/rank",
            json={"rank": "LCPL", "reason": "Cross contingent rank edit"},
            headers=auth_headers_for(ano),
        ).status_code
        == 403
    )

    # Browser/HTMX cookie PATCH without CSRF token MUST fail with 403
    csrf_hdrs = _browser_login_headers(client, ano)
    no_csrf = client.patch(
        f"/api/cadets/{cp1.id}/rank",
        data={"rank": "LCPL", "reason": "Best cadet drill turn-out"},
        headers={"HX-Request": "true"},
    )
    assert no_csrf.status_code == 403

    # ANO views rank management page (shows Promote button, no Demote since currently CADET)
    ano_rank_page = client.get(f"/cadets/{cp1.id}/rank", headers={"Accept": "text/html"})
    assert ano_rank_page.status_code == 200
    assert "Promote Cadet" in ano_rank_page.text
    assert "Demote Cadet" not in ano_rank_page.text

    # HTMX PATCH with valid CSRF promotes cadet1 CADET -> CPL
    promote_res = client.patch(
        f"/api/cadets/{cp1.id}/rank",
        data={"rank": "CPL", "reason": "Best cadet drill turn-out"},
        headers={**csrf_hdrs, "HX-Request": "true"},
    )
    assert promote_res.status_code == 200
    assert promote_res.headers.get("HX-Redirect") == f"/cadets/{cp1.id}/rank"

    db_session.refresh(cp1)
    assert cp1.rank == Rank.CPL

    rh = (
        db_session.query(RankHistory)
        .filter(RankHistory.cadet_id == cp1.id)
        .order_by(RankHistory.created_at.desc())
        .first()
    )
    assert rh is not None
    assert rh.from_rank == Rank.CADET
    assert rh.to_rank == Rank.CPL
    assert rh.reason == "Best cadet drill turn-out"

    audit = (
        db_session.query(AuditLog)
        .filter(AuditLog.entity_type == "CadetProfile", AuditLog.entity_id == cp1.id)
        .first()
    )
    assert audit is not None
    assert audit.action == "CADET_RANK_CHANGED"

    # Updated rank history appears on /cadets/{id}/rank and /cadets/{id}; CO sees Demote option
    co_rank_page = client.get(
        f"/cadets/{cp1.id}/rank",
        headers={**auth_headers_for(co), "Accept": "text/html"},
    )
    assert co_rank_page.status_code == 200
    assert "Best cadet drill turn-out" in co_rank_page.text
    assert "PROMOTED" in co_rank_page.text
    assert "Demote Cadet" in co_rank_page.text
