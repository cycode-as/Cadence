"""Integration tests for Attendance lifecycle and scope rules."""

from datetime import datetime, timezone

from database.base import new_uuid
from database.models import (
    AttendanceSheet,
    AttendanceStatus,
    AuditLog,
    Company,
    Contingent,
    Parade,
    SheetStatus,
    Squad,
)

from tests.conftest import auth_headers_for


def test_attendance_complete_lifecycle(client, seed_data, db_session):
    ano = seed_data["ano"]
    juo = seed_data["juo"]
    leader = seed_data["leader"]
    cadet1 = seed_data["cadet1"]
    ano_headers = auth_headers_for(ano)
    juo_headers = auth_headers_for(juo)
    leader_headers = auth_headers_for(leader)

    # 1. Create parade (ANO) -> DRAFT
    create_res = client.post(
        "/attendance/parades",
        json={
            "title": "Morning Drill Session",
            "date": datetime.now(timezone.utc).isoformat(),
            "squad_id": seed_data["squad1"].id,
        },
        headers=ano_headers,
    )
    assert create_res.status_code == 201
    parade_id = create_res.json()["id"]
    assert create_res.json()["status"] == SheetStatus.DRAFT.value

    # 2. Leader submits squad attendance -> SUBMITTED
    submit_res = client.post(
        f"/attendance/{parade_id}/submit",
        json={
            "squad_id": seed_data["squad1"].id,
            "records": [
                {
                    "cadet_id": cadet1.id,
                    "status": AttendanceStatus.PRESENT.value,
                    "remarks": "On time in proper kit",
                }
            ],
        },
        headers=leader_headers,
    )
    assert submit_res.status_code == 200
    assert submit_res.json()["status"] == SheetStatus.SUBMITTED.value
    assert len(submit_res.json()["records"]) == 1

    # 3. JUO reviews attendance -> JUO_REVIEWED
    review_res = client.post(
        f"/attendance/{parade_id}/review",
        json={"notes": "Reviewed and verified uniform turnout"},
        headers=juo_headers,
    )
    assert review_res.status_code == 200
    assert review_res.json()["status"] == SheetStatus.JUO_REVIEWED.value

    # 4. ANO approves attendance -> ANO_APPROVED
    approve_res = client.post(
        f"/attendance/{parade_id}/approve",
        json={"notes": "Approved for battalion records"},
        headers=ano_headers,
    )
    assert approve_res.status_code == 200
    assert approve_res.json()["status"] == SheetStatus.ANO_APPROVED.value

    # 5. Lock attendance -> LOCKED
    lock_res = client.post(
        f"/attendance/{parade_id}/lock",
        headers=ano_headers,
    )
    assert lock_res.status_code == 200
    assert lock_res.json()["status"] == SheetStatus.LOCKED.value

    # 6. Verify audit logs were created in the database for state transitions
    audits = db_session.query(AuditLog).filter(AuditLog.entity_id == str(parade_id)).all()
    actions = [a.action for a in audits]
    assert "ATTENDANCE_SESSION_CREATED" in actions
    assert "ATTENDANCE_SUBMITTED" in actions
    assert "ATTENDANCE_REVIEWED" in actions
    assert "ATTENDANCE_APPROVED" in actions
    assert "ATTENDANCE_LOCKED" in actions


def test_cadet_cannot_create_parade(client, seed_data):
    cadet1 = seed_data["cadet1"]
    cadet_headers = auth_headers_for(cadet1)

    response = client.post(
        "/attendance/parades",
        json={
            "title": "Unauthorized Cadet Drill",
            "date": datetime.now(timezone.utc).isoformat(),
        },
        headers=cadet_headers,
    )
    assert response.status_code == 403


