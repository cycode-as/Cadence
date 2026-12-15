"""Integration tests for Leave Management and attendance synchronization."""

import uuid
from datetime import datetime, timedelta, timezone

from database.base import new_uuid
from database.models import (
    AttendanceRecord,
    AttendanceSheet,
    AttendanceStatus,
    CadetProfile,
    Company,
    Contingent,
    LeaveRequest,
    LeaveStatus,
    Parade,
    Rank,
    Role,
    RoleAssignment,
    ScopeType,
    SheetStatus,
    Squad,
    Unit,
    User,
)

from core.security import hash_password
from tests.conftest import auth_headers_for


def test_leave_submission_and_approval_flow(client, seed_data, db_session):
    cadet1 = seed_data["cadet1"]
    leader = seed_data["leader"]
    ano = seed_data["ano"]
    cadet_headers = auth_headers_for(cadet1)
    leader_headers = auth_headers_for(leader)
    ano_headers = auth_headers_for(ano)

    now = datetime.now(timezone.utc)
    start_date = now + timedelta(days=2)
    end_date = now + timedelta(days=5)

    # 1. Cadet submits leave request -> PENDING_LEADER
    submit_res = client.post(
        "/leave",
        json={
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "reason": "Attending university semester examinations",
        },
        headers=cadet_headers,
    )
    assert submit_res.status_code == 201
    leave_id = submit_res.json()["id"]
    assert submit_res.json()["status"] in (LeaveStatus.PENDING_LEADER.value, "PENDING")
    assert submit_res.json()["cadet_id"] == cadet1.id

    # 2. Leader reviews leave -> PENDING_JUO / REVIEWED
    review_res = client.post(
        f"/leave/{leave_id}/review",
        json={"notes": "Exam datesheet verified by squad leader"},
        headers=leader_headers,
    )
    assert review_res.status_code == 200
    assert review_res.json()["status"] in (LeaveStatus.PENDING_JUO.value, "REVIEWED")
    assert review_res.json()["reviewed_by_id"] == leader.id

    # 3. Cadet cannot approve leave
    cadet_approve_res = client.post(
        f"/leave/{leave_id}/approve",
        headers=cadet_headers,
    )
    assert cadet_approve_res.status_code == 403

    # 4. ANO approves leave -> APPROVED
    approve_res = client.post(
        f"/leave/{leave_id}/approve",
        json={"notes": "Sanctioned official duty leave"},
        headers=ano_headers,
    )
    assert approve_res.status_code == 200
    assert approve_res.json()["status"] == LeaveStatus.APPROVED.value
    assert approve_res.json()["approved_by_id"] == ano.id


def test_leave_attendance_synchronization(client, seed_data, db_session):
    cadet1 = seed_data["cadet1"]
    ano = seed_data["ano"]
    contingent = seed_data["contingent"]
    company = seed_data["company"]
    cadet_headers = auth_headers_for(cadet1)
    ano_headers = auth_headers_for(ano)

    now = datetime.now(timezone.utc)
    leave_start = now + timedelta(days=1)
    leave_end = now + timedelta(days=3)
    parade_date = now + timedelta(days=2)  # Falls within leave window

    # Pre-existing parade session scheduled during the leave window
    parade = Parade(
        id=str(uuid.uuid4()),
        unit_id=cadet1.unit_id,
        contingent_id=contingent.id,
        company_id=company.id,
        title="Scheduled Battalion Parade",
        parade_date=parade_date.date(),
        scheduled_at=parade_date,
        created_by_id=ano.id,
    )
    db_session.add(parade)
    db_session.flush()

    # Cadet submits leave
    submit_res = client.post(
        "/leave",
        json={
            "start_date": leave_start.isoformat(),
            "end_date": leave_end.isoformat(),
            "reason": "Family medical emergency",
        },
        headers=cadet_headers,
    )
    leave_id = submit_res.json()["id"]

    # ANO approves leave directly
    approve_res = client.post(f"/leave/{leave_id}/approve", headers=ano_headers)
    assert approve_res.status_code == 200

    # Verify attendance record automatically synchronized to LEAVE
    synced_record = (
        db_session.query(AttendanceRecord)
        .filter(
            AttendanceRecord.cadet_id.in_([cadet1.id, cadet1.cadet_profile.id]),
        )
        .first()
    )
    assert synced_record is not None
    assert synced_record.status == AttendanceStatus.LEAVE
    assert synced_record.remarks == "Approved Leave"


