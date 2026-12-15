"""Tests for CO/ANO scoped user account provisioning and UI integration."""

from __future__ import annotations

import re

import pyotp
import pytest
from database.base import new_uuid
from database.models import (
    AuditLog,
    CadetProfile,
    Company,
    Contingent,
    Role,
    RoleAssignment,
    ScopeType,
    Squad,
    Unit,
    User,
)

from core.security import verify_password
from tests.conftest import auth_headers_for


def _create_second_contingent(db_session, unit: Unit) -> dict[str, object]:
    cont2 = Contingent(id=new_uuid(), unit_id=unit.id, name="Contingent Beta")
    db_session.add(cont2)
    db_session.flush()
    comp2 = Company(
        id=new_uuid(), unit_id=unit.id, contingent_id=cont2.id, name="Company Beta"
    )
    db_session.add(comp2)
    db_session.flush()
    sq2 = Squad(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=cont2.id,
        company_id=comp2.id,
        name="Charlie Squad",
    )
    db_session.add(sq2)
    db_session.commit()
    return {"contingent": cont2, "company": comp2, "squad": sq2}


def _create_other_unit_hierarchy(db_session) -> dict[str, object]:
    unit2 = Unit(id=new_uuid(), name="2 PB BN NCC", code="2PBBN")
    db_session.add(unit2)
    db_session.flush()
    cont = Contingent(id=new_uuid(), unit_id=unit2.id, name="Other Contingent")
    db_session.add(cont)
    db_session.flush()
    comp = Company(
        id=new_uuid(), unit_id=unit2.id, contingent_id=cont.id, name="Other Company"
    )
    db_session.add(comp)
    db_session.flush()
    sq = Squad(
        id=new_uuid(),
        unit_id=unit2.id,
        contingent_id=cont.id,
        company_id=comp.id,
        name="Other Squad",
    )
    db_session.add(sq)
    db_session.commit()
    return {"unit": unit2, "contingent": cont, "company": comp, "squad": sq}