def test_leader_cannot_submit_other_squad_cadet(client, seed_data):
    leader = seed_data["leader"]  # Assigned to squad1
    cadet2 = seed_data["cadet2"]  # Belongs to squad2
    leader_headers = auth_headers_for(leader)
    ano_headers = auth_headers_for(seed_data["ano"])

    create_res = client.post(
        "/attendance/parades",
        json={
            "title": "Squad 1 Parade",
            "date": datetime.now(timezone.utc).isoformat(),
            "squad_id": seed_data["squad1"].id,
        },
        headers=ano_headers,
    )
    parade_id = create_res.json()["id"]

    submit_res = client.post(
        f"/attendance/{parade_id}/submit",
        json={
            "squad_id": seed_data["squad1"].id,
            "records": [
                {
                    "cadet_id": cadet2.id,
                    "status": AttendanceStatus.PRESENT.value,
                }
            ],
        },
        headers=leader_headers,
    )
    assert submit_res.status_code == 403


def test_duplicate_cadet_attendance_rejected(client, seed_data):
    leader = seed_data["leader"]
    cadet1 = seed_data["cadet1"]
    leader_headers = auth_headers_for(leader)
    ano_headers = auth_headers_for(seed_data["ano"])

    create_res = client.post(
        "/attendance/parades",
        json={
            "title": "Morning Drill",
            "date": datetime.now(timezone.utc).isoformat(),
            "squad_id": seed_data["squad1"].id,
        },
        headers=ano_headers,
    )
    parade_id = create_res.json()["id"]

    # First submit
    client.post(
        f"/attendance/{parade_id}/submit",
        json={
            "squad_id": seed_data["squad1"].id,
            "records": [{"cadet_id": cadet1.id, "status": AttendanceStatus.PRESENT.value}],
        },
        headers=leader_headers,
    )

    # Duplicate submit for same cadet in same parade
    dup_res = client.post(
        f"/attendance/{parade_id}/submit",
        json={
            "squad_id": seed_data["squad1"].id,
            "records": [{"cadet_id": cadet1.id, "status": AttendanceStatus.ABSENT.value}],
        },
        headers=leader_headers,
    )
    assert dup_res.status_code == 400
    assert "Duplicate attendance record" in dup_res.json()["detail"]


def test_record_correction_with_mandatory_audit_reason(client, seed_data, db_session):
    ano = seed_data["ano"]
    leader = seed_data["leader"]
    cadet1 = seed_data["cadet1"]
    ano_headers = auth_headers_for(ano)
    leader_headers = auth_headers_for(leader)

    # Setup parade and submit
    parade = client.post(
        "/attendance/parades",
        json={"title": "Parade", "date": datetime.now(timezone.utc).isoformat()},
        headers=ano_headers,
    ).json()

    submit_res = client.post(
        f"/attendance/{parade['id']}/submit",
        json={
            "records": [{"cadet_id": cadet1.id, "status": AttendanceStatus.ABSENT.value}],
        },
        headers=leader_headers,
    )
    record_id = submit_res.json()["records"][0]["id"]

    # Correct record to LEAVE with mandatory reason
    correct_res = client.patch(
        f"/attendance/{parade['id']}/records/{record_id}",
        json={
            "status": AttendanceStatus.LEAVE.value,
            "reason": "Cadet had sanctioned medical leave with certificate",
            "remarks": "Medical certificate verified by ANO",
        },
        headers=ano_headers,
    )
    assert correct_res.status_code == 200
    assert correct_res.json()["status"] in (AttendanceStatus.LEAVE.value, "ON_LEAVE")

    # Verify audit trail captured the change
    audit = (
        db_session.query(AuditLog)
        .filter(
            AuditLog.entity_type == "AttendanceRecord",
            AuditLog.entity_id == str(record_id),
        )
        .first()
    )
    assert audit is not None
    assert audit.action == "ATTENDANCE_RECORD_CORRECTED"
    assert (audit.before_data or {}).get("status") == "ABSENT"
    assert (audit.after_data or {}).get("status") in ("ON_LEAVE", "LEAVE")
    assert "medical leave" in audit.reason


