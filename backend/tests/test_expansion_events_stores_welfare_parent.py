"""Comprehensive tests for Events, Service, Stores, Welfare/Discipline & Parent Portal."""

from __future__ import annotations

from datetime import date, timedelta

from database.base import new_uuid
from database.models import (
    CadetProfile,
    Company,
    Contingent,
    InventoryItem,
    Rank,
    Role,
    Squad,
    User,
)

from core.security import hash_password
from modules.org.service import get_bell_counts
from policy.permissions import check_scope
from tests.conftest import auth_headers_for


def _make_other_contingent(db_session, unit):
    cont2 = Contingent(id=new_uuid(), unit_id=unit.id, name="Contingent Delta")
    db_session.add(cont2)
    db_session.flush()
    comp2 = Company(id=new_uuid(), unit_id=unit.id, contingent_id=cont2.id, name="Delta Co")
    db_session.add(comp2)
    db_session.flush()
    sq2 = Squad(
        id=new_uuid(), unit_id=unit.id, contingent_id=cont2.id, company_id=comp2.id, name="Sq D1"
    )
    db_session.add(sq2)
    db_session.flush()
    ano2 = User(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=cont2.id,
        email="ano.delta@cadence.ncc",
        password_hash=hash_password("CadencePass123!"),
        full_name="ANO Delta",
        role=Role.ANO,
        is_active=True,
    )
    cadet_d = User(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=cont2.id,
        email="cadet.delta@cadence.ncc",
        password_hash=hash_password("CadencePass123!"),
        full_name="Cadet Delta",
        role=Role.CADET,
        is_active=True,
    )
    db_session.add_all([ano2, cadet_d])
    db_session.flush()
    cp_d = CadetProfile(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=cont2.id,
        company_id=comp2.id,
        squad_id=sq2.id,
        user_id=cadet_d.id,
        cadet_no="DELTA-01",
        rank=Rank.CADET,
    )
    db_session.add(cp_d)
    db_session.commit()
    return cont2, ano2, cadet_d, cp_d


def test_events_and_community_service_workflows(client, db_session, seed_data):
    co = seed_data["co"]
    ano = seed_data["ano"]
    juo = seed_data["juo"]
    cadet1 = seed_data["cadet1"]
    cadet2 = seed_data["cadet2"]
    cp1 = seed_data["profile_cadet1"]
    _, ano2, cadet_d, _ = _make_other_contingent(db_session, seed_data["unit"])

    # Empty pages render 200
    assert client.get("/events", headers=auth_headers_for(co)).status_code == 200
    assert client.get("/service", headers=auth_headers_for(cadet1)).status_code == 200

    # Event creation with capacity=1 -> second cadet gets 409
    ev_res = client.post(
        "/api/events",
        json={
            "title": "Annual Republic Parade Seminar",
            "event_type": "SEMINAR",
            "event_date": "2026-12-01",
            "location": "Main Auditorium",
            "capacity": 1,
        },
        headers=auth_headers_for(co),
    )
    assert ev_res.status_code == 201
    ev_id = ev_res.json()["id"]

    assert (
        client.post(
            f"/api/events/{ev_id}/register", headers=auth_headers_for(cadet1)
        ).status_code
        == 201
    )
    assert (
        client.post(
            f"/api/events/{ev_id}/register", headers=auth_headers_for(cadet2)
        ).status_code
        == 409
    )

    att_res = client.post(
        f"/api/events/{ev_id}/attendance",
        json={"cadet_id": cp1.id, "status": "ATTENDED"},
        headers=auth_headers_for(juo),
    )
    assert att_res.status_code == 200
    assert att_res.json()["status"] == "ATTENDED"

    # Service activity + log + verify
    svc_res = client.post(
        "/api/service",
        json={
            "title": "Blood Donation Drive",
            "activity_type": "BLOOD_DONATION",
            "activity_date": "2026-10-20",
            "location": "Civil Hospital",
            "default_hours": 5.0,
        },
        headers=auth_headers_for(ano),
    )
    assert svc_res.status_code == 201
    act_id = svc_res.json()["id"]

    # Cross-contingent cadet blocked
    assert (
        client.post(
            f"/api/service/{act_id}/log",
            json={"hours": 4.0},
            headers=auth_headers_for(cadet_d),
        ).status_code
        == 403
    )

    log_res = client.post(
        f"/api/service/{act_id}/log",
        json={"hours": 4.5, "remarks": "Donor desk"},
        headers=auth_headers_for(cadet1),
    )
    assert log_res.status_code == 201
    part_id = log_res.json()["id"]
    assert log_res.json()["verified"] is False

    # Cross-contingent ANO cannot verify
    assert (
        client.post(
            f"/api/service/participations/{part_id}/verify", headers=auth_headers_for(ano2)
        ).status_code
        == 403
    )

    ver_res = client.post(
        f"/api/service/participations/{part_id}/verify", headers=auth_headers_for(juo)
    )
    assert ver_res.status_code == 200
    assert ver_res.json()["verified"] is True

    svc_list = client.get("/api/service", headers=auth_headers_for(ano)).json()
    assert svc_list[0]["verified_hours"] == 4.5