def test_co_can_provision_all_scoped_roles_with_temp_passwords_and_audit(
    client, seed_data, db_session
):
    co = seed_data["co"]
    contingent = seed_data["contingent"]
    company = seed_data["company"]
    squad1 = seed_data["squad1"]
    co_headers = auth_headers_for(co)

    cases = [
        ("ANO", {"contingent_id": contingent.id}, ScopeType.CONTINGENT, contingent.id, False),
        ("JUO", {"company_id": company.id}, ScopeType.COMPANY, company.id, False),
        (
            "CADET_LEADER",
            {"squad_id": squad1.id, "cadet_no": "NCC-2026-LDR1"},
            ScopeType.SQUAD,
            squad1.id,
            True,
        ),
        (
            "CADET",
            {"squad_id": squad1.id, "cadet_no": "NCC-2026-CDT9"},
            ScopeType.SQUAD,
            squad1.id,
            True,
        ),
    ]

    for role_name, scope_payload, exp_scope_type, exp_scope_id, expects_profile in cases:
        email = f"prov.{role_name.lower()}@unit.org"
        res = client.post(
            "/api/users",
            json={
                "full_name": f"Provisioned {role_name}",
                "email": f"  {email.upper()}  ",
                "role": role_name,
                **scope_payload,
            },
            headers=co_headers,
        )
        assert res.status_code == 201, res.text
        data = res.json()
        temp_pw = data["temporary_password"]
        assert len(temp_pw) >= 12
        assert data["user"]["email"] == email
        assert data["user"]["role"] == role_name
        assert data["user"]["scope_type"] == exp_scope_type.value
        assert data["user"]["scope_id"] == exp_scope_id
        assert data["user"]["must_change_password"] is True
        assert data["user"]["mfa_enabled"] is False

        db_user = db_session.query(User).filter(User.email == email).first()
        assert db_user is not None
        assert db_user.password_hash.startswith("$argon2id$")
        assert temp_pw not in db_user.password_hash
        assert verify_password(temp_pw, db_user.password_hash) is True
        assert db_user.must_change_password is True

        ra = (
            db_session.query(RoleAssignment)
            .filter(RoleAssignment.user_id == db_user.id, RoleAssignment.is_active.is_(True))
            .first()
        )
        assert ra is not None
        assert ra.role == Role(role_name)
        assert ra.scope_type == exp_scope_type
        assert ra.scope_id == exp_scope_id

        cp = db_session.query(CadetProfile).filter(CadetProfile.user_id == db_user.id).first()
        if expects_profile:
            assert cp is not None
            assert cp.squad_id == exp_scope_id
        else:
            assert cp is None

        audit = (
            db_session.query(AuditLog)
            .filter(
                AuditLog.entity_id == db_user.id,
                AuditLog.action == "USER_ACCOUNT_CREATED",
            )
            .first()
        )
        assert audit is not None
        assert temp_pw not in str(audit.after_data)

        # Provisioned user logs in with temp password (officers must enroll MFA first)
        login_res = client.post(
            "/auth/login",
            json={"email": email, "password": temp_pw},
        )
        if role_name == "ANO":
            assert login_res.status_code == 403
            assert "MFA" in login_res.json()["detail"]
        else:
            assert login_res.status_code == 200
            assert login_res.json()["user"]["must_change_password"] is True

    # Provisioned JUO must change temporary password before reaching /dashboard/juo
    juo_user = db_session.query(User).filter(User.email == "prov.juo@unit.org").first()
    juo_blocked = client.get(
        "/dashboard/juo",
        headers={**auth_headers_for(juo_user), "Accept": "text/html"},
        follow_redirects=False,
    )
    assert juo_blocked.status_code == 403

    juo_cookie = auth_headers_for(juo_user)["Authorization"].split(" ", 1)[1]
    juo_browser_blocked = client.get(
        "/dashboard/juo",
        headers={"Accept": "text/html", "Cookie": f"access_token={juo_cookie}"},
        follow_redirects=False,
    )
    assert juo_browser_blocked.status_code == 303
    assert juo_browser_blocked.headers["location"] == "/change-password"

    # After completing password change, JUO (without CadetProfile) reaches /dashboard/juo
    juo_user.must_change_password = False
    db_session.commit()
    juo_dash = client.get(
        "/dashboard/juo",
        headers={**auth_headers_for(juo_user), "Accept": "text/html"},
    )
    assert juo_dash.status_code == 200
    assert company.name in juo_dash.text


def test_ano_provisioning_respects_policy_and_contingent_scope(client, seed_data, db_session):
    ano = seed_data["ano"]
    company = seed_data["company"]
    squad1 = seed_data["squad1"]
    other_cont = _create_second_contingent(db_session, seed_data["unit"])
    ano_headers = auth_headers_for(ano)

    # ANO can create JUO, CADET_LEADER, CADET inside own contingent
    ok_juo = client.post(
        "/api/users",
        json={
            "full_name": "Company JUO",
            "email": "ano.juo@unit.org",
            "role": "JUO",
            "company_id": company.id,
        },
        headers=ano_headers,
    )
    assert ok_juo.status_code == 201

    ok_ldr = client.post(
        "/api/users",
        json={
            "full_name": "Squad Leader",
            "email": "ano.leader@unit.org",
            "role": "CADET_LEADER",
            "squad_id": squad1.id,
        },
        headers=ano_headers,
    )
    assert ok_ldr.status_code == 201

    ok_cdt = client.post(
        "/api/users",
        json={
            "full_name": "Squad Cadet",
            "email": "ano.cadet@unit.org",
            "role": "CADET",
            "squad_id": squad1.id,
        },
        headers=ano_headers,
    )
    assert ok_cdt.status_code == 201

    # ANO cannot create ANO or CO (privilege escalation)
    for forbidden_role, extra in [
        ("ANO", {"contingent_id": seed_data["contingent"].id}),
        ("CO", {"contingent_id": seed_data["contingent"].id}),
    ]:
        esc = client.post(
            "/api/users",
            json={
                "full_name": "Escalated User",
                "email": f"esc.{forbidden_role.lower()}@unit.org",
                "role": forbidden_role,
                **extra,
            },
            headers=ano_headers,
        )
        assert esc.status_code == 403

    # ANO cannot create JUO/CADET in another contingent of the same unit
    cross_juo = client.post(
        "/api/users",
        json={
            "full_name": "Beta JUO",
            "email": "beta.juo@unit.org",
            "role": "JUO",
            "company_id": other_cont["company"].id,
        },
        headers=ano_headers,
    )
    assert cross_juo.status_code == 403

    cross_cdt = client.post(
        "/api/users",
        json={
            "full_name": "Beta Cadet",
            "email": "beta.cadet@unit.org",
            "role": "CADET",
            "squad_id": other_cont["squad"].id,
        },
        headers=ano_headers,
    )
    assert cross_cdt.status_code == 403