def test_leave_rejection_flow(client, seed_data):
    cadet1 = seed_data["cadet1"]
    leader = seed_data["leader"]
    cadet_headers = auth_headers_for(cadet1)
    leader_headers = auth_headers_for(leader)

    now = datetime.now(timezone.utc)
    submit_res = client.post(
        "/leave",
        json={
            "start_date": (now + timedelta(days=1)).isoformat(),
            "end_date": (now + timedelta(days=2)).isoformat(),
            "reason": "Personal errands",
        },
        headers=cadet_headers,
    )
    leave_id = submit_res.json()["id"]

    # Reject with mandatory reason
    reject_res = client.post(
        f"/leave/{leave_id}/reject",
        json={"rejection_reason": "Insufficient justification for missing camp preparation"},
        headers=leader_headers,
    )
    assert reject_res.status_code == 200
    assert reject_res.json()["status"] == LeaveStatus.REJECTED.value
    assert "Insufficient justification" in reject_res.json()["rejection_reason"]


def test_leave_scope_isolation(client, seed_data):
    cadet1 = seed_data["cadet1"]
    cadet2 = seed_data["cadet2"]  # Cadet2 is in Squad 2
    leader1 = seed_data["leader"]  # Leader is in Squad 1
    cadet1_headers = auth_headers_for(cadet1)
    cadet2_headers = auth_headers_for(cadet2)
    leader1_headers = auth_headers_for(leader1)

    now = datetime.now(timezone.utc)
    # Cadet2 submits leave
    submit_res = client.post(
        "/leave",
        json={
            "start_date": (now + timedelta(days=1)).isoformat(),
            "end_date": (now + timedelta(days=2)).isoformat(),
            "reason": "Medical appointment",
        },
        headers=cadet2_headers,
    )
    leave2_id = submit_res.json()["id"]

    # Cadet1 cannot view Cadet2's leave request
    get_res = client.get(f"/leave/{leave2_id}", headers=cadet1_headers)
    assert get_res.status_code == 403

    # Leader of Squad 1 cannot review leave for Cadet in Squad 2
    review_res = client.post(
        f"/leave/{leave2_id}/review",
        json={"notes": "Attempted cross-squad review"},
        headers=leader1_headers,
    )
    assert review_res.status_code == 403


