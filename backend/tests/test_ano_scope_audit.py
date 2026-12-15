"""Comprehensive regression tests for ANO contingent isolation and hierarchy resolution."""

from __future__ import annotations

from datetime import date, timedelta

from database.base import new_uuid
from database.models import (
    AttendanceSheet,
    CadetProfile,
    Company,
    Contingent,
    LeaveRequest,
    LeaveStatus,
    Notice,
    Rank,
    Role,
    ScopeType,
    SheetStatus,
    Squad,
    Task,
    Unit,
    User,
)

from core.security import create_access_token, hash_password
from tests.conftest import auth_headers_for


def _make_user(
    db_session,
    *,
    unit_id: str | None,
    contingent_id: str | None,
    role: Role,
    email: str,
    full_name: str,
) -> User:
    user = User(
        id=new_uuid(),
        unit_id=unit_id,
        contingent_id=contingent_id,
        email=email,
        password_hash=hash_password("Pass123!"),
        full_name=full_name,
        role=role,
        is_active=True,
    )
    db_session.add(user)
    db_session.flush()
    return user


def _cookie_for(user: User) -> dict[str, str]:
    role_val = user.role.value if hasattr(user.role, "value") else str(user.role)
    token = create_access_token(
        subject=str(user.id),
        role=role_val,
        scopes={"unit_id": str(user.unit_id) if user.unit_id else None, "squad_id": None},
    )
    return {"access_token": token}


def _setup_two_contingents_and_second_unit(db_session, seed_data):
    """Build Contingent B in unit 1 plus a second unit (Unit 2) with full hierarchy."""
    unit1 = seed_data["unit"]
    cont_b = Contingent(id=new_uuid(), unit_id=unit1.id, name="Contingent Bravo")
    db_session.add(cont_b)
    db_session.flush()

    comp_b = Company(
        id=new_uuid(), unit_id=unit1.id, contingent_id=cont_b.id, name="Company Bravo"
    )
    db_session.add(comp_b)
    db_session.flush()

    squad_b = Squad(
        id=new_uuid(),
        unit_id=unit1.id,
        contingent_id=cont_b.id,
        company_id=comp_b.id,
        name="Bravo Squad 1",
    )
    db_session.add(squad_b)
    db_session.flush()

    ano_b = _make_user(
        db_session,
        unit_id=unit1.id,
        contingent_id=cont_b.id,
        role=Role.ANO,
        email="ano.bravo@cadence.ncc",
        full_name="ANO Bravo",
    )
    ano_unassigned = _make_user(
        db_session,
        unit_id=unit1.id,
        contingent_id=None,
        role=Role.ANO,
        email="ano.unassigned@cadence.ncc",
        full_name="ANO Unassigned",
    )
    cadet_b_user = _make_user(
        db_session,
        unit_id=unit1.id,
        contingent_id=cont_b.id,
        role=Role.CADET,
        email="cadet.bravo@cadence.ncc",
        full_name="Cadet Bravo",
    )
    cadet_b_profile = CadetProfile(
        id=new_uuid(),
        unit_id=unit1.id,
        contingent_id=cont_b.id,
        company_id=comp_b.id,
        squad_id=squad_b.id,
        user_id=cadet_b_user.id,
        cadet_no="CADET-BRV-01",
        rank=Rank.CADET,
    )
    db_session.add(cadet_b_profile)

    # Unit 2
    unit2 = Unit(id=new_uuid(), name="2 PB BN NCC", code="2PBBN")
    db_session.add(unit2)
    db_session.flush()
    cont_u2 = Contingent(id=new_uuid(), unit_id=unit2.id, name="Unit 2 Contingent")
    db_session.add(cont_u2)
    db_session.flush()
    comp_u2 = Company(
        id=new_uuid(), unit_id=unit2.id, contingent_id=cont_u2.id, name="Unit 2 Company"
    )
    db_session.add(comp_u2)
    db_session.flush()
    squad_u2 = Squad(
        id=new_uuid(),
        unit_id=unit2.id,
        contingent_id=cont_u2.id,
        company_id=comp_u2.id,
        name="Unit 2 Squad",
    )
    db_session.add(squad_u2)
    db_session.flush()

    db_session.commit()
    return {
        "cont_b": cont_b,
        "comp_b": comp_b,
        "squad_b": squad_b,
        "ano_b": ano_b,
        "ano_unassigned": ano_unassigned,
        "cadet_b_user": cadet_b_user,
        "cadet_b_profile": cadet_b_profile,
        "unit2": unit2,
        "cont_u2": cont_u2,
        "comp_u2": comp_u2,
        "squad_u2": squad_u2,
    }


