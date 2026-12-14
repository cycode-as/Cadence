"""Regression tests for CADENCE stabilization audit fixes."""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta, timezone

import pytest
from database.base import new_uuid
from database.models import (
    AttendanceRecord,
    AttendanceSheet,
    AttendanceStatus,
    CadetProfile,
    Company,
    Contingent,
    ExamLevel,
    ExamResource,
    LeaveRequest,
    LeaveStatus,
    Notice,
    Parade,
    Rank,
    Role,
    RoleAssignment,
    ScopeType,
    SheetStatus,
    Squad,
    User,
)
from starlette.websockets import WebSocketDisconnect

from core.security import create_access_token, hash_password
from modules.tasks.schemas import TaskStatus
from tests.conftest import auth_headers_for


def _create_second_contingent(db_session, unit):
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
    return cont2, comp2, sq_beta


def test_change_password_form_preserves_logged_in_user_identity(client, seed_data):
    cadet1 = seed_data["cadet1"]
    login_get = client.get("/login", headers={"Accept": "text/html"})
    assert login_get.status_code == 200
    csrf = client.cookies.get("csrf_token")
    assert csrf

    login_res = client.post(
        "/auth/login",
        data={
            "email": cadet1.email,
            "password": "CadencePass123!",
            "csrf_token": csrf,
        },
        headers={"Accept": "text/html"},
        follow_redirects=False,
    )
    assert login_res.status_code == 303

    pw_res = client.post(
        "/auth/change-password",
        data={
            "current_password": "CadencePass123!",
            "new_password": "UpdatedPass456!",
            "confirm_password": "UpdatedPass456!",
            "csrf_token": client.cookies.get("csrf_token"),
        },
        headers={"Accept": "text/html"},
    )
    assert pw_res.status_code == 200
    assert cadet1.full_name in pw_res.text
    assert ">GUEST<" not in pw_res.text
    assert "Guest Mode" not in pw_res.text


def test_csrf_refresh_cookie_only_json_rejected_without_token(client, seed_data):
    cadet1 = seed_data["cadet1"]
    client.get("/login", headers={"Accept": "text/html"})
    csrf = client.cookies.get("csrf_token")
    login_res = client.post(
        "/auth/login",
        data={
            "email": cadet1.email,
            "password": "CadencePass123!",
            "csrf_token": csrf,
        },
        headers={"Accept": "text/html"},
        follow_redirects=False,
    )
    assert login_res.status_code == 303
    assert client.cookies.get("refresh_token")

    refresh_no_csrf = client.post("/auth/refresh", json={})
    assert refresh_no_csrf.status_code == 403


def test_presence_fragment_requires_authentication(client, seed_data):
    squad1 = seed_data["squad1"]
    unauth = client.get(
        f"/fragments/presence/squad/{squad1.id}",
        headers={"Accept": "text/html"},
        follow_redirects=False,
    )
    assert unauth.status_code == 302
    assert "/login" in unauth.headers["location"]

    htmx_unauth = client.get(
        f"/fragments/presence/squad/{squad1.id}",
        headers={"HX-Request": "true"},
        follow_redirects=False,
    )
    assert htmx_unauth.status_code == 401
    assert htmx_unauth.headers.get("HX-Redirect", "").startswith("/login")


def test_websocket_rejects_user_with_must_change_password(client, db_session, seed_data):
    cadet1 = seed_data["cadet1"]
    cadet1.must_change_password = True
    db_session.commit()

    token = create_access_token(subject=cadet1.id, role="CADET")
    client.cookies.set("access_token", token)
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws"):
            pass