def test_stores_inventory_atomic_stock_and_isolation(client, db_session, seed_data):
    ano = seed_data["ano"]
    cadet1 = seed_data["cadet1"]
    cp1 = seed_data["profile_cadet1"]
    _, ano2, _, cp_d = _make_other_contingent(db_session, seed_data["unit"])

    assert client.get("/stores", headers=auth_headers_for(ano)).status_code == 200

    item_res = client.post(
        "/api/stores/items",
        json={
            "item_name": "DMS Boots",
            "category": "FOOTWEAR",
            "size": "8",
            "total_qty": 3,
            "low_stock_threshold": 2,
        },
        headers=auth_headers_for(ano),
    )
    assert item_res.status_code == 201
    item_id = item_res.json()["id"]

    # Over-issue > available_qty -> 409
    assert (
        client.post(
            "/api/stores/issues",
            json={"item_id": item_id, "cadet_id": cp1.id, "quantity": 5},
            headers=auth_headers_for(ano),
        ).status_code
        == 409
    )

    # Issue 2 pairs -> available_qty becomes 1 (triggers low stock alert <= 2)
    iss_res = client.post(
        "/api/stores/issues",
        json={"item_id": item_id, "cadet_id": cp1.id, "quantity": 2},
        headers=auth_headers_for(ano),
    )
    assert iss_res.status_code == 201
    issue_id = iss_res.json()["id"]

    item_db = db_session.query(InventoryItem).filter(InventoryItem.id == item_id).first()
    assert item_db.available_qty == 1
    assert (
        len(client.get("/api/stores/items?low_stock=true", headers=auth_headers_for(ano)).json())
        == 1
    )

    # Cadet can view own issue ledger
    cadet_issues = client.get("/api/stores/issues", headers=auth_headers_for(cadet1)).json()
    assert len(cadet_issues) == 1

    # Return restores available_qty, double return rejected (409), cross-contingent ANO2 rejected
    assert (
        client.post(
            f"/api/stores/issues/{issue_id}/return",
            json={"status": "RETURNED"},
            headers=auth_headers_for(ano2),
        ).status_code
        == 403
    )
    ret_res = client.post(
        f"/api/stores/issues/{issue_id}/return",
        json={"status": "RETURNED"},
        headers=auth_headers_for(ano),
    )
    assert ret_res.status_code == 200
    assert ret_res.json()["status"] == "RETURNED"
    db_session.refresh(item_db)
    assert item_db.available_qty == 3

    assert (
        client.post(
            f"/api/stores/issues/{issue_id}/return",
            json={"status": "RETURNED"},
            headers=auth_headers_for(ano),
        ).status_code
        == 409
    )