def test_juo_company_wide_leave_visibility_and_fail_closed(client, seed_data, db_session):
    """JUO sees all squads in assigned company, excludes other companies/units, fails closed."""
    unit1 = seed_data["unit"]
    cont1 = seed_data["contingent"]
    comp1 = seed_data["company"]
    squad1 = seed_data["squad1"]
    squad2 = seed_data["squad2"]
    cadet1 = seed_data["cadet1"]
    cadet2 = seed_data["cadet2"]

    # Company 2 inside Unit 1 + Squad B + Cadet B
    comp_b = Company(
        id=new_uuid(), unit_id=unit1.id, contingent_id=cont1.id, name="Company Bravo Leave"
    )
    db_session.add(comp_b)
    db_session.flush()
    squad_b = Squad(
        id=new_uuid(),
        unit_id=unit1.id,
        contingent_id=cont1.id,
        company_id=comp_b.id,
        name="Bravo Squad Leave",
    )
    db_session.add(squad_b)
    db_session.flush()
    cadet_b = User(
        id=new_uuid(),
        unit_id=unit1.id,
        contingent_id=cont1.id,
        email="cadet.compb.lv@cadence.ncc",
        password_hash=hash_password("Pass123!"),
        full_name="Cadet Bravo Leave",
        role=Role.CADET,
        is_active=True,
    )
    db_session.add(cadet_b)
    db_session.flush()
    db_session.add(
        CadetProfile(
            id=new_uuid(),
            unit_id=unit1.id,
            contingent_id=cont1.id,
            company_id=comp_b.id,
            squad_id=squad_b.id,
            user_id=cadet_b.id,
            cadet_no="CADET-LV-B1",
            rank=Rank.CADET,
        )
    )

    # Unit 2 + Leave in Unit 2
    unit2 = Unit(id=new_uuid(), name="2 PB BN NCC Leave", code="2PBBNLV")
    db_session.add(unit2)
    db_session.flush()
    cont2 = Contingent(id=new_uuid(), unit_id=unit2.id, name="Unit 2 Contingent")
    db_session.add(cont2)
    db_session.flush()
    comp2 = Company(id=new_uuid(), unit_id=unit2.id, contingent_id=cont2.id, name="Unit 2 Co")
    db_session.add(comp2)
    db_session.flush()
    squad_u2 = Squad(
        id=new_uuid(),
        unit_id=unit2.id,
        contingent_id=cont2.id,
        company_id=comp2.id,
        name="Unit 2 Sq",
    )
    db_session.add(squad_u2)
    db_session.flush()

    # Company-assigned JUO via active RoleAssignment (no CadetProfile) + unassigned JUO
    company_juo = User(
        id=new_uuid(),
        unit_id=unit1.id,
        contingent_id=cont1.id,
        email="company.juo.lv@cadence.ncc",
        password_hash=hash_password("Pass123!"),
        full_name="Company JUO",
        role=Role.JUO,
        is_active=True,
    )
    unassigned_juo = User(
        id=new_uuid(),
        unit_id=unit1.id,
        contingent_id=cont1.id,
        email="unassigned.juo.lv@cadence.ncc",
        password_hash=hash_password("Pass123!"),
        full_name="Unassigned JUO",
        role=Role.JUO,
        is_active=True,
    )
    db_session.add_all([company_juo, unassigned_juo])
    db_session.flush()
    db_session.add(
        RoleAssignment(
            id=new_uuid(),
            unit_id=unit1.id,
            contingent_id=cont1.id,
            user_id=company_juo.id,
            role=Role.JUO,
            scope_type=ScopeType.COMPANY,
            scope_id=comp1.id,
            is_active=True,
        )
    )

    today = datetime.now(timezone.utc).date()
    leave_s1 = LeaveRequest(
        id=new_uuid(),
        unit_id=unit1.id,
        contingent_id=cont1.id,
        company_id=comp1.id,
        squad_id=squad1.id,
        cadet_id=cadet1.cadet_profile.id,
        from_date=today,
        to_date=today + timedelta(days=1),
        reason="Alpha Squad 1 Leave",
        status=LeaveStatus.PENDING_JUO,
    )
    leave_s2 = LeaveRequest(
        id=new_uuid(),
        unit_id=unit1.id,
        contingent_id=cont1.id,
        company_id=comp1.id,
        squad_id=squad2.id,
        cadet_id=cadet2.cadet_profile.id,
        from_date=today,
        to_date=today + timedelta(days=1),
        reason="Alpha Squad 2 Leave",
        status=LeaveStatus.PENDING_JUO,
    )
    leave_comp_b = LeaveRequest(
        id=new_uuid(),
        unit_id=unit1.id,
        contingent_id=cont1.id,
        company_id=comp_b.id,
        squad_id=squad_b.id,
        cadet_id=cadet_b.id,
        from_date=today,
        to_date=today + timedelta(days=1),
        reason="Bravo Company Leave",
        status=LeaveStatus.PENDING_JUO,
    )
    leave_u2 = LeaveRequest(
        id=new_uuid(),
        unit_id=unit2.id,
        contingent_id=cont2.id,
        company_id=comp2.id,
        squad_id=squad_u2.id,
        cadet_id=new_uuid(),
        from_date=today,
        to_date=today + timedelta(days=1),
        reason="Unit 2 Leave",
        status=LeaveStatus.PENDING_JUO,
    )
    db_session.add_all([leave_s1, leave_s2, leave_comp_b, leave_u2])
    db_session.commit()

    juo_headers = auth_headers_for(company_juo)
    list_res = client.get("/leave", headers=juo_headers)
    assert list_res.status_code == 200
    visible_ids = {item["id"] for item in list_res.json()}
    assert leave_s1.id in visible_ids
    assert leave_s2.id in visible_ids
    assert leave_comp_b.id not in visible_ids
    assert leave_u2.id not in visible_ids

    # JUO still cannot approve leave (ANO/CO only)
    assert (
        client.post(f"/leave/{leave_s1.id}/approve", headers=juo_headers, json={}).status_code
        == 403
    )

    # Unassigned JUO fails closed
    assert client.get("/leave", headers=auth_headers_for(unassigned_juo)).status_code == 403