def test_notices_public_default_scope_guards_and_ownership(
    client, db_session, seed_data
):
    co = seed_data["co"]
    ano = seed_data["ano"]
    juo = seed_data["juo"]
    unit = seed_data["unit"]

    # Published internal battalion notice with omitted is_public defaults to private
    ano_res = client.post(
        "/notices",
        json={
            "title": "Internal Contingent Drill Prep",
            "body": "Report in clean ceremonial uniform at 0600 hours.",
            "scope_type": "BATTALION",
            "is_published": True,
        },
        headers=auth_headers_for(ano),
    )
    assert ano_res.status_code == 201
    assert ano_res.json()["is_public"] is False

    pub_res = client.get("/api/public/notices")
    assert pub_res.status_code == 200
    assert all(n["title"] != "Internal Contingent Drill Prep" for n in pub_res.json())

    # JUO cannot publish BATTALION or CONTINGENT notices
    for forbidden_scope in ("BATTALION", "CONTINGENT"):
        juo_res = client.post(
            "/notices",
            json={
                "title": f"JUO {forbidden_scope} Notice",
                "body": "Attempted broadcast beyond company scope.",
                "scope_type": forbidden_scope,
                "is_published": True,
            },
            headers=auth_headers_for(juo),
        )
        assert juo_res.status_code == 403

    # ANO cannot edit or delete a CO-authored unit-wide BATTALION notice
    co_notice = Notice(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=None,
        author_id=co.id,
        title="CO Battalion Directive",
        body="Unit inspection scheduled next week.",
        target_scope_type=ScopeType.BATTALION,
        target_scope_id=unit.id,
        is_public=False,
    )
    db_session.add(co_notice)
    db_session.commit()

    ano_patch = client.patch(
        f"/notices/{co_notice.id}",
        json={"title": "Tampered Title"},
        headers=auth_headers_for(ano),
    )
    assert ano_patch.status_code == 403

    ano_del = client.delete(
        f"/notices/{co_notice.id}",
        headers=auth_headers_for(ano),
    )
    assert ano_del.status_code == 403


def test_org_duplicate_conflict_exam_ownership_and_cadet_role_guards(
    client, db_session, seed_data
):
    co = seed_data["co"]
    ano = seed_data["ano"]
    unit = seed_data["unit"]
    contingent = seed_data["contingent"]
    squad1 = seed_data["squad1"]

    # Duplicate contingent returns 409 Conflict cleanly
    dup_cont = client.post(
        "/api/org/contingents",
        json={"name": contingent.name},
        headers=auth_headers_for(co),
    )
    assert dup_cont.status_code == 409

    # ANO cannot modify or delete CO unit-wide ExamResource
    co_exam = ExamResource(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=None,
        created_by_id=co.id,
        title="CO Battalion B-Cert Guide",
        description="Unit wide training syllabus.",
        level=ExamLevel.B,
        url="https://example.org/b-cert.pdf",
    )
    db_session.add(co_exam)
    db_session.commit()

    ano_patch_exam = client.patch(
        f"/api/exam-resources/{co_exam.id}",
        json={"title": "Edited by ANO"},
        headers=auth_headers_for(ano),
    )
    assert ano_patch_exam.status_code == 403

    ano_del_exam = client.delete(
        f"/api/exam-resources/{co_exam.id}",
        headers=auth_headers_for(ano),
    )
    assert ano_del_exam.status_code == 403

    # ANO cannot alter peer ANO role (even when peer ANO has a CadetProfile)
    peer_ano = User(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=contingent.id,
        email="peer.ano@cadence.ncc",
        password_hash=hash_password("CadencePass123!"),
        full_name="Lt. Peer ANO",
        role=Role.ANO,
        is_active=True,
    )
    db_session.add(peer_ano)
    db_session.flush()
    peer_ano_cp = CadetProfile(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=contingent.id,
        company_id=seed_data["company"].id,
        squad_id=squad1.id,
        user_id=peer_ano.id,
        cadet_no="CADET-PANO-01",
        rank=Rank.CDT if hasattr(Rank, "CDT") else Rank.CADET,
    )
    db_session.add(peer_ano_cp)
    db_session.commit()

    role_res = client.patch(
        f"/api/cadets/{peer_ano_cp.id}/role",
        json={"role": "CADET"},
        headers=auth_headers_for(ano),
    )
    assert role_res.status_code == 403

    # ANO cannot promote a cadet to ANO or CO
    promote_ano = client.patch(
        f"/api/cadets/{seed_data['profile_cadet1'].id}/role",
        json={"role": "ANO"},
        headers=auth_headers_for(ano),
    )
    assert promote_ano.status_code == 403

    # Creating a cadet via POST /api/cadets creates an active RoleAssignment
    create_cdt = client.post(
        "/api/cadets",
        json={
            "full_name": "Cdt. Role Sync",
            "email": "rolesync@cadence.ncc",
            "cadet_no": "CADET-RS-01",
            "rank": "CADET",
            "squad_id": squad1.id,
        },
        headers=auth_headers_for(ano),
    )
    assert create_cdt.status_code == 201
    new_user = db_session.query(User).filter(User.email == "rolesync@cadence.ncc").first()
    assert new_user is not None
    ra = (
        db_session.query(RoleAssignment)
        .filter(RoleAssignment.user_id == new_user.id, RoleAssignment.is_active.is_(True))
        .first()
    )
    assert ra is not None
    assert ra.role == Role.CADET
    assert ra.scope_type == ScopeType.SELF