def test_welfare_and_discipline_confidentiality(client, db_session, seed_data):
    ano = seed_data["ano"]
    juo = seed_data["juo"]
    leader = seed_data["leader"]
    cadet1 = seed_data["cadet1"]
    cadet2 = seed_data["cadet2"]
    cp1 = seed_data["profile_cadet1"]
    _, ano2, _, _ = _make_other_contingent(db_session, seed_data["unit"])

    assert client.get("/welfare", headers=auth_headers_for(cadet1)).status_code == 200
    assert client.get("/discipline", headers=auth_headers_for(cadet1)).status_code == 200

    # Cadet1 submits confidential welfare grievance
    w_res = client.post(
        "/api/welfare",
        json={
            "kind": "GRIEVANCE",
            "subject": "Private Medical Allowance Issue",
            "description": "Confidential reimbursement query.",
        },
        headers=auth_headers_for(cadet1),
    )
    assert w_res.status_code == 201
    req_id = w_res.json()["id"]

    # Peer cadet2 & squad leader CANNOT see cadet1's welfare request
    assert client.get("/api/welfare", headers=auth_headers_for(cadet2)).json() == []
    assert client.get("/api/welfare", headers=auth_headers_for(leader)).json() == []
    assert client.get("/api/welfare", headers=auth_headers_for(juo)).json() == []
    assert client.get("/api/welfare", headers=auth_headers_for(ano2)).json() == []

    # ANO2 cross-contingent cannot assign
    assert (
        client.post(
            f"/api/welfare/{req_id}/assign",
            json={"assigned_to_id": juo.id},
            headers=auth_headers_for(ano2),
        ).status_code
        == 403
    )

    # Own ANO assigns to JUO -> now JUO can see & resolve it
    asg = client.post(
        f"/api/welfare/{req_id}/assign",
        json={"assigned_to_id": juo.id},
        headers=auth_headers_for(ano),
    )
    assert asg.status_code == 200
    assert len(client.get("/api/welfare", headers=auth_headers_for(juo)).json()) == 1

    res = client.post(
        f"/api/welfare/{req_id}/resolve",
        json={"status": "RESOLVED", "resolution_notes": "Processed confidentially"},
        headers=auth_headers_for(juo),
    )
    assert res.status_code == 200
    assert res.json()["status"] == "RESOLVED"

    # Confidential Discipline: Leader and JUO blocked (403); peer cadet2 sees empty list
    d_res = client.post(
        "/api/discipline",
        json={
            "cadet_id": cp1.id,
            "record_type": "COUNSELLING",
            "incident_date": "2026-09-10",
            "description": "Uniform turnout counselling",
        },
        headers=auth_headers_for(ano),
    )
    assert d_res.status_code == 201

    assert client.get("/api/discipline", headers=auth_headers_for(leader)).status_code == 403
    assert client.get("/api/discipline", headers=auth_headers_for(juo)).status_code == 403
    assert client.get("/api/discipline", headers=auth_headers_for(cadet2)).json() == []
    assert len(client.get("/api/discipline", headers=auth_headers_for(cadet1)).json()) == 1


