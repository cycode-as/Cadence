"""Comprehensive tests for Camps & Training, Academics & Exams, Recognition, and Twin."""

from __future__ import annotations

from datetime import date, timedelta

from database.base import new_uuid
from database.models import (
    AuditLog,
    CadetProfile,
    Company,
    Contingent,
    GuardianLink,
    Rank,
    RankHistory,
    Role,
    Squad,
    User,
)

from core.security import hash_password
from tests.conftest import auth_headers_for


def _make_other_contingent(db_session, unit):
    cont2 = Contingent(id=new_uuid(), unit_id=unit.id, name="Contingent Bravo")
    db_session.add(cont2)
    db_session.flush()
    comp2 = Company(id=new_uuid(), unit_id=unit.id, contingent_id=cont2.id, name="Bravo Co")
    db_session.add(comp2)
    db_session.flush()
    sq2 = Squad(
        id=new_uuid(), unit_id=unit.id, contingent_id=cont2.id, company_id=comp2.id, name="Sq B1"
    )
    db_session.add(sq2)
    db_session.flush()
    ano2 = User(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=cont2.id,
        email="ano.bravo@cadence.ncc",
        password_hash=hash_password("CadencePass123!"),
        full_name="ANO Bravo",
        role=Role.ANO,
        is_active=True,
    )
    cadet_b_user = User(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=cont2.id,
        email="cadet.bravo@cadence.ncc",
        password_hash=hash_password("CadencePass123!"),
        full_name="Cadet Bravo",
        role=Role.CADET,
        is_active=True,
    )
    db_session.add_all([ano2, cadet_b_user])
    db_session.flush()
    cp_b = CadetProfile(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=cont2.id,
        company_id=comp2.id,
        squad_id=sq2.id,
        user_id=cadet_b_user.id,
        cadet_no="BRAVO-01",
        rank=Rank.CADET,
    )
    db_session.add(cp_b)
    db_session.commit()
    return cont2, ano2, cadet_b_user, cp_b


def _csrf_cookie_headers(client, user: User) -> dict[str, str]:
    r = client.get("/login", headers={"Accept": "text/html"})
    csrf = r.cookies.get("csrf_token") or client.cookies.get("csrf_token") or ""
    h = auth_headers_for(user)
    h["X-CSRF-Token"] = csrf
    return h


def test_empty_expansion_pages_render_cleanly(client, seed_data):
    co = seed_data["co"]
    cadet1 = seed_data["cadet1"]
    cp1 = seed_data["profile_cadet1"]

    for path in (
        "/camps",
        "/training",
        "/academics",
        "/exams",
        "/certificates",
        "/achievements",
        "/promotions",
    ):
        resp_co = client.get(path, headers=auth_headers_for(co))
        assert resp_co.status_code == 200, f"CO failed {path}: {resp_co.status_code}"
        resp_c = client.get(path, headers=auth_headers_for(cadet1))
        if path == "/promotions":
            assert resp_c.status_code == 200
        else:
            assert resp_c.status_code == 200, f"Cadet failed {path}"

    acad_detail = client.get(f"/cadets/{cp1.id}/academics", headers=auth_headers_for(cadet1))
    assert acad_detail.status_code == 200