def test_tasks_horizontal_isolation_squad_wide_progress_and_review_guards(
    client, db_session, seed_data
):
    leader = seed_data["leader"]
    cadet1 = seed_data["cadet1"]
    unit = seed_data["unit"]
    contingent = seed_data["contingent"]
    company = seed_data["company"]
    squad1 = seed_data["squad1"]

    # Same-squad peer cadet
    peer = User(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=contingent.id,
        email="squadmate@cadence.ncc",
        password_hash=hash_password("CadencePass123!"),
        full_name="Cdt. Squad Mate",
        role=Role.CADET,
        is_active=True,
    )
    db_session.add(peer)
    db_session.flush()
    db_session.add(
        CadetProfile(
            id=new_uuid(),
            unit_id=unit.id,
            contingent_id=contingent.id,
            company_id=company.id,
            squad_id=squad1.id,
            user_id=peer.id,
            cadet_no="CADET-SM-01",
            rank=Rank.CADET,
        )
    )
    db_session.commit()

    due = (datetime.now(timezone.utc) + timedelta(days=2)).date().isoformat()
    # Individual task assigned to cadet1
    indiv = client.post(
        "/tasks",
        json={
            "title": "Individual Rifle Cleaning",
            "description": "Clean and oil assigned rifle before inspection.",
            "due_date": due,
            "priority": "MEDIUM",
            "squad_id": squad1.id,
            "assignee_id": cadet1.id,
        },
        headers=auth_headers_for(leader),
    )
    assert indiv.status_code == 201
    indiv_id = indiv.json()["id"]

    # Same-squad peer cannot mutate or submit cadet1's individual task
    assert (
        client.patch(
            f"/tasks/{indiv_id}",
            json={"status": TaskStatus.IN_PROGRESS.value},
            headers=auth_headers_for(peer),
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/tasks/{indiv_id}/submit",
            json={"submission_text": "Hijacked submission"},
            headers=auth_headers_for(peer),
        ).status_code
        == 403
    )

    # Unsubmitted task HTML detail must not expose Review form to leader
    detail_html = client.get(
        f"/tasks/{indiv_id}",
        headers={**auth_headers_for(leader), "Accept": "text/html"},
    )
    assert detail_html.status_code == 200
    assert "Review Submission" not in detail_html.text

    # Rework clears submission_text as well as submitted_at
    assert (
        client.post(
            f"/tasks/{indiv_id}/submit",
            json={"submission_text": "Initial rough draft"},
            headers=auth_headers_for(cadet1),
        ).status_code
        == 200
    )
    rework = client.post(
        f"/tasks/{indiv_id}/review",
        json={"status": "REJECTED", "feedback": "Needs rework"},
        headers=auth_headers_for(leader),
    )
    assert rework.status_code == 200
    assert rework.json()["status"] == TaskStatus.TODO.value
    assert rework.json()["submission_text"] is None
    assert rework.json()["submitted_at"] is None

    # Squad-wide task (assignee_id=None) allows squad cadet progress update
    squad_task = client.post(
        "/tasks",
        json={
            "title": "Squad Flagpole Duty",
            "description": "Setup parade ground flags together.",
            "due_date": due,
            "priority": "LOW",
            "squad_id": squad1.id,
            "assignee_id": None,
        },
        headers=auth_headers_for(leader),
    )
    assert squad_task.status_code == 201
    sq_task_id = squad_task.json()["id"]
    sq_patch = client.patch(
        f"/tasks/{sq_task_id}",
        json={"status": TaskStatus.IN_PROGRESS.value},
        headers=auth_headers_for(cadet1),
    )
    assert sq_patch.status_code == 200
    assert sq_patch.json()["status"] == TaskStatus.IN_PROGRESS.value