def test_ano_and_co_org_scope_and_hierarchy(client, db_session, seed_data):
    """Verify ANO org access, unassigned ANO fail-closed behavior, and CO unit-wide access."""
    extra = _setup_two_contingents_and_second_unit(db_session, seed_data)
    ano_a = seed_data["ano"]
    co = seed_data["co"]
    comp_a = seed_data["company"]
    comp_b = extra["comp_b"]
    squad_b = extra["squad_b"]
    squad_u2 = extra["squad_u2"]
    ano_unassigned = extra["ano_unassigned"]

    # ANO A can create a squad in their own contingent's company and enroll a cadet there
    resp = client.post(
        "/api/org/squads",
        headers=auth_headers_for(ano_a),
        json={"name": "Alpha Squad 3", "parent_id": comp_a.id},
    )
    assert resp.status_code == 201
    own_squad_id = resp.json()["id"]

    resp = client.post(
        "/api/cadets",
        headers=auth_headers_for(ano_a),
        json={
            "full_name": "Cadet Own",
            "email": "cadet.own.org@cadence.ncc",
            "cadet_no": "CADET-OWN-99",
            "squad_id": own_squad_id,
        },
    )
    assert resp.status_code in (200, 201)

    # ANO A cannot create company or squad in Contingent B or Unit 2
    assert (
        client.post(
            "/api/org/companies",
            headers=auth_headers_for(ano_a),
            json={"name": "Illegal Co", "parent_id": extra["cont_b"].id},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/org/squads",
            headers=auth_headers_for(ano_a),
            json={"name": "Illegal Sq", "parent_id": comp_b.id},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/cadets",
            headers=auth_headers_for(ano_a),
            json={
                "full_name": "Cadet Cross",
                "email": "cadet.cross@cadence.ncc",
                "cadet_no": "CADET-CROSS-1",
                "squad_id": squad_b.id,
            },
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/cadets",
            headers=auth_headers_for(ano_a),
            json={
                "full_name": "Cadet Unit2",
                "email": "cadet.u2@cadence.ncc",
                "cadet_no": "CADET-U2-1",
                "squad_id": squad_u2.id,
            },
        ).status_code
        == 403
    )

    # Unassigned ANO (contingent_id=None) fails closed on org & admin endpoints
    unassigned_headers = auth_headers_for(ano_unassigned)
    assert client.get("/api/org/tree", headers=unassigned_headers).status_code == 403
    assert client.get("/api/cadets", headers=unassigned_headers).status_code == 403
    assert client.get("/api/audit", headers=unassigned_headers).status_code == 403
    assert (
        client.post(
            "/api/org/companies",
            headers=unassigned_headers,
            json={"name": "Should Fail"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/cadets/import",
            headers=unassigned_headers,
            files={
                "file": (
                    "cadets.csv",
                    b"full_name,email,cadet_no,rank,company,squad\n",
                    "text/csv",
                )
            },
        ).status_code
        == 403
    )

    # Frontend HTML routes reject unassigned ANO with 403 and restrict assigned ANO
    unassigned_cookies = _cookie_for(ano_unassigned)
    assert client.get("/admin/users", cookies=unassigned_cookies).status_code == 403
    assert client.get("/admin/squads", cookies=unassigned_cookies).status_code == 403
    assert client.get("/dashboard/ano", cookies=unassigned_cookies).status_code == 403
    assert client.get("/attendance/review", cookies=unassigned_cookies).status_code == 403

    assigned_ano_users = client.get("/admin/users", cookies=_cookie_for(ano_a))
    assert assigned_ano_users.status_code == 200
    assert "Contingent Alpha" in assigned_ano_users.text
    assert "Contingent Bravo" not in assigned_ano_users.text

    # CO retains unit-wide access across Contingent A & B, but is blocked from Unit 2
    co_headers = auth_headers_for(co)
    assert (
        client.post(
            "/api/org/squads",
            headers=co_headers,
            json={"name": "CO Bravo Squad 2", "parent_id": comp_b.id},
        ).status_code
        == 201
    )
    assert (
        client.post(
            "/api/org/squads",
            headers=co_headers,
            json={"name": "CO Unit2 Denied", "parent_id": extra["comp_u2"].id},
        ).status_code
        == 403
    )

    # Inconsistent DB hierarchy fails closed with 409
    bad_squad = Squad(
        id=new_uuid(),
        unit_id=seed_data["unit"].id,
        contingent_id=seed_data["contingent"].id,  # mismatch with comp_b (Contingent Bravo)
        company_id=comp_b.id,
        name="Corrupted Squad",
    )
    db_session.add(bad_squad)
    db_session.commit()
    assert (
        client.post(
            "/api/cadets",
            headers=co_headers,
            json={
                "full_name": "Bad Hierarchy Cadet",
                "email": "bad.hier@cadence.ncc",
                "cadet_no": "CADET-BAD-1",
                "squad_id": bad_squad.id,
            },
        ).status_code
        == 409
    )


def test_ano_attendance_and_contract_api_isolation(client, db_session, seed_data):
    """Verify ANO attendance workflows within own contingent and cross-contingent 403."""
    extra = _setup_two_contingents_and_second_unit(db_session, seed_data)
    ano_a = seed_data["ano"]
    co = seed_data["co"]
    squad_a = seed_data["squad1"]
    squad_b = extra["squad_b"]
    comp_b = extra["comp_b"]

    # ANO A creates parade + marks/submits/approves sheet in own contingent
    resp = client.post(
        "/api/parades",
        headers=auth_headers_for(ano_a),
        json={
            "title": "Alpha Drill",
            "date": f"{date.today().isoformat()}T08:00:00",
            "squad_id": squad_a.id,
        },
    )
    assert resp.status_code == 201
    own_parade_id = resp.json()["id"]
    own_sheet = (
        db_session.query(AttendanceSheet)
        .filter(AttendanceSheet.parade_id == own_parade_id)
        .first()
    )
    assert own_sheet is not None
    own_sheet_id = own_sheet.id

    assert (
        client.put(
            f"/api/attendance/sheets/{own_sheet_id}/records",
            headers=auth_headers_for(ano_a),
            json={"records": [{"cadet_id": seed_data["profile_cadet1"].id, "status": "PRESENT"}]},
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/attendance/sheets/{own_sheet_id}/submit",
            headers=auth_headers_for(ano_a),
            json={},
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/attendance/sheets/{own_sheet_id}/approve",
            headers=auth_headers_for(ano_a),
            json={},
        ).status_code
        == 200
    )

    # Create DRAFT and SUBMITTED sheets in Contingent B via CO API
    parade_b1 = client.post(
        "/api/parades",
        headers=auth_headers_for(co),
        json={
            "title": "Bravo Drill 1",
            "date": f"{date.today().isoformat()}T09:00:00",
            "squad_id": squad_b.id,
        },
    )
    assert parade_b1.status_code == 201
    draft_sheet_b = (
        db_session.query(AttendanceSheet)
        .filter(AttendanceSheet.parade_id == parade_b1.json()["id"])
        .first()
    )
    assert draft_sheet_b is not None

    parade_b2 = client.post(
        "/api/parades",
        headers=auth_headers_for(co),
        json={
            "title": "Bravo Drill 2",
            "date": f"{date.today().isoformat()}T10:00:00",
            "squad_id": squad_b.id,
        },
    )
    assert parade_b2.status_code == 201
    submitted_sheet_b = (
        db_session.query(AttendanceSheet)
        .filter(AttendanceSheet.parade_id == parade_b2.json()["id"])
        .first()
    )
    assert submitted_sheet_b is not None
    submitted_sheet_b.status = SheetStatus.SUBMITTED
    db_session.add(submitted_sheet_b)
    db_session.commit()

    ano_a_headers = auth_headers_for(ano_a)
    # Cross-contingent draft save & submit must return 403
    assert (
        client.put(
            f"/api/attendance/sheets/{draft_sheet_b.id}/records",
            headers=ano_a_headers,
            json={"records": []},
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/attendance/sheets/{draft_sheet_b.id}/submit",
            headers=ano_a_headers,
            json={},
        ).status_code
        == 403
    )
    # Cross-contingent approve must return 403 AND NOT mutate SUBMITTED -> JUO_REVIEWED
    assert (
        client.post(
            f"/api/attendance/sheets/{submitted_sheet_b.id}/approve",
            headers=ano_a_headers,
            json={},
        ).status_code
        == 403
    )
    db_session.refresh(submitted_sheet_b)
    assert submitted_sheet_b.status == SheetStatus.SUBMITTED
    assert (
        client.post(
            f"/api/attendance/sheets/{submitted_sheet_b.id}/return",
            headers=ano_a_headers,
        ).status_code
        == 403
    )

    # Analytics & absentees must restrict ANO to own contingent and deny unassigned ANO
    res_an = client.get("/api/analytics/attendance?level=battalion", headers=ano_a_headers)
    assert res_an.status_code == 200
    assert res_an.json()["labels"] == ["Contingent Alpha"]
    assert (
        client.get(
            f"/api/analytics/attendance?level=company&scope_id={comp_b.id}",
            headers=ano_a_headers,
        ).status_code
        == 403
    )
    unassigned_headers = auth_headers_for(extra["ano_unassigned"])
    assert (
        client.get(
            "/api/analytics/attendance?level=battalion", headers=unassigned_headers
        ).status_code
        == 403
    )
    assert client.get("/api/reports/absentees", headers=unassigned_headers).status_code == 403


def test_ano_tasks_leave_reports_notices_isolation(client, db_session, seed_data):
    """Verify ANO isolation across Tasks, Leave, Reports, and Notices."""
    extra = _setup_two_contingents_and_second_unit(db_session, seed_data)
    ano_a = seed_data["ano"]
    ano_b = extra["ano_b"]
    co = seed_data["co"]
    squad_a = seed_data["squad1"]
    squad_b = extra["squad_b"]
    cadet_b_user = extra["cadet_b_user"]
    cadet_b_profile = extra["cadet_b_profile"]
    ano_a_headers = auth_headers_for(ano_a)
    ano_b_headers = auth_headers_for(ano_b)
    unassigned_headers = auth_headers_for(extra["ano_unassigned"])

    # --- TASKS ---
    # ANO A cannot spoof contingent_id or target Contingent B squad/cadet
    assert (
        client.post(
            "/tasks",
            headers=ano_a_headers,
            json={
                "title": "Spoofed Contingent Task",
                "contingent_id": extra["cont_b"].id,
                "squad_id": squad_b.id,
            },
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/tasks",
            headers=ano_a_headers,
            json={"title": "Spoof Unscoped", "contingent_id": extra["cont_b"].id},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/tasks",
            headers=ano_a_headers,
            json={"title": "Cross Cadet", "assignee_id": cadet_b_user.id},
        ).status_code
        == 403
    )

    own_task_resp = client.post(
        "/tasks",
        headers=ano_a_headers,
        json={"title": "Alpha Own Task", "squad_id": squad_a.id},
    )
    assert own_task_resp.status_code == 201

    task_b = Task(
        id=new_uuid(),
        unit_id=seed_data["unit"].id,
        contingent_id=extra["cont_b"].id,
        squad_id=squad_b.id,
        created_by_id=co.id,
        assignee_id=cadet_b_user.id,
        title="Bravo Secret Task",
        submission_text="Done",
    )
    db_session.add(task_b)
    db_session.commit()

    ano_a_tasks = client.get("/tasks", headers=ano_a_headers)
    assert ano_a_tasks.status_code == 200
    assert all(t["id"] != task_b.id for t in ano_a_tasks.json())
    assert client.get(f"/tasks/{task_b.id}", headers=ano_a_headers).status_code == 403
    assert (
        client.post(
            f"/tasks/{task_b.id}/review",
            headers=ano_a_headers,
            json={"status": "DONE", "feedback": "Unauthorized"},
        ).status_code
        == 403
    )
    assert client.get("/tasks", headers=unassigned_headers).status_code == 403

    # --- LEAVE ---
    leave_b = LeaveRequest(
        id=new_uuid(),
        unit_id=seed_data["unit"].id,
        contingent_id=extra["cont_b"].id,
        company_id=extra["comp_b"].id,
        squad_id=squad_b.id,
        cadet_id=cadet_b_profile.id,
        from_date=date.today(),
        to_date=date.today() + timedelta(days=1),
        reason="Medical",
        status=LeaveStatus.PENDING_ANO,
    )
    db_session.add(leave_b)
    db_session.commit()

    assert all(
        item["id"] != leave_b.id for item in client.get("/leave", headers=ano_a_headers).json()
    )
    assert client.get(f"/leave/{leave_b.id}", headers=ano_a_headers).status_code == 403
    assert (
        client.post(f"/leave/{leave_b.id}/approve", headers=ano_a_headers, json={}).status_code
        == 403
    )
    assert (
        client.post(
            f"/leave/{leave_b.id}/reject",
            headers=ano_a_headers,
            json={"rejection_reason": "Unauthorized cross-contingent rejection"},
        ).status_code
        == 403
    )
    assert client.get("/leave", headers=unassigned_headers).status_code == 403
    # ANO B can approve leave in Contingent B
    assert (
        client.post(f"/leave/{leave_b.id}/approve", headers=ano_b_headers, json={}).status_code
        == 200
    )

    # --- REPORTS ---
    part_a = client.get("/reports/participation", headers=ano_a_headers)
    assert part_a.status_code == 200
    cadet_nos = [item["cadet_number"] for item in part_a.json()["cadets"]]
    assert "CADET-BRV-01" not in cadet_nos
    assert client.get("/reports/participation", headers=unassigned_headers).status_code == 403
    assert client.get("/reports/attendance", headers=unassigned_headers).status_code == 403
    assert client.get("/reports/leave", headers=unassigned_headers).status_code == 403

    # --- NOTICES ---
    assert (
        client.post(
            "/notices",
            headers=ano_a_headers,
            json={
                "title": "Cross Squad Notice",
                "content": "Cross contingent notice body",
                "target_squad_id": squad_b.id,
            },
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/notices",
            headers=ano_a_headers,
            json={
                "title": "Cross Contingent Notice",
                "content": "Cross contingent notice body",
                "target_scope_type": "CONTINGENT",
                "target_scope_id": extra["cont_b"].id,
            },
        ).status_code
        == 403
    )
    # ANO A own-contingent squad notice succeeds
    own_notice = client.post(
        "/notices",
        headers=ano_a_headers,
        json={
            "title": "Own Squad Notice",
            "content": "Briefing details for Alpha Squad",
            "target_squad_id": squad_a.id,
        },
    )
    assert own_notice.status_code == 201

    private_notice_b = Notice(
        id=new_uuid(),
        unit_id=seed_data["unit"].id,
        contingent_id=extra["cont_b"].id,
        author_id=ano_b.id,
        title="Bravo Private Notice",
        body="Bravo eyes only",
        target_scope_type=ScopeType.CONTINGENT,
        target_scope_id=extra["cont_b"].id,
        is_public=False,
    )
    db_session.add(private_notice_b)
    db_session.commit()

    assert all(
        n["id"] != private_notice_b.id
        for n in client.get("/notices", headers=ano_a_headers).json()
    )
    assert client.get(f"/notices/{private_notice_b.id}", headers=ano_a_headers).status_code == 403
    assert (
        client.patch(
            f"/notices/{private_notice_b.id}",
            headers=ano_a_headers,
            json={"title": "Tampered"},
        ).status_code
        == 403
    )
    assert (
        client.delete(f"/notices/{private_notice_b.id}", headers=ano_a_headers).status_code == 403
    )
    assert client.get("/notices", headers=unassigned_headers).status_code == 403