def test_unauthorized_roles_and_cross_unit_creation_rejected(client, seed_data, db_session):
    other = _create_other_unit_hierarchy(db_session)
    co = seed_data["co"]
    squad1 = seed_data["squad1"]

    # CO cannot create another CO via provisioning endpoint
    co_headers = auth_headers_for(co)
    co_esc = client.post(
        "/api/users",
        json={
            "full_name": "Second CO",
            "email": "co2@unit.org",
            "role": "CO",
            "contingent_id": seed_data["contingent"].id,
        },
        headers=co_headers,
    )
    assert co_esc.status_code == 403

    # CO cannot create accounts in another unit
    for role_name, scope_body in [
        ("ANO", {"contingent_id": other["contingent"].id}),
        ("JUO", {"company_id": other["company"].id}),
        ("CADET_LEADER", {"squad_id": other["squad"].id}),
        ("CADET", {"squad_id": other["squad"].id}),
    ]:
        cross_unit = client.post(
            "/api/users",
            json={
                "full_name": "Cross Unit",
                "email": f"cross.{role_name.lower()}@unit.org",
                "role": role_name,
                **scope_body,
            },
            headers=co_headers,
        )
        assert cross_unit.status_code == 403

    # JUO, CADET_LEADER, CADET cannot access /api/users or /admin/users
    for key in ["juo", "leader", "cadet1"]:
        u_headers = auth_headers_for(seed_data[key])
        post_res = client.post(
            "/api/users",
            json={
                "full_name": "Unauthorized",
                "email": f"unauth.{key}@unit.org",
                "role": "CADET",
                "squad_id": squad1.id,
            },
            headers=u_headers,
        )
        assert post_res.status_code == 403
        assert client.get("/api/users", headers=u_headers).status_code == 403
        assert (
            client.get("/admin/users", headers={**u_headers, "Accept": "text/html"}).status_code
            == 403
        )

    # Unauthenticated access rejected
    assert client.get("/api/users").status_code == 401
    assert client.post("/api/users", json={}).status_code == 401
    anon_page = client.get("/admin/users", headers={"Accept": "text/html"}, follow_redirects=False)
    assert anon_page.status_code == 302
    assert anon_page.headers["location"].startswith("/login")