def test_cadet_sees_only_own_record(client, seed_data):
    ano_headers = auth_headers_for(seed_data["ano"])
    cadet1_headers = auth_headers_for(seed_data["cadet1"])

    parade = client.post(
        "/attendance/parades",
        json={"title": "Battalion Parade", "date": datetime.now(timezone.utc).isoformat()},
        headers=ano_headers,
    ).json()

    # Submit records for cadet1 and squad1 peer (leader) on the squad1 sheet
    submit_res = client.post(
        f"/attendance/{parade['id']}/submit",
        json={
            "squad_id": seed_data["squad1"].id,
            "records": [
                {"cadet_id": seed_data["cadet1"].id, "status": AttendanceStatus.PRESENT.value},
                {"cadet_id": seed_data["leader"].id, "status": AttendanceStatus.ABSENT.value},
            ],
        },
        headers=ano_headers,
    )
    assert submit_res.status_code == 200, submit_res.text

    # Cadet1 inspects parade detail
    detail = client.get(f"/attendance/parades/{parade['id']}", headers=cadet1_headers).json()
    assert len(detail["records"]) == 1
    assert detail["records"][0]["cadet_id"] == seed_data["cadet1"].id


def test_ano_cannot_create_parade_or_view_records_in_other_contingent(
    client, seed_data, db_session
):
    unit = seed_data["unit"]
    ano = seed_data["ano"]
    co = seed_data["co"]
    ano_headers = auth_headers_for(ano)
    co_headers = auth_headers_for(co)

    # Create a second contingent with its own company and squad inside the same unit
    cont2 = Contingent(id=new_uuid(), unit_id=unit.id, name="Contingent Beta")
    db_session.add(cont2)
    db_session.flush()
    comp2 = Company(
        id=new_uuid(), unit_id=unit.id, contingent_id=cont2.id, name="Company Beta"
    )
    db_session.add(comp2)
    db_session.flush()
    squad_beta = Squad(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=cont2.id,
        company_id=comp2.id,
        name="Beta Squad",
    )
    db_session.add(squad_beta)
    db_session.commit()

    # 1. ANO cannot create a parade in Contingent Beta's squad
    for endpoint in ("/attendance/parades", "/api/parades"):
        denied_create = client.post(
            endpoint,
            json={
                "title": "Cross Contingent Parade",
                "date": datetime.now(timezone.utc).isoformat(),
                "squad_id": squad_beta.id,
            },
            headers=ano_headers,
        )
        assert denied_create.status_code == 403

    # 2. CO retains unit-wide access to create parade in Contingent Beta
    co_create = client.post(
        "/attendance/parades",
        json={
            "title": "Beta Contingent Parade",
            "date": datetime.now(timezone.utc).isoformat(),
            "squad_id": squad_beta.id,
        },
        headers=co_headers,
    )
    assert co_create.status_code == 201
    beta_parade_id = co_create.json()["id"]

    # CO can retrieve Beta parade details
    co_detail = client.get(f"/attendance/parades/{beta_parade_id}", headers=co_headers)
    assert co_detail.status_code == 200

    # 3. ANO cannot retrieve Contingent Beta's parade or sheet records
    denied_detail = client.get(f"/attendance/parades/{beta_parade_id}", headers=ano_headers)
    assert denied_detail.status_code == 403

    beta_sheet = (
        db_session.query(AttendanceSheet)
        .filter(AttendanceSheet.parade_id == beta_parade_id)
        .first()
    )
    assert beta_sheet is not None
    denied_sheet = client.get(
        f"/api/attendance/sheets/{beta_sheet.id}", headers=ano_headers
    )
    assert denied_sheet.status_code == 403

    # 4. Inconsistent sheet contingent vs squad contingent is rejected (409)
    bad_parade = Parade(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=seed_data["contingent"].id,
        company_id=comp2.id,
        title="Mismatched Parade",
        parade_date=datetime.now(timezone.utc).date(),
        scheduled_at=datetime.now(timezone.utc),
        created_by_id=co.id,
    )
    db_session.add(bad_parade)
    db_session.flush()
    bad_sheet = AttendanceSheet(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=seed_data["contingent"].id,  # Mismatches squad_beta's cont2
        company_id=comp2.id,
        parade_id=bad_parade.id,
        squad_id=squad_beta.id,
        status=SheetStatus.DRAFT,
    )
    db_session.add(bad_sheet)
    db_session.commit()

    mismatch_res = client.get(f"/attendance/parades/{bad_parade.id}", headers=ano_headers)
    assert mismatch_res.status_code == 409