def test_leave_workflow_guards_invalid_status_and_locked_sheet_sync(
    client, db_session, seed_data
):
    profile_cadet1 = seed_data["profile_cadet1"]
    profile_leader = seed_data["profile_leader"]
    leader = seed_data["leader"]
    juo = seed_data["juo"]
    ano = seed_data["ano"]
    unit = seed_data["unit"]
    contingent = seed_data["contingent"]
    squad1 = seed_data["squad1"]

    # Invalid status_filter -> 422
    bad_filter = client.get("/leave?status=NOT_A_REAL_STATUS", headers=auth_headers_for(ano))
    assert bad_filter.status_code == 422

    # Leader cannot self-review or self-reject own leave
    today = date.today()
    own_leave = LeaveRequest(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=contingent.id,
        company_id=seed_data["company"].id,
        squad_id=squad1.id,
        cadet_id=profile_leader.id,
        from_date=today + timedelta(days=1),
        to_date=today + timedelta(days=2),
        reason="Medical checkup appointment",
        status=LeaveStatus.PENDING_LEADER,
    )
    db_session.add(own_leave)
    db_session.commit()

    assert (
        client.post(
            f"/leave/{own_leave.id}/forward",
            json={"comments": "Self forward"},
            headers=auth_headers_for(leader),
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/leave/{own_leave.id}/reject",
            json={"rejection_reason": "Self reject test"},
            headers=auth_headers_for(leader),
        ).status_code
        == 403
    )

    # Cadet leave escalated to PENDING_JUO cannot be rejected by CADET_LEADER,
    # and HTML detail hides action buttons for Leader
    pending_juo_leave = LeaveRequest(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=contingent.id,
        company_id=seed_data["company"].id,
        squad_id=squad1.id,
        cadet_id=profile_cadet1.id,
        from_date=today + timedelta(days=5),
        to_date=today + timedelta(days=5),
        reason="Family ceremony out of town",
        status=LeaveStatus.PENDING_JUO,
    )
    # Create an overlapping parade whose sheet is already ANO_APPROVED
    parade = Parade(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=contingent.id,
        company_id=seed_data["company"].id,
        title="Locked Parade",
        parade_date=today + timedelta(days=5),
        created_by_id=ano.id,
    )
    db_session.add_all([pending_juo_leave, parade])
    db_session.flush()

    locked_sheet = AttendanceSheet(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=contingent.id,
        company_id=seed_data["company"].id,
        squad_id=squad1.id,
        parade_id=parade.id,
        status=SheetStatus.ANO_APPROVED,
        submitted_by_id=leader.id,
        approved_by_id=ano.id,
    )
    db_session.add(locked_sheet)
    db_session.flush()
    existing_rec = AttendanceRecord(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=contingent.id,
        sheet_id=locked_sheet.id,
        cadet_id=profile_cadet1.id,
        status=AttendanceStatus.ABSENT,
        marked_by_id=leader.id,
    )
    db_session.add(existing_rec)
    db_session.commit()

    # Leader blocked from rejecting PENDING_JUO leave
    assert (
        client.post(
            f"/leave/{pending_juo_leave.id}/reject",
            json={"rejection_reason": "Leader trying out of turn"},
            headers=auth_headers_for(leader),
        ).status_code
        == 403
    )
    leader_html = client.get(
        f"/leave/{pending_juo_leave.id}",
        headers={**auth_headers_for(leader), "Accept": "text/html"},
    )
    assert leader_html.status_code == 200
    assert "Forward Request" not in leader_html.text
    assert "Reject Request" not in leader_html.text

    # JUO forwards to PENDING_ANO, ANO approves -> ANO_APPROVED sheet stays ABSENT
    assert (
        client.post(
            f"/leave/{pending_juo_leave.id}/forward",
            json={"comments": "Forwarded by JUO"},
            headers=auth_headers_for(juo),
        ).status_code
        == 200
    )
    approve_res = client.post(
        f"/leave/{pending_juo_leave.id}/approve",
        json={"comments": "Approved by ANO"},
        headers=auth_headers_for(ano),
    )
    assert approve_res.status_code == 200
    assert approve_res.json()["status"] == LeaveStatus.APPROVED.value

    db_session.refresh(existing_rec)
    assert existing_rec.status == AttendanceStatus.ABSENT