def test_validation_duplicate_email_and_atomic_rollback(
    client, seed_data, db_session, monkeypatch
):
    co = seed_data["co"]
    co_headers = auth_headers_for(co)
    cont_id = seed_data["contingent"].id
    comp_id = seed_data["company"].id
    sq_id = seed_data["squad1"].id

    # Missing/mismatched scopes fail validation
    assert (
        client.post(
            "/api/users",
            json={"full_name": "No Cont", "email": "nocont@unit.org", "role": "ANO"},
            headers=co_headers,
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/users",
            json={
                "full_name": "ANO With Comp",
                "email": "anocomp@unit.org",
                "role": "ANO",
                "contingent_id": cont_id,
                "company_id": comp_id,
            },
            headers=co_headers,
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/users",
            json={"full_name": "No Comp", "email": "nocomp@unit.org", "role": "JUO"},
            headers=co_headers,
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/users",
            json={"full_name": "No Sq", "email": "nosq@unit.org", "role": "CADET"},
            headers=co_headers,
        ).status_code
        == 422
    )

    # Duplicate email returns 409 Conflict
    dup_email = client.post(
        "/api/users",
        json={
            "full_name": "Duplicate Email",
            "email": seed_data["ano"].email.upper(),
            "role": "JUO",
            "company_id": comp_id,
        },
        headers=co_headers,
    )
    assert dup_email.status_code == 409

    # Duplicate cadet_no returns 409 Conflict without orphan User/RoleAssignment
    before_users = db_session.query(User).count()
    dup_cadet = client.post(
        "/api/users",
        json={
            "full_name": "Dup Cadet No",
            "email": "unique.cadet@unit.org",
            "role": "CADET",
            "squad_id": sq_id,
            "cadet_no": seed_data["profile_cadet1"].cadet_no,
        },
        headers=co_headers,
    )
    assert dup_cadet.status_code == 409
    assert db_session.query(User).count() == before_users

    # Mid-transaction error rolls back User + RoleAssignment + CadetProfile atomically
    from modules.org import service as org_service

    def _boom(*_args, **_kwargs):
        raise RuntimeError("Simulated DB failure")

    monkeypatch.setattr(org_service, "AuditLog", _boom)
    with pytest.raises(RuntimeError, match="Simulated DB failure"):
        client.post(
            "/api/users",
            json={
                "full_name": "Rollback Test",
                "email": "rollback.user@unit.org",
                "role": "CADET",
                "squad_id": sq_id,
                "cadet_no": "NCC-ROLLBACK-01",
            },
            headers=co_headers,
        )
    db_session.rollback()
    assert db_session.query(User).filter(User.email == "rollback.user@unit.org").first() is None
    assert (
        db_session.query(CadetProfile).filter(CadetProfile.cadet_no == "NCC-ROLLBACK-01").first()
        is None
    )


def test_co_account_management_ui_and_htmx_provisioning(client, seed_data, db_session):
    co = seed_data["co"]
    secret = pyotp.random_base32()
    co.totp_secret = secret
    co.mfa_enabled = True
    db_session.add(co)
    db_session.commit()

    # Fresh browser login + TOTP MFA for CO
    login_get = client.get("/login", headers={"Accept": "text/html"})
    assert login_get.status_code == 200
    csrf_m = re.search(r'name="csrf_token"\s+value="([^"]+)"', login_get.text)
    assert csrf_m is not None
    csrf = csrf_m.group(1)

    login_res = client.post(
        "/auth/login",
        data={"email": co.email, "password": "CadencePass123!", "csrf_token": csrf},
        headers={"Accept": "text/html"},
        follow_redirects=False,
    )
    assert login_res.status_code == 303
    assert login_res.headers["location"] == "/mfa/verify"

    mfa_res = client.post(
        "/auth/mfa/verify",
        data={"code": pyotp.TOTP(secret).now(), "method": "totp", "csrf_token": csrf},
        headers={"Accept": "text/html"},
        follow_redirects=False,
    )
    assert mfa_res.status_code == 303
    assert mfa_res.headers["location"] == "/dashboard/co"

    # CO dashboard exposes Manage Accounts link
    dash = client.get("/dashboard/co", headers={"Accept": "text/html"})
    assert dash.status_code == 200
    assert "/admin/users" in dash.text
    assert "Manage Accounts" in dash.text

    # CO opens /admin/users and creates a new Contingent via HTMX POST /api/org/contingents
    users_page = client.get("/admin/users", headers={"Accept": "text/html"})
    assert users_page.status_code == 200
    assert "Account Management" in users_page.text
    meta_m = re.search(r'<meta\s+name="csrf-token"\s+content="([^"]+)"', users_page.text)
    assert meta_m is not None
    page_csrf = meta_m.group(1)

    org_res = client.post(
        "/api/org/contingents",
        data={"name": "Delta Contingent", "csrf_token": page_csrf},
        headers={"HX-Request": "true", "X-CSRF-Token": page_csrf},
    )
    assert org_res.status_code == 200
    assert org_res.headers.get("hx-redirect") == "/admin/users"
    delta_cont = (
        db_session.query(Contingent).filter(Contingent.name == "Delta Contingent").first()
    )
    assert delta_cont is not None

    # CO provisions a new ANO for Delta Contingent via HTMX form POST /api/users
    prov_res = client.post(
        "/api/users",
        data={
            "role": "ANO",
            "full_name": "Capt. Delta ANO",
            "email": "delta.ano@unit.org",
            "contingent_id": delta_cont.id,
            "csrf_token": page_csrf,
        },
        headers={"HX-Request": "true", "X-CSRF-Token": page_csrf},
    )
    assert prov_res.status_code == 200
    assert prov_res.headers.get("hx-trigger") == "usersUpdated"
    assert "delta.ano@unit.org" in prov_res.text
    pw_m = re.search(r'id="provisioned-temp-pw"[^>]*>([^<]+)<', prov_res.text)
    assert pw_m is not None
    temp_pw = pw_m.group(1)
    assert len(temp_pw) >= 12

    # Fragment refresh shows the newly created account
    frag = client.get("/fragments/admin/users", headers={"Accept": "text/html"})
    assert frag.status_code == 200
    assert "delta.ano@unit.org" in frag.text
    assert "Delta Contingent" in frag.text