def test_leave_approval_syncs_exact_squad_sheet_never_other_squad(client, seed_data, db_session):
    """Leave approval syncs only cadet's exact squad sheet and never falls back to another squad."""
    ano = seed_data["ano"]
    unit = seed_data["unit"]
    contingent = seed_data["contingent"]
    company = seed_data["company"]
    squad1 = seed_data["squad1"]
    squad2 = seed_data["squad2"]
    cadet1 = seed_data["cadet1"]

    now = datetime.now(timezone.utc)
    parade_date = now + timedelta(days=2)

    # Overlapping parade already has a sheet for Squad 2 ONLY (no Squad 1 sheet yet)
    parade = Parade(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=contingent.id,
        company_id=company.id,
        title="Squad 2 Existing Sheet Parade",
        parade_date=parade_date.date(),
        scheduled_at=parade_date,
        created_by_id=ano.id,
    )
    db_session.add(parade)
    db_session.flush()
    sheet_squad2 = AttendanceSheet(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=contingent.id,
        company_id=company.id,
        parade_id=parade.id,
        squad_id=squad2.id,
        status=SheetStatus.DRAFT,
    )
    db_session.add(sheet_squad2)

    # Another company's overlapping parade in the same unit/contingent must NOT receive a sheet
    other_comp = Company(
        id=new_uuid(), unit_id=unit.id, contingent_id=contingent.id, name="Other Parade Co"
    )
    db_session.add(other_comp)
    db_session.flush()
    other_parade = Parade(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=contingent.id,
        company_id=other_comp.id,
        title="Other Company Parade",
        parade_date=parade_date.date(),
        scheduled_at=parade_date,
        created_by_id=ano.id,
    )
    db_session.add(other_parade)
    db_session.commit()

    # Cadet 1 (Squad 1) submits leave and ANO approves
    submit_res = client.post(
        "/leave",
        json={
            "start_date": (now + timedelta(days=1)).isoformat(),
            "end_date": (now + timedelta(days=3)).isoformat(),
            "reason": "NCC camp documentation duty",
        },
        headers=auth_headers_for(cadet1),
    )
    assert submit_res.status_code == 201
    leave_id = submit_res.json()["id"]

    approve_res = client.post(f"/leave/{leave_id}/approve", headers=auth_headers_for(ano))
    assert approve_res.status_code == 200

    # Squad 2's sheet must remain untouched
    assert (
        db_session.query(AttendanceRecord)
        .filter(AttendanceRecord.sheet_id == sheet_squad2.id)
        .count()
        == 0
    )

    # Cadet 1's LEAVE record must be on Squad 1's sheet for `parade`
    sheet_squad1 = (
        db_session.query(AttendanceSheet)
        .filter(
            AttendanceSheet.parade_id == parade.id,
            AttendanceSheet.squad_id == squad1.id,
        )
        .first()
    )
    assert sheet_squad1 is not None
    assert sheet_squad1.id != sheet_squad2.id
    assert sheet_squad1.company_id == squad1.company_id
    assert sheet_squad1.contingent_id == squad1.contingent_id

    synced_rec = (
        db_session.query(AttendanceRecord)
        .filter(
            AttendanceRecord.sheet_id == sheet_squad1.id,
            AttendanceRecord.cadet_id == cadet1.cadet_profile.id,
        )
        .first()
    )
    assert synced_rec is not None
    assert synced_rec.status == AttendanceStatus.LEAVE

    # Other company's parade must NOT get a sheet for Squad 1
    assert (
        db_session.query(AttendanceSheet)
        .filter(AttendanceSheet.parade_id == other_parade.id)
        .count()
        == 0
    )

    # Unresolvable cadet squad fails safely and rolls back without approving leave
    bad_leave = LeaveRequest(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=contingent.id,
        company_id=company.id,
        squad_id=new_uuid(),
        cadet_id=new_uuid(),
        from_date=parade_date.date(),
        to_date=parade_date.date(),
        reason="Invalid squad test",
        status=LeaveStatus.PENDING_ANO,
    )
    db_session.add(bad_leave)
    db_session.commit()

    bad_approve = client.post(f"/leave/{bad_leave.id}/approve", headers=auth_headers_for(ano))
    assert bad_approve.status_code == 404
    db_session.refresh(bad_leave)
    assert bad_leave.status == LeaveStatus.PENDING_ANO

    # Mismatched unit between cadet profile's squad and leave fails safely (409) and rolls back
    unit2 = Unit(id=new_uuid(), name="Unit 2 Sync Fail", code="2PBSYNC")
    db_session.add(unit2)
    db_session.flush()
    cont2 = Contingent(id=new_uuid(), unit_id=unit2.id, name="U2 Sync Cont")
    db_session.add(cont2)
    db_session.flush()
    comp2 = Company(id=new_uuid(), unit_id=unit2.id, contingent_id=cont2.id, name="U2 Sync Co")
    db_session.add(comp2)
    db_session.flush()
    sq2 = Squad(
        id=new_uuid(),
        unit_id=unit2.id,
        contingent_id=cont2.id,
        company_id=comp2.id,
        name="U2 Sync Sq",
    )
    db_session.add(sq2)
    db_session.flush()
    u2_cadet_user = User(
        id=new_uuid(),
        unit_id=unit2.id,
        contingent_id=cont2.id,
        email="u2.sync.cadet@cadence.ncc",
        password_hash=hash_password("Pass123!"),
        full_name="U2 Sync Cadet",
        role=Role.CADET,
        is_active=True,
    )
    db_session.add(u2_cadet_user)
    db_session.flush()
    u2_cp = CadetProfile(
        id=new_uuid(),
        unit_id=unit2.id,
        contingent_id=cont2.id,
        company_id=comp2.id,
        squad_id=sq2.id,
        user_id=u2_cadet_user.id,
        cadet_no="CADET-U2-SYNC",
        rank=Rank.CADET,
    )
    db_session.add(u2_cp)
    db_session.flush()

    mismatched_leave = LeaveRequest(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=contingent.id,
        company_id=company.id,
        squad_id=squad1.id,
        cadet_id=u2_cp.id,
        from_date=parade_date.date(),
        to_date=parade_date.date(),
        reason="Mismatched cadet unit test",
        status=LeaveStatus.PENDING_ANO,
    )
    db_session.add(mismatched_leave)
    db_session.commit()

    mismatch_approve = client.post(
        f"/leave/{mismatched_leave.id}/approve", headers=auth_headers_for(ano)
    )
    assert mismatch_approve.status_code == 409
    db_session.refresh(mismatched_leave)
    assert mismatched_leave.status == LeaveStatus.PENDING_ANO