def test_attendance_reports_dashboards_and_bell_htmx_fixes(
    client, db_session, seed_data
):
    unit = seed_data["unit"]
    ano = seed_data["ano"]
    juo = seed_data["juo"]
    leader = seed_data["leader"]
    cadet1 = seed_data["cadet1"]
    profile_cadet1 = seed_data["profile_cadet1"]
    squad1 = seed_data["squad1"]
    _, comp2, _ = _create_second_contingent(db_session, unit)

    # Unassigned cadet sees [] on GET /attendance/parades
    unassigned_cdt = User(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=None,
        email="unassigned.cdt@cadence.ncc",
        password_hash=hash_password("CadencePass123!"),
        full_name="Cdt. Unassigned",
        role=Role.CADET,
        is_active=True,
    )
    db_session.add(unassigned_cdt)
    db_session.commit()
    parades_res = client.get(
        "/attendance/parades", headers=auth_headers_for(unassigned_cdt)
    )
    assert parades_res.status_code == 200
    assert parades_res.json() == []

    # Reports: LATE counts toward attended/attendance_percentage,
    # and JUO total_parades excludes other contingent's parades
    today = date.today()
    p_own = Parade(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=seed_data["contingent"].id,
        company_id=seed_data["company"].id,
        title="Own Company Parade",
        parade_date=today,
        created_by_id=ano.id,
    )
    p_other = Parade(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=comp2.contingent_id,
        company_id=comp2.id,
        title="Other Contingent Parade",
        parade_date=today,
        created_by_id=seed_data["co"].id,
    )
    db_session.add_all([p_own, p_other])
    db_session.flush()

    sheet_unmarked = AttendanceSheet(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=seed_data["contingent"].id,
        company_id=seed_data["company"].id,
        squad_id=squad1.id,
        parade_id=p_own.id,
        status=SheetStatus.DRAFT,
        submitted_by_id=leader.id,
    )
    db_session.add(sheet_unmarked)
    db_session.commit()

    # CADET_LEADER dashboard with unmarked latest sheet must NOT display "100% present"
    leader_dash = client.get(
        "/dashboard/leader",
        headers={**auth_headers_for(leader), "Accept": "text/html"},
    )
    assert leader_dash.status_code == 200
    assert "Attendance not yet marked for latest parade." in leader_dash.text
    assert "100% present" not in leader_dash.text

    # Add a LATE record -> report counts it as present (100%) and JUO total_parades == 1
    db_session.add(
        AttendanceRecord(
            id=new_uuid(),
            unit_id=unit.id,
            contingent_id=seed_data["contingent"].id,
            sheet_id=sheet_unmarked.id,
            cadet_id=profile_cadet1.id,
            status=AttendanceStatus.LATE,
            marked_by_id=leader.id,
        )
    )
    # Active leave today + future leave next week: ANO dashboard counts only active today
    db_session.add_all(
        [
            LeaveRequest(
                id=new_uuid(),
                unit_id=unit.id,
                contingent_id=seed_data["contingent"].id,
                company_id=seed_data["company"].id,
                squad_id=squad1.id,
                cadet_id=profile_cadet1.id,
                from_date=today - timedelta(days=1),
                to_date=today + timedelta(days=1),
                reason="Currently on approved medical leave",
                status=LeaveStatus.APPROVED,
            ),
            LeaveRequest(
                id=new_uuid(),
                unit_id=unit.id,
                contingent_id=seed_data["contingent"].id,
                company_id=seed_data["company"].id,
                squad_id=squad1.id,
                cadet_id=profile_cadet1.id,
                from_date=today + timedelta(days=10),
                to_date=today + timedelta(days=12),
                reason="Future approved leave",
                status=LeaveStatus.APPROVED,
            ),
        ]
    )
    notice = Notice(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=None,
        author_id=ano.id,
        title="Mark Read Header Notice",
        body="Check HX-Trigger bellUpdated response header.",
        target_scope_type=ScopeType.BATTALION,
        target_scope_id=unit.id,
        is_public=False,
    )
    db_session.add(notice)
    db_session.commit()

    rep = client.get("/reports/attendance", headers=auth_headers_for(juo))
    assert rep.status_code == 200
    rep_json = rep.json()
    assert rep_json["total_parades"] == 1
    assert rep_json["present_count"] == 1
    assert rep_json["attendance_rate"] == 100.0

    # Notice mark-as-read emits HX-Trigger: bellUpdated
    read_res = client.post(
        f"/api/notices/{notice.id}/read",
        headers={**auth_headers_for(cadet1), "HX-Request": "true"},
    )
    assert read_res.status_code == 200
    assert read_res.headers.get("HX-Trigger") == "bellUpdated"

    # ANO dashboard on_leave == 1 (excludes future approved leave)
    ano_dash = client.get(
        "/dashboard/ano",
        headers={**auth_headers_for(ano), "Accept": "text/html"},
    )
    assert ano_dash.status_code == 200
    m = re.search(
        r"Currently On Leave</dt>\s*<dd[^>]*>(\d+)</dd>",
        ano_dash.text,
        re.DOTALL,
    )
    assert m is not None
    assert m.group(1) == "1"