def test_camps_and_training_workflows_and_scope_isolation(client, db_session, seed_data):
    unit = seed_data["unit"]
    co = seed_data["co"]
    ano = seed_data["ano"]
    leader = seed_data["leader"]
    cadet1 = seed_data["cadet1"]
    cp1 = seed_data["profile_cadet1"]
    cp2 = seed_data["profile_cadet2"]
    cont2, ano2, cadet_b, cp_b = _make_other_contingent(db_session, unit)

    # Create unit-wide camp by CO
    camp_res = client.post(
        "/api/camps",
        json={
            "title": "CATC Autumn Camp",
            "camp_type": "CATC",
            "location": "Ropar Academy",
            "start_date": "2026-11-01",
            "end_date": "2026-11-10",
            "capacity": 40,
            "description": "Combined Annual Training Camp",
        },
        headers=auth_headers_for(co),
    )
    assert camp_res.status_code == 201
    camp_id = camp_res.json()["id"]

    # ANO2 tries to create camp explicitly targeting contingent1 -> 403
    bad_camp = client.post(
        "/api/camps",
        json={
            "title": "Illegal Camp",
            "camp_type": "ATC",
            "location": "Elsewhere",
            "start_date": "2026-12-01",
            "end_date": "2026-12-05",
            "capacity": 10,
            "contingent_id": seed_data["contingent"].id,
        },
        headers=auth_headers_for(ano2),
    )
    assert bad_camp.status_code == 403

    # Make cadet1 a minor (<18) with verified guardian -> camp apply triggers PENDING_CONSENT
    cp1.date_of_birth = date.today() - timedelta(days=365 * 16)
    parent_u = User(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=cp1.contingent_id,
        email="parent.minor@cadence.ncc",
        password_hash=hash_password("CadencePass123!"),
        full_name="Parent Minor",
        role=Role.PARENT,
        is_active=True,
    )
    db_session.add(parent_u)
    db_session.flush()
    db_session.add(
        GuardianLink(
            id=new_uuid(),
            unit_id=unit.id,
            contingent_id=cp1.contingent_id,
            parent_user_id=parent_u.id,
            cadet_id=cp1.id,
            relationship_label="FATHER",
            verified=True,
            linked_by_id=ano.id,
        )
    )
    db_session.commit()

    apply_res = client.post(
        f"/api/camps/{camp_id}/apply",
        json={"notes": "Ready for CATC"},
        headers=auth_headers_for(cadet1),
    )
    assert apply_res.status_code == 201
    app_data = apply_res.json()
    assert app_data["status"] == "PENDING_CONSENT"
    assert app_data["consent_id"] is not None

    # Guardian approves consent -> CampApplication automatically unlocks to APPLIED
    consent_resp = client.post(
        f"/api/parent/consents/{app_data['consent_id']}/respond",
        json={"decision": "APPROVED", "response_notes": "Permitted"},
        headers=auth_headers_for(parent_u),
    )
    assert consent_resp.status_code == 200
    assert consent_resp.json()["status"] == "APPROVED"

    detail_res = client.get(f"/camps/{camp_id}", headers=auth_headers_for(ano))
    assert detail_res.status_code == 200
    assert "APPLIED" in detail_res.text

    # Leader cannot nominate -> 403; ANO cannot nominate cross-contingent cadet -> 403
    bad_nom = client.post(
        f"/api/camps/{camp_id}/nominate",
        json={"cadet_id": cp2.id},
        headers=auth_headers_for(leader),
    )
    assert bad_nom.status_code == 403
    assert (
        client.post(
            f"/api/camps/{camp_id}/nominate",
            json={"cadet_id": cp_b.id},
            headers=auth_headers_for(ano),
        ).status_code
        == 403
    )

    # ANO approves cadet1 application -> ATTENDED; cross-contingent ANO2 gets 403
    bad_dec = client.post(
        f"/api/camps/applications/{app_data['id']}/decide",
        json={"status": "APPROVED"},
        headers=auth_headers_for(ano2),
    )
    assert bad_dec.status_code == 403

    dec_res = client.post(
        f"/api/camps/applications/{app_data['id']}/decide",
        json={"status": "APPROVED", "notes": "Top performer"},
        headers=auth_headers_for(ano),
    )
    assert dec_res.status_code == 200
    assert dec_res.json()["status"] == "APPROVED"

    att_camp = client.post(
        f"/api/camps/applications/{app_data['id']}/decide",
        json={"status": "ATTENDED"},
        headers=auth_headers_for(ano),
    )
    assert att_camp.status_code == 200
    assert att_camp.json()["status"] == "ATTENDED"

    # Training session & participation
    tr_res = client.post(
        "/api/training/sessions",
        json={
            "title": "0.22 Rifle Firing Practice",
            "category": "WEAPON",
            "session_date": "2026-10-15",
            "instructor_name": "Subedar Major",
            "location": "Range 1",
        },
        headers=auth_headers_for(ano),
    )
    assert tr_res.status_code == 201
    sess_id = tr_res.json()["id"]

    part_res = client.post(
        f"/api/training/sessions/{sess_id}/participation",
        json={
            "cadet_id": cp1.id,
            "attended": True,
            "assessment_score": 88.5,
            "remarks": "Consistent grouping",
        },
        headers=auth_headers_for(leader),
    )
    assert part_res.status_code == 201
    assert part_res.json()["assessment_score"] == 88.5

    # Cross-contingent training write rejected
    bad_part = client.post(
        f"/api/training/sessions/{sess_id}/participation",
        json={"cadet_id": cp_b.id, "attended": True, "assessment_score": 70},
        headers=auth_headers_for(ano),
    )
    assert bad_part.status_code == 403