def test_ano_with_missing_contingent_id_fails_closed(client, seed_data, db_session):
    """ANO with contingent_id=None fails closed for provisioning, listing, and scoped access."""
    from core.security import hash_password
    from policy.permissions import check_scope

    unit = seed_data["unit"]
    contingent = seed_data["contingent"]
    company = seed_data["company"]
    squad1 = seed_data["squad1"]

    unassigned_ano = User(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=None,
        email="unassigned.ano@unit.org",
        password_hash=hash_password("StrongTempPass!123"),
        full_name="Unassigned ANO",
        role=Role.ANO,
        is_active=True,
    )
    db_session.add(unassigned_ano)
    db_session.commit()

    headers = auth_headers_for(unassigned_ano)

    # 1. Cannot provision JUO, CADET_LEADER, or CADET
    for role_name, scope_body in [
        ("JUO", {"company_id": company.id}),
        ("CADET_LEADER", {"squad_id": squad1.id}),
        ("CADET", {"squad_id": squad1.id}),
    ]:
        res = client.post(
            "/api/users",
            json={
                "full_name": f"Blocked {role_name}",
                "email": f"blocked.{role_name.lower()}@unit.org",
                "role": role_name,
                **scope_body,
            },
            headers=headers,
        )
        assert res.status_code == 403

    # 2. Cannot list unit-wide accounts (API or UI)
    list_res = client.get("/api/users", headers=headers)
    assert list_res.status_code == 403
    page_res = client.get("/admin/users", headers={**headers, "Accept": "text/html"})
    assert page_res.status_code == 403

    # 3. Cannot access or create resources in another contingent (fails closed in check_scope & API)
    assert (
        check_scope(
            unassigned_ano,
            target_unit_id=unit.id,
            target_contingent_id=contingent.id,
        )
        is False
    )
    org_res = client.post(
        "/api/org/companies",
        json={"name": "Unauthorized Company", "parent_id": contingent.id},
        headers=headers,
    )
    assert org_res.status_code == 403

    cadet_res = client.post(
        "/api/cadets",
        json={
            "full_name": "Blocked Cadet",
            "email": "blocked.cadet.direct@unit.org",
            "cadet_no": "NCC-BLK-001",
            "squad_id": squad1.id,
        },
        headers=headers,
    )
    assert cadet_res.status_code == 403