def test_parent_portal_privacy_adult_autonomy_and_isolation(client, db_session, seed_data):
    ano = seed_data["ano"]
    cadet1 = seed_data["cadet1"]
    cp1 = seed_data["profile_cadet1"]
    cp2 = seed_data["profile_cadet2"]
    _, ano2, _, cp_d = _make_other_contingent(db_session, seed_data["unit"])

    # ANO cannot link guardian for cross-contingent cadet (cp_d)
    assert (
        client.post(
            "/api/admin/guardians",
            json={
                "parent_name": "Illegal Link",
                "parent_email": "p.cross@cadence.ncc",
                "cadet_id": cp_d.id,
                "relationship_label": "GUARDIAN",
            },
            headers=auth_headers_for(ano),
        ).status_code
        == 403
    )

    # Provision guardian for adult cadet1 (DOB > 18 years ago)
    cp1.date_of_birth = date.today() - timedelta(days=365 * 20)
    db_session.commit()

    link_res = client.post(
        "/api/admin/guardians",
        json={
            "parent_name": "Rajesh Guardian",
            "parent_email": "rajesh.parent@cadence.ncc",
            "cadet_id": cp1.id,
            "relationship_label": "FATHER",
        },
        headers=auth_headers_for(ano),
    )
    assert link_res.status_code == 201
    link_data = link_res.json()
    assert link_data["temporary_password"]
    assert link_data["verified"] is True

    parent_user = (
        db_session.query(User).filter(User.id == link_data["parent_user_id"]).first()
    )
    assert parent_user.role == Role.PARENT
    assert parent_user.must_change_password is True

    # PARENT fails closed in permissions.check_scope & operational routes
    assert check_scope(parent_user, target_unit_id=seed_data["unit"].id) is False
    for blocked in ("/camps", "/discipline", "/welfare", "/stores", "/cadets", "/api/leave"):
        assert client.get(blocked, headers=auth_headers_for(parent_user)).status_code == 403

    # PARENT cannot create a leave request or notice (403)
    assert (
        client.post(
            "/api/leave",
            json={"from_date": "2026-12-10", "to_date": "2026-12-11", "reason": "Test leave"},
            headers=auth_headers_for(parent_user),
        ).status_code
        == 403
    )

    # First login enforces must_change_password=True; once changed, /parent opens
    assert client.get("/parent", headers=auth_headers_for(parent_user)).status_code == 403
    parent_user.must_change_password = False
    db_session.commit()

    # PARENT can open /parent and /parent/child/{cp1.id}, rejected for unlinked cp2
    assert client.get("/parent", headers=auth_headers_for(parent_user)).status_code == 200
    child_view = client.get(
        f"/api/parent/child/{cp1.id}", headers=auth_headers_for(parent_user)
    )
    assert child_view.status_code == 200
    sections = child_view.json()["sections"]
    assert sections["DISCIPLINE"]["level"] == "HIDDEN"
    assert sections["WELFARE"]["level"] == "HIDDEN"

    assert (
        client.get(
            f"/api/parent/child/{cp2.id}", headers=auth_headers_for(parent_user)
        ).status_code
        == 403
    )

    # Adult 18+ lock: PARENT trying to alter visibility gets 403; cadet controls via /me/privacy
    assert (
        client.post(
            f"/api/visibility/{cp1.id}",
            json={"section": "ATTENDANCE", "level": "HIDDEN"},
            headers=auth_headers_for(parent_user),
        ).status_code
        == 403
    )
    assert client.get("/me/privacy", headers=auth_headers_for(cadet1)).status_code == 200
    cadet_vis = client.post(
        f"/api/visibility/{cp1.id}",
        json={"section": "ATTENDANCE", "level": "FULL"},
        headers=auth_headers_for(cadet1),
    )
    assert cadet_vis.status_code == 200
    att_row = next(s for s in cadet_vis.json()["sections"] if s["section"] == "ATTENDANCE")
    assert att_row["effective_level"] == "FULL"

    # Request consent -> bell count increments for PARENT -> respond clears pending action
    creq = client.post(
        "/api/parent/consents/request",
        json={"cadet_id": cp1.id, "consent_type": "TRAVEL", "title": "Republic Day Camp Travel"},
        headers=auth_headers_for(ano),
    )
    assert creq.status_code == 201
    consent_id = creq.json()["consents"][0]["id"]
    assert get_bell_counts(db_session, parent_user)["pending_actions"] == 1

    assert (
        client.get("/parent/notifications", headers=auth_headers_for(parent_user)).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/parent/consents/{consent_id}/respond",
            json={"decision": "APPROVED"},
            headers=auth_headers_for(parent_user),
        ).status_code
        == 200
    )
    assert get_bell_counts(db_session, parent_user)["pending_actions"] == 0


def test_websocket_parent_isolation_and_cadet_connect(client, db_session, seed_data):
    from realtime.websocket import manager

    unit = seed_data["unit"]
    cadet1 = seed_data["cadet1"]
    cp1 = seed_data["profile_cadet1"]
    parent_u = User(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=cp1.contingent_id,
        email="parent.ws@cadence.ncc",
        password_hash=hash_password("CadencePass123!"),
        full_name="Parent WS",
        role=Role.PARENT,
        is_active=True,
    )
    db_session.add(parent_u)
    db_session.commit()

    p_token = auth_headers_for(parent_u)["Authorization"].split(" ")[1]
    with client.websocket_connect(f"/ws?token={p_token}") as p_ws:
        p_ws.send_text("ping")
        assert p_ws.receive_text() == "pong"
        assert f"user_{parent_u.id}" in manager.rooms
        assert len(manager.rooms.get(f"unit_{unit.id}", set())) == 0
        assert len(manager.rooms.get(f"contingent_{cp1.contingent_id}", set())) == 0
        p_ws.send_text(
            f'{{"type": "presence.join", "entity": "squad", "entity_id": "{cp1.squad_id}"}}'
        )
        err_msg = p_ws.receive_text()
        assert "Forbidden" in err_msg

    c_token = auth_headers_for(cadet1)["Authorization"].split(" ")[1]
    with client.websocket_connect(f"/ws?token={c_token}") as c_ws:
        c_ws.send_text("ping")
        assert c_ws.receive_text() == "pong"
        assert len(manager.rooms.get(f"unit_{unit.id}", set())) == 1
        assert len(manager.rooms.get(f"squad_{cp1.squad_id}", set())) == 1