def test_academics_exams_certificates_and_csrf_cookie_write(client, db_session, seed_data):
    ano = seed_data["ano"]
    cadet1 = seed_data["cadet1"]
    cp1 = seed_data["profile_cadet1"]
    _, ano2, cadet_b, cp_b = _make_other_contingent(db_session, seed_data["unit"])

    # CSRF check: cookie-authenticated browser POST without X-CSRF-Token must return 403
    csrf_headers = _csrf_cookie_headers(client, ano)
    ano_token = csrf_headers["Authorization"].split(" ")[1]
    client.cookies.set("access_token", ano_token)
    bad_csrf = client.post(
        "/api/academics",
        json={
            "cadet_id": cp1.id,
            "semester": "1",
            "academic_year": "2025-26",
            "cgpa": 8.4,
            "backlogs": 0,
        },
    )
    assert bad_csrf.status_code == 403

    # Valid CSRF header with cookie succeeds
    ok_acad = client.post(
        "/api/academics",
        json={
            "cadet_id": cp1.id,
            "semester": "1",
            "academic_year": "2025-26",
            "cgpa": 8.6,
            "attendance_pct": 85.0,
            "backlogs": 0,
        },
        headers={"X-CSRF-Token": csrf_headers["X-CSRF-Token"]},
    )
    assert ok_acad.status_code == 201
    assert ok_acad.json()["cgpa"] == 8.6
    client.cookies.clear()

    # Exam registration + duplicate 409
    reg_res = client.post(
        "/api/exams/register",
        json={"exam_level": "B", "exam_year": 2026},
        headers=auth_headers_for(cadet1),
    )
    assert reg_res.status_code == 201
    dup_reg = client.post(
        "/api/exams/register",
        json={"exam_level": "B", "exam_year": 2026},
        headers=auth_headers_for(cadet1),
    )
    assert dup_reg.status_code == 409

    # Cross-contingent ANO cannot record exam result for cp1
    bad_exam = client.post(
        "/api/exams/results",
        json={"cadet_id": cp1.id, "exam_level": "B", "exam_year": 2026, "marks": 82},
        headers=auth_headers_for(ano2),
    )
    assert bad_exam.status_code == 403

    # Own ANO records passing result -> auto issues Certificate
    ok_exam = client.post(
        "/api/exams/results",
        json={"cadet_id": cp1.id, "exam_level": "B", "exam_year": 2026, "marks": 82},
        headers=auth_headers_for(ano),
    )
    assert ok_exam.status_code == 201
    res_json = ok_exam.json()
    assert res_json["passed"] is True
    cert_id = res_json["certificate_id"]
    assert cert_id

    cert_page = client.get(f"/certificates/{cert_id}", headers=auth_headers_for(cadet1))
    assert cert_page.status_code == 200
    assert "NCC &#39;B&#39; Certificate" in cert_page.text or "Certificate" in cert_page.text

    # Cadet from another contingent cannot view cp1 certificate or academics
    assert (
        client.get(f"/certificates/{cert_id}", headers=auth_headers_for(cadet_b)).status_code
        == 403
    )
    assert (
        client.get(f"/cadets/{cp1.id}/academics", headers=auth_headers_for(cadet_b)).status_code
        == 403
    )