def test_cors_origins_configured_without_wildcard(client):
    from core.config import Settings, settings

    origins = settings.get_cors_origins()
    assert "*" not in origins
    assert "http://localhost:8000" in origins

    parsed = Settings(
        jwt_secret="x" * 32,
        cors_origins="https://app.example.org, *, http://localhost:9000",
    ).get_cors_origins()
    assert parsed == ["https://app.example.org", "http://localhost:9000"]

    ok_preflight = client.options(
        "/auth/me",
        headers={
            "Origin": "http://localhost:8000",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert ok_preflight.headers.get("access-control-allow-origin") == "http://localhost:8000"

    bad_preflight = client.options(
        "/auth/me",
        headers={
            "Origin": "https://untrusted.example.com",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert bad_preflight.headers.get("access-control-allow-origin") is None


def test_websocket_presence_join_and_fragment_enforce_org_scope(client, db_session, seed_data):
    from realtime.websocket import manager

    unit = seed_data["unit"]
    ano = seed_data["ano"]
    leader = seed_data["leader"]
    squad1 = seed_data["squad1"]
    squad2 = seed_data["squad2"]
    cont2, comp2, sq_beta = _create_second_contingent(db_session, unit)

    parade_a = Parade(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=seed_data["contingent"].id,
        company_id=seed_data["company"].id,
        title="Squad 1 Parade",
        parade_date=date.today(),
        created_by_id=ano.id,
    )
    parade_b = Parade(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=cont2.id,
        company_id=comp2.id,
        title="Contingent Beta Parade",
        parade_date=date.today(),
        created_by_id=seed_data["co"].id,
    )
    db_session.add_all([parade_a, parade_b])
    db_session.flush()

    sheet_sq2 = AttendanceSheet(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=seed_data["contingent"].id,
        company_id=seed_data["company"].id,
        parade_id=parade_a.id,
        squad_id=squad2.id,
        status=SheetStatus.DRAFT,
    )
    sheet_beta = AttendanceSheet(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=cont2.id,
        company_id=comp2.id,
        parade_id=parade_b.id,
        squad_id=sq_beta.id,
        status=SheetStatus.DRAFT,
    )
    sheet_sq1 = AttendanceSheet(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=seed_data["contingent"].id,
        company_id=seed_data["company"].id,
        parade_id=parade_a.id,
        squad_id=squad1.id,
        status=SheetStatus.DRAFT,
    )
    db_session.add_all([sheet_sq2, sheet_beta, sheet_sq1])
    db_session.commit()

    # Cross-contingent presence fragment returns 403
    frag_forbidden = client.get(
        f"/fragments/presence/attendance_sheet/{sheet_beta.id}",
        headers=auth_headers_for(ano),
    )
    assert frag_forbidden.status_code == 403

    # Unknown / fake presence target returns 403
    frag_unknown = client.get(
        "/fragments/presence/attendance_sheet/nonexistent-id",
        headers=auth_headers_for(ano),
    )
    assert frag_unknown.status_code == 403

    # Leader cannot join presence on Squad 2's sheet or Contingent Beta's sheet
    leader_token = create_access_token(subject=leader.id, role="CADET_LEADER")
    with client.websocket_connect(f"/ws?token={leader_token}") as ws:
        for forbidden_id in (sheet_sq2.id, sheet_beta.id, "nonexistent-sheet"):
            ws.send_text(
                json.dumps(
                    {
                        "type": "presence.join",
                        "entity": "attendance_sheet",
                        "entity_id": forbidden_id,
                    }
                )
            )
            err = ws.receive_json()
            assert err["event"] == "error"
            assert manager.get_viewers("attendance_sheet", forbidden_id) == []

        # Authorized join on Squad 1 sheet succeeds
        ws.send_text(
            json.dumps(
                {
                    "type": "presence.join",
                    "entity": "attendance_sheet",
                    "entity_id": sheet_sq1.id,
                }
            )
        )
        ok = ws.receive_json()
        assert ok["event"] == "presence.updated"
        assert ok["entity_id"] == sheet_sq1.id
        assert len(ok["viewers"]) == 1


def test_inactive_user_blocked_and_excluded_from_attendance_and_roster(
    client, db_session, seed_data
):
    from fastapi import HTTPException

    from modules.auth.service import generate_otp

    cadet1 = seed_data["cadet1"]
    profile_cadet1 = seed_data["profile_cadet1"]
    leader = seed_data["leader"]
    ano = seed_data["ano"]
    squad1 = seed_data["squad1"]

    # Create a parade & sheet while cadet1 is still in squad1, then deactivate cadet1
    parade = Parade(
        id=new_uuid(),
        unit_id=seed_data["unit"].id,
        contingent_id=seed_data["contingent"].id,
        company_id=seed_data["company"].id,
        title="Active Roster Check Parade",
        parade_date=date.today(),
        created_by_id=ano.id,
    )
    db_session.add(parade)
    db_session.flush()
    sheet = AttendanceSheet(
        id=new_uuid(),
        unit_id=seed_data["unit"].id,
        contingent_id=seed_data["contingent"].id,
        company_id=seed_data["company"].id,
        parade_id=parade.id,
        squad_id=squad1.id,
        status=SheetStatus.DRAFT,
    )
    db_session.add(sheet)
    db_session.commit()

    # Log in before deactivation to capture a refresh token cookie
    client.get("/login", headers={"Accept": "text/html"})
    csrf = client.cookies.get("csrf_token")
    login_ok = client.post(
        "/auth/login",
        data={"email": cadet1.email, "password": "CadencePass123!", "csrf_token": csrf},
        follow_redirects=False,
    )
    assert login_ok.status_code == 303
    refresh_cookie = client.cookies.get("refresh_token")
    assert refresh_cookie

    # Deactivate user
    cadet1.is_active = False
    db_session.commit()

    # Auth endpoints reject inactive user
    assert (
        client.get("/auth/me", headers=auth_headers_for(cadet1)).status_code == 403
    )
    assert (
        client.post(
            "/auth/login",
            json={"email": cadet1.email, "password": "CadencePass123!"},
        ).status_code
        == 403
    )
    assert (
        client.post("/auth/refresh", json={"refresh_token": refresh_cookie}).status_code == 401
    )
    ws_token = create_access_token(subject=cadet1.id, role="CADET")
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(f"/ws?token={ws_token}"):
            pass
    with pytest.raises(HTTPException) as otp_exc:
        generate_otp(db_session, cadet1, "EMAIL_MFA")
    assert otp_exc.value.status_code == 403

    # Inactive cadet excluded from roster, participation report, and attendance sheet view model
    roster = client.get("/api/cadets", headers=auth_headers_for(leader)).json()
    assert all(item["id"] != profile_cadet1.id for item in roster)

    part = client.get("/reports/participation", headers=auth_headers_for(ano)).json()
    assert all(item["cadet_id"] != profile_cadet1.id for item in part["cadets"])

    vm = client.get(
        f"/api/attendance/sheets/{sheet.id}", headers=auth_headers_for(leader)
    ).json()
    assert all(rec["cadet_profile_id"] != profile_cadet1.id for rec in vm["records"])

    # Marking attendance for inactive cadet is rejected
    mark_inactive = client.put(
        f"/api/attendance/sheets/{sheet.id}/records",
        json={"records": [{"cadet_id": profile_cadet1.id, "status": "PRESENT"}]},
        headers=auth_headers_for(leader),
    )
    assert mark_inactive.status_code == 400


def test_leave_overlap_officer_eligibility_reports_isolation_and_bell_parity(
    client, db_session, seed_data
):
    unit = seed_data["unit"]
    co = seed_data["co"]
    ano = seed_data["ano"]
    juo = seed_data["juo"]
    cadet1 = seed_data["cadet1"]
    squad1 = seed_data["squad1"]
    squad2 = seed_data["squad2"]

    # Attach a legacy CadetProfile to CO to ensure CO/ANO role check still blocks cadet leave
    db_session.add(
        CadetProfile(
            id=new_uuid(),
            unit_id=unit.id,
            contingent_id=seed_data["contingent"].id,
            company_id=seed_data["company"].id,
            squad_id=squad1.id,
            user_id=co.id,
            cadet_no="CADET-CO-LEG",
            rank=Rank.CADET,
        )
    )
    cont2, _, _ = _create_second_contingent(db_session, unit)
    # Contingent B parade with company_id=None must NOT appear in Contingent A JUO totals
    db_session.add(
        Parade(
            id=new_uuid(),
            unit_id=unit.id,
            contingent_id=cont2.id,
            company_id=None,
            title="Contingent Beta Unit Parade",
            parade_date=date.today(),
            created_by_id=co.id,
        )
    )
    # Squad 2 notice (in JUO's company, different from JUO's own squad1)
    db_session.add(
        Notice(
            id=new_uuid(),
            unit_id=unit.id,
            contingent_id=seed_data["contingent"].id,
            author_id=ano.id,
            title="Squad 2 Inspection Alert",
            body="Bravo squad uniform inspection tomorrow at 0700.",
            target_scope_type=ScopeType.SQUAD,
            target_scope_id=squad2.id,
            is_public=False,
        )
    )
    db_session.commit()

    # 1. CO / ANO blocked from applying for cadet leave
    d1 = date.today() + timedelta(days=2)
    d2 = date.today() + timedelta(days=4)
    for officer in (co, ano):
        res = client.post(
            "/leave",
            json={
                "from_date": d1.isoformat(),
                "to_date": d2.isoformat(),
                "reason": "Officer should not submit cadet leave",
            },
            headers=auth_headers_for(officer),
        )
        assert res.status_code == 403

    # 2. Overlapping leave rejected with 409, rejected leave does not block re-apply
    ok_leave = client.post(
        "/leave",
        json={
            "from_date": d1.isoformat(),
            "to_date": d2.isoformat(),
            "reason": "University exam schedule",
        },
        headers=auth_headers_for(cadet1),
    )
    assert ok_leave.status_code == 201
    leave_id = ok_leave.json()["id"]

    overlap_res = client.post(
        "/leave",
        json={
            "from_date": (d1 + timedelta(days=1)).isoformat(),
            "to_date": (d2 + timedelta(days=1)).isoformat(),
            "reason": "Duplicate overlapping dates",
        },
        headers=auth_headers_for(cadet1),
    )
    assert overlap_res.status_code == 409

    # Reject first leave -> cadet can re-apply for the exact same dates
    assert (
        client.post(
            f"/leave/{leave_id}/reject",
            json={"rejection_reason": "Please attach exam hall ticket"},
            headers=auth_headers_for(seed_data["leader"]),
        ).status_code
        == 200
    )
    reapply = client.post(
        "/leave",
        json={
            "from_date": d1.isoformat(),
            "to_date": d2.isoformat(),
            "reason": "Re-applied with exam hall ticket attached",
        },
        headers=auth_headers_for(cadet1),
    )
    assert reapply.status_code == 201

    # 3. JUO participation/attendance report excludes Contingent Beta's company_id=None parade
    att_rep = client.get("/reports/attendance", headers=auth_headers_for(juo)).json()
    part_rep = client.get("/reports/participation", headers=auth_headers_for(juo)).json()
    assert att_rep["total_parades"] == 0
    assert len(part_rep["cadets"]) >= 1
    assert all(c["total_parades"] == 0 for c in part_rep["cadets"])

    # 4. JUO bell unread_notices matches list_notices (includes Squad 2 in same company)
    juo_notices = client.get("/notices", headers=auth_headers_for(juo)).json()
    juo_bell = client.get("/api/me/bell", headers=auth_headers_for(juo)).json()
    assert len(juo_notices) == 1
    assert juo_bell["unread_notices"] == 1