def test_achievements_promotions_rank_sync_and_digital_twin(client, db_session, seed_data):
    co = seed_data["co"]
    ano = seed_data["ano"]
    leader = seed_data["leader"]
    cadet1 = seed_data["cadet1"]
    cp1 = seed_data["profile_cadet1"]
    _, ano2, _, cp_b = _make_other_contingent(db_session, seed_data["unit"])

    # Record achievement
    ach_res = client.post(
        "/api/achievements",
        json={
            "cadet_id": cp1.id,
            "title": "Best Drill Cadet",
            "category": "DRILL",
            "level": "UNIT",
            "awarded_date": "2026-08-15",
            "issuer": "Commanding Officer",
        },
        headers=auth_headers_for(ano),
    )
    assert ach_res.status_code == 201

    # Cadet cannot propose promotion (403)
    assert (
        client.post(
            "/api/promotions",
            json={"cadet_id": cp1.id, "to_rank": "LCPL", "reason": "Self request"},
            headers=auth_headers_for(cadet1),
        ).status_code
        == 403
    )

    # Demotion/equal rank proposal rejected (422)
    assert (
        client.post(
            "/api/promotions",
            json={"cadet_id": cp1.id, "to_rank": "CADET", "reason": "Same rank"},
            headers=auth_headers_for(leader),
        ).status_code
        == 422
    )

    # Valid proposal by Leader for squad cadet -> duplicate 409
    prop_res = client.post(
        "/api/promotions",
        json={"cadet_id": cp1.id, "to_rank": "CPL", "reason": "Exemplary parade command"},
        headers=auth_headers_for(leader),
    )
    assert prop_res.status_code == 201
    prop_id = prop_res.json()["id"]

    assert (
        client.post(
            "/api/promotions",
            json={"cadet_id": cp1.id, "to_rank": "CPL", "reason": "Duplicate"},
            headers=auth_headers_for(leader),
        ).status_code
        == 409
    )

    # Cross-contingent ANO cannot approve
    assert (
        client.post(
            f"/api/promotions/{prop_id}/decide",
            json={"decision": "APPROVED"},
            headers=auth_headers_for(ano2),
        ).status_code
        == 403
    )

    # Own contingent ANO approves -> syncs CadetProfile.rank + RankHistory + AuditLog
    dec = client.post(
        f"/api/promotions/{prop_id}/decide",
        json={"decision": "APPROVED", "decision_notes": "Confirmed"},
        headers=auth_headers_for(ano),
    )
    assert dec.status_code == 200
    assert dec.json()["status"] == "APPROVED"

    db_session.refresh(cp1)
    assert cp1.rank == Rank.CPL
    rh = (
        db_session.query(RankHistory)
        .filter(RankHistory.cadet_id == cp1.id, RankHistory.to_rank == Rank.CPL)
        .first()
    )
    assert rh is not None
    audit = (
        db_session.query(AuditLog)
        .filter(AuditLog.entity_id == prop_id, AuditLog.action == "PROMOTION_APPROVED")
        .first()
    )
    assert audit is not None

    # Digital Twin checks Achievement, Promotion, and hides Confidential data from Leader
    client.post(
        "/api/discipline",
        json={
            "cadet_id": cp1.id,
            "record_type": "WARNING",
            "incident_date": "2026-09-01",
            "description": "Late turnout warning secret",
        },
        headers=auth_headers_for(co),
    )

    twin_self = client.get(f"/cadets/{cp1.id}", headers=auth_headers_for(cadet1))
    assert twin_self.status_code == 200
    assert "Best Drill Cadet" in twin_self.text
    assert "Confidential Discipline" in twin_self.text

    twin_leader = client.get(f"/cadets/{cp1.id}", headers=auth_headers_for(leader))
    assert twin_leader.status_code == 200
    assert "Best Drill Cadet" in twin_leader.text
    assert "Confidential Discipline" not in twin_leader.text
    assert "Late turnout warning secret" not in twin_leader.text
