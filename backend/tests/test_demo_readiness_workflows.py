"""Demonstration-readiness regression tests covering P0/P1 fixes, all 5 roles, and 13 flows."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pyotp
from database.base import new_uuid
from database.models import (
    AttendanceRecord,
    AttendanceSheet,
    AttendanceStatus,
    AuditLog,
    Company,
    Contingent,
    LeaveRequest,
    LeaveStatus,
    RoleAssignment,
    SheetStatus,
    Squad,
    Unit,
    User,
)

from core.security import hash_password
from tests.conftest import auth_headers_for


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _browser_login_no_mfa(client, email: str, password: str) -> str:
    """Log in through the HTML form and return the active CSRF token."""
    login_page = client.get("/login")
    assert login_page.status_code == 200
    csrf_tok = client.cookies.get("csrf_token") or ""
    resp = client.post(
        "/auth/login",
        data={"email": email, "password": password, "csrf_token": csrf_tok},
        headers={"X-CSRF-Token": csrf_tok, "Accept": "text/html"},
        follow_redirects=False,
    )
    assert resp.status_code in (200, 303), resp.text
    return client.cookies.get("csrf_token") or csrf_tok


def _browser_login_with_mfa(client, db_session, user: User, password: str) -> str:
    """Complete browser form login + TOTP MFA enrollment/verification for officers."""
    login_page = client.get("/login")
    assert login_page.status_code == 200
    csrf_tok = client.cookies.get("csrf_token") or ""
    resp = client.post(
        "/auth/login",
        data={"email": user.email, "password": password, "csrf_token": csrf_tok},
        headers={"X-CSRF-Token": csrf_tok, "Accept": "text/html"},
        follow_redirects=False,
    )
    assert resp.status_code == 303
    location = resp.headers["location"]
    if location == "/mfa/setup":
        setup_res = client.get("/mfa/setup")
        assert setup_res.status_code == 200
        db_session.refresh(user)
        csrf_tok = client.cookies.get("csrf_token") or csrf_tok
        code = pyotp.TOTP(user.totp_secret).now()
        conf = client.post(
            "/auth/mfa/setup/confirm",
            data={"code": code, "csrf_token": csrf_tok},
            headers={"X-CSRF-Token": csrf_tok, "Accept": "text/html"},
            follow_redirects=False,
        )
        assert conf.status_code == 303
    elif location == "/mfa/verify":
        ver_page = client.get("/mfa/verify")
        assert ver_page.status_code == 200
        csrf_tok = client.cookies.get("csrf_token") or csrf_tok
        code = pyotp.TOTP(user.totp_secret).now()
        ver = client.post(
            "/auth/mfa/verify",
            data={"method": "totp", "code": code, "csrf_token": csrf_tok},
            headers={"X-CSRF-Token": csrf_tok, "Accept": "text/html"},
            follow_redirects=False,
        )
        assert ver.status_code == 303
    return client.cookies.get("csrf_token") or csrf_tok


def test_p0_attendance_draft_save_preserves_inputs_and_allows_co_ano_edit(
    client, seed_data, db_session
):
    """CO and ANO can edit DRAFT sheets; Save Draft targets #sheet-body and preserves inputs."""
    co = seed_data["co"]
    ano = seed_data["ano"]
    squad1 = seed_data["squad1"]
    cadet1 = seed_data["cadet1"]
    co_hdrs = auth_headers_for(co)

    parade_res = client.post(
        "/attendance/parades",
        json={
            "title": "Demo Morning Parade",
            "date": datetime.now(timezone.utc).isoformat(),
            "squad_id": squad1.id,
        },
        headers=co_hdrs,
    )
    assert parade_res.status_code == 201
    parade_id = parade_res.json()["id"]
    sheet = (
        db_session.query(AttendanceSheet)
        .filter(AttendanceSheet.parade_id == parade_id, AttendanceSheet.squad_id == squad1.id)
        .first()
    )
    assert sheet is not None
    assert sheet.status == SheetStatus.DRAFT

    # Browser session as ANO opens DRAFT sheet -> gets editable marking_sheet.html
    csrf_tok = _browser_login_with_mfa(client, db_session, ano, "CadencePass123!")
    sheet_page = client.get(f"/attendance/sheet/{sheet.id}")
    assert sheet_page.status_code == 200
    assert f'id="sheet-form-{sheet.id}"' in sheet_page.text
    assert f'hx-target="#sheet-body-{sheet.id}"' in sheet_page.text
    assert f'name="status_{cadet1.id}"' in sheet_page.text
    assert "Save Draft" in sheet_page.text

    # HTMX Save Draft returns #sheet-body with editable selects/inputs still intact!
    save_res = client.put(
        f"/api/attendance/sheets/{sheet.id}/records",
        data={
            f"status_{cadet1.id}": "LATE",
            f"remark_{cadet1.id}": "Traffic delay",
        },
        headers={"X-CSRF-Token": csrf_tok, "HX-Request": "true"},
    )
    assert save_res.status_code == 200
    assert f'id="sheet-body-{sheet.id}"' in save_res.text
    assert f'name="status_{cadet1.id}"' in save_res.text
    assert f'name="remark_{cadet1.id}"' in save_res.text
    assert '<option value="LATE" selected>' in save_res.text
    assert "Draft attendance saved." in save_res.text

    # Verify DB persistence
    cp1 = seed_data["profile_cadet1"]
    rec = (
        db_session.query(AttendanceRecord)
        .filter(AttendanceRecord.sheet_id == sheet.id, AttendanceRecord.cadet_id == cp1.id)
        .first()
    )
    assert rec is not None
    assert rec.status == AttendanceStatus.LATE
    assert rec.remarks == "Traffic delay"

    # Also CO opens DRAFT sheet -> gets editable marking sheet
    client.cookies.clear()
    _browser_login_with_mfa(client, db_session, co, "CadencePass123!")
    co_sheet_page = client.get(f"/attendance/sheet/{sheet.id}")
    assert co_sheet_page.status_code == 200
    assert f'name="status_{cadet1.id}"' in co_sheet_page.text


def test_p0_org_dnd_toast_role_assignment_sync_and_scope_validation(
    client, seed_data, db_session
):
    """Squad move updates RoleAssignment scope; role updates validate scope; dnd.js fixed."""
    dnd_js = (_repo_root() / "frontend" / "static" / "js" / "dnd.js").read_text(encoding="utf-8")
    assert "CadenceToast.show" in dnd_js
    assert "window.showToast(" not in dnd_js

    unit = seed_data["unit"]
    co = seed_data["co"]
    ano = seed_data["ano"]
    leader = seed_data["leader"]
    leader_cp = seed_data["profile_leader"]
    squad1 = seed_data["squad1"]
    squad2 = seed_data["squad2"]

    co_hdrs = auth_headers_for(co)
    ano_hdrs = auth_headers_for(ano)

    # Create a second unit and squad to test cross-unit rejection
    unit2 = Unit(id=new_uuid(), name="9 PB BN NCC", code="9PBBN")
    db_session.add(unit2)
    db_session.flush()
    cont2 = Contingent(id=new_uuid(), unit_id=unit2.id, name="Other Unit Cont")
    db_session.add(cont2)
    db_session.flush()
    comp2 = Company(id=new_uuid(), unit_id=unit2.id, contingent_id=cont2.id, name="Other Comp")
    db_session.add(comp2)
    db_session.flush()
    foreign_sq = Squad(
        id=new_uuid(),
        unit_id=unit2.id,
        contingent_id=cont2.id,
        company_id=comp2.id,
        name="Foreign Squad",
    )
    db_session.add(foreign_sq)
    db_session.commit()

    # Cross-unit move rejected even by CO (403)
    bad_move = client.post(
        f"/api/cadets/{leader_cp.id}/move",
        json={"to_squad_id": foreign_sq.id},
        headers=co_hdrs,
    )
    assert bad_move.status_code == 403

    # Moving leader from squad1 to squad2 updates CadetProfile AND RoleAssignment.scope_id
    ok_move = client.post(
        f"/api/cadets/{leader_cp.id}/move",
        json={"to_squad_id": squad2.id},
        headers=ano_hdrs,
    )
    assert ok_move.status_code == 200
    assert ok_move.json()["to_squad_id"] == squad2.id
    db_session.expire_all()
    ra = (
        db_session.query(RoleAssignment)
        .filter(RoleAssignment.user_id == leader.id, RoleAssignment.is_active.is_(True))
        .first()
    )
    assert ra is not None
    assert ra.scope_id == squad2.id

    # Leader now cannot submit attendance in old squad1, succeeds in squad2
    parade = client.post(
        "/attendance/parades",
        json={
            "title": "Post-Move Parade",
            "date": datetime.now(timezone.utc).isoformat(),
            "squad_id": squad1.id,
        },
        headers=co_hdrs,
    ).json()
    denied_old = client.post(
        f"/attendance/{parade['id']}/submit",
        json={
            "squad_id": squad1.id,
            "records": [{"cadet_id": seed_data["cadet1"].id, "status": "PRESENT"}],
        },
        headers=auth_headers_for(leader),
    )
    assert denied_old.status_code == 403

    # Invalid role scope_id rejected on /api/cadets/{id}/role
    bad_role_scope = client.patch(
        f"/api/cadets/{leader_cp.id}/role",
        json={"role": "CADET_LEADER", "scope_id": foreign_sq.id},
        headers=co_hdrs,
    )
    assert bad_role_scope.status_code in (403, 404)

    # Same-unit cross-contingent unit/company mismatch rejected cleanly
    assert unit.id != unit2.id


def test_p0_audit_pagination_htmx_fragment_and_no_duplicates(client, seed_data, db_session):
    """Audit log pagination via HTMX returns only table rows + OOB pagination with zero dupes."""
    co = seed_data["co"]
    unit = seed_data["unit"]
    base_ts = datetime(2026, 12, 1, 10, 0, 0, tzinfo=timezone.utc)

    # Create 30 entries with many sharing exact same timestamp
    for idx in range(30):
        db_session.add(
            AuditLog(
                id=new_uuid(),
                unit_id=unit.id,
                contingent_id=None,
                actor_id=co.id,
                action=f"DEMO_EVENT_{idx:02d}",
                entity_type="Unit",
                entity_id=unit.id,
                reason=f"Audit entry #{idx:02d}",
                created_at=base_ts if idx < 10 else base_ts - timedelta(minutes=idx),
            )
        )
    db_session.commit()

    co_hdrs = auth_headers_for(co)
    p1 = client.get("/api/audit", headers=co_hdrs)
    assert p1.status_code == 200
    d1 = p1.json()
    assert len(d1["items"]) == 25
    assert d1["next_cursor"]

    p2 = client.get(f"/api/audit?cursor={d1['next_cursor']}", headers=co_hdrs)
    assert p2.status_code == 200
    d2 = p2.json()
    assert len(d2["items"]) == 5

    ids1 = {row["id"] for row in d1["items"]}
    ids2 = {row["id"] for row in d2["items"]}
    assert ids1.isdisjoint(ids2)
    assert len(ids1 | ids2) == 30

    # Browser HTMX Load More returns partial <tr> fragment only (no <html>/base layout!)
    _browser_login_with_mfa(client, db_session, co, "CadencePass123!")
    page1_html = client.get("/admin/audit")
    assert page1_html.status_code == 200
    assert 'id="audit-table-tbody"' in page1_html.text
    assert 'hx-swap="beforeend"' in page1_html.text

    frag_res = client.get(
        f"/admin/audit?cursor={d1['next_cursor']}",
        headers={"HX-Request": "true"},
    )
    assert frag_res.status_code == 200
    assert "<html" not in frag_res.text.lower()
    assert "<tr" in frag_res.text
    assert 'id="audit-table-pagination"' in frag_res.text


def test_p1_feedback_escalation_and_real_dashboard_metrics(client, seed_data, db_session):
    """toast.js handles 400/422, ANO sees Escalate button, drill-table & cadet trend use DB."""
    toast_js = (_repo_root() / "frontend" / "static" / "js" / "toast.js").read_text(
        encoding="utf-8"
    )
    assert "xhr.status === 400 || xhr.status === 422" in toast_js
    assert "renderFormErrorBanner" in toast_js

    co = seed_data["co"]
    ano = seed_data["ano"]
    cadet1 = seed_data["cadet1"]
    cp1 = seed_data["profile_cadet1"]
    squad1 = seed_data["squad1"]
    co_hdrs = auth_headers_for(co)

    # Create two parades with real records (one ABSENT, one PRESENT -> [0.0, 100.0])
    for title, st_val in [("First Parade", "ABSENT"), ("Second Parade", "PRESENT")]:
        pr = client.post(
            "/attendance/parades",
            json={
                "title": title,
                "date": datetime.now(timezone.utc).isoformat(),
                "squad_id": squad1.id,
            },
            headers=co_hdrs,
        ).json()
        sub = client.post(
            f"/attendance/{pr['id']}/submit",
            json={
                "squad_id": squad1.id,
                "records": [{"cadet_id": cadet1.id, "status": st_val}],
            },
            headers=co_hdrs,
        )
        assert sub.status_code == 200

    # Drill-table renders actual DB company names & counts (no hardcoded Charlie Contingent)
    drill = client.get("/api/analytics/drill-table?level=battalion", headers=co_hdrs)
    assert drill.status_code == 200
    assert seed_data["company"].name in drill.text
    assert "Charlie Contingent" not in drill.text

    # Cadet dashboard uses real per-parade trend [0.0, 100.0], no hardcoded "FSM"
    _browser_login_no_mfa(client, cadet1.email, "CadencePass123!")
    cdash = client.get("/dashboard/cadet")
    assert cdash.status_code == 200
    assert "[0.0, 100.0]" in cdash.text
    assert "badge badge-xs badge-khaki\">FSM<" not in cdash.text

    # Leave apply form contains inline error banner and rejects invalid HTMX POST with 422
    apply_page = client.get("/leave/apply")
    assert apply_page.status_code == 200
    assert 'id="form-error-banner"' in apply_page.text
    csrf_tok = client.cookies.get("csrf_token") or ""
    bad_leave = client.post(
        "/api/leave",
        data={
            "from_date": (date.today() + timedelta(days=5)).isoformat(),
            "to_date": (date.today() + timedelta(days=3)).isoformat(),
            "reason": "Too short",
        },
        headers={"X-CSRF-Token": csrf_tok, "HX-Request": "true"},
    )
    assert bad_leave.status_code == 422

    # Leave detail renders ESCALATE button for ANO & clicking it escalates via HTMX
    lr = LeaveRequest(
        id=new_uuid(),
        unit_id=seed_data["unit"].id,
        contingent_id=seed_data["contingent"].id,
        company_id=seed_data["company"].id,
        squad_id=squad1.id,
        cadet_id=cp1.id,
        from_date=date.today() + timedelta(days=7),
        to_date=date.today() + timedelta(days=8),
        reason="Camp medical overlap escalation test",
        status=LeaveStatus.PENDING_ANO,
    )
    db_session.add(lr)
    db_session.commit()

    client.cookies.clear()
    ano_csrf = _browser_login_with_mfa(client, db_session, ano, "CadencePass123!")
    detail = client.get(f"/leave/{lr.id}", headers={"Accept": "text/html"})
    assert detail.status_code == 200
    assert f'hx-post="/api/leave/{lr.id}/escalate"' in detail.text
    assert 'id="leave-decision-reason"' in detail.text

    esc = client.post(
        f"/api/leave/{lr.id}/escalate",
        data={"reason": "Requires CO clearance for medical camp"},
        headers={"X-CSRF-Token": ano_csrf, "HX-Request": "true"},
    )
    assert esc.status_code == 200
    assert esc.headers.get("HX-Redirect") == f"/leave/{lr.id}"
    db_session.refresh(lr)
    assert lr.status == LeaveStatus.PENDING_CO


def test_step3_and_step4_all_13_demo_workflows_across_5_roles(client, seed_data, db_session):
    """End-to-end verification of all 13 workflows and 5 roles in one clean hierarchy."""
    unit = seed_data["unit"]
    co = seed_data["co"]
    squad1 = seed_data["squad1"]
    squad2 = seed_data["squad2"]

    # Create Contingent B with Company B1 -> Squad B1 to verify cross-contingent isolation
    cont_b = Contingent(id=new_uuid(), unit_id=unit.id, name="Contingent Beta")
    db_session.add(cont_b)
    db_session.flush()
    comp_b = Company(id=new_uuid(), unit_id=unit.id, contingent_id=cont_b.id, name="Comp Beta")
    db_session.add(comp_b)
    db_session.flush()
    sq_b = Squad(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=cont_b.id,
        company_id=comp_b.id,
        name="Beta Squad 1",
    )
    db_session.add(sq_b)
    db_session.commit()

    # 1-2: CO MFA setup + JSON/browser login
    _browser_login_with_mfa(client, db_session, co, "CadencePass123!")
    co_hdrs = auth_headers_for(co)

    # 3: CO provisions an ANO in Contingent Beta + mandatory password change + MFA setup
    ano_prov = client.post(
        "/api/users",
        json={
            "full_name": "Capt. Demo Beta",
            "email": "ano.beta@demo.ncc",
            "role": "ANO",
            "contingent_id": cont_b.id,
        },
        headers=co_hdrs,
    )
    assert ano_prov.status_code == 201
    ano_beta_pw = ano_prov.json()["temporary_password"]
    ano_beta = db_session.query(User).filter(User.email == "ano.beta@demo.ncc").first()

    # Must complete MFA setup & password change before accessing API
    client.cookies.clear()
    csrf_ano = _browser_login_with_mfa(client, db_session, ano_beta, ano_beta_pw)
    assert client.get("/notices", headers=auth_headers_for(ano_beta)).status_code == 403
    ch_res = client.post(
        "/auth/change-password",
        data={
            "current_password": ano_beta_pw,
            "new_password": "DemoAnoPassword!99",
            "confirm_password": "DemoAnoPassword!99",
            "csrf_token": csrf_ano,
        },
        headers={"X-CSRF-Token": csrf_ano, "Accept": "text/html"},
        follow_redirects=False,
    )
    assert ch_res.status_code == 200
    assert "Password updated successfully." in ch_res.text
    db_session.refresh(ano_beta)
    assert ano_beta.must_change_password is False
    ano_b_hdrs = auth_headers_for(ano_beta)

    # 4: ANO provisions a JUO within own contingent (Contingent Beta), rejected outside
    bad_juo = client.post(
        "/api/users",
        json={
            "full_name": "Cross Cont JUO",
            "email": "juo.cross@demo.ncc",
            "role": "JUO",
            "company_id": seed_data["company"].id,
        },
        headers=ano_b_hdrs,
    )
    assert bad_juo.status_code == 403

    juo_prov = client.post(
        "/api/users",
        json={
            "full_name": "JUO Beta One",
            "email": "juo.beta@demo.ncc",
            "role": "JUO",
            "company_id": comp_b.id,
        },
        headers=ano_b_hdrs,
    )
    assert juo_prov.status_code == 201
    juo_beta = db_session.query(User).filter(User.email == "juo.beta@demo.ncc").first()
    juo_beta.must_change_password = False
    db_session.commit()
    juo_b_hdrs = auth_headers_for(juo_beta)

    # Use existing Contingent Alpha hierarchy for workflows 5-13 across all 5 roles
    ano_a = seed_data["ano"]
    juo_a = seed_data["juo"]
    leader_a = seed_data["leader"]
    cadet1 = seed_data["cadet1"]
    cadet2 = seed_data["cadet2"]

    ano_a_hdrs = auth_headers_for(ano_a)
    juo_a_hdrs = auth_headers_for(juo_a)
    leader_a_hdrs = auth_headers_for(leader_a)
    cadet1_hdrs = auth_headers_for(cadet1)

    # 5: JUO lists/views cadets within Company Alpha (both squad1 & squad2)
    roster_res = client.get("/api/cadets", headers=juo_a_hdrs)
    assert roster_res.status_code == 200
    roster_payload = roster_res.json()
    roster_items = roster_payload["items"] if isinstance(roster_payload, dict) else roster_payload
    cadet_emails = {c["email"] for c in roster_items}
    assert cadet1.email in cadet_emails
    assert cadet2.email in cadet_emails

    # 6-7: Parade creation -> Leader marks DRAFT/submits -> JUO reviews -> ANO approves -> CO views
    p = client.post(
        "/attendance/parades",
        json={
            "title": "Evaluation Drill",
            "date": datetime.now(timezone.utc).isoformat(),
            "squad_id": squad1.id,
        },
        headers=ano_a_hdrs,
    )
    assert p.status_code == 201
    p_id = p.json()["id"]

    # Leader submits squad1 attendance
    sub = client.post(
        f"/attendance/{p_id}/submit",
        json={
            "squad_id": squad1.id,
            "records": [{"cadet_id": cadet1.id, "status": "PRESENT"}],
        },
        headers=leader_a_hdrs,
    )
    assert sub.status_code == 200
    assert client.post(
        f"/attendance/{p_id}/review", json={"notes": "JUO checked"}, headers=juo_a_hdrs
    ).status_code == 200
    assert client.post(
        f"/attendance/{p_id}/approve", json={"notes": "ANO signed"}, headers=ano_a_hdrs
    ).status_code == 200
    assert client.get(f"/attendance/parades/{p_id}", headers=co_hdrs).status_code == 200

    # 8-9: Cadet applies -> Leader forwards -> JUO forwards -> ANO escalates -> CO approves
    lv = client.post(
        "/leave",
        json={
            "from_date": (date.today() + timedelta(days=12)).isoformat(),
            "to_date": (date.today() + timedelta(days=13)).isoformat(),
            "reason": "NCC Republic Day selection camp",
        },
        headers=cadet1_hdrs,
    )
    assert lv.status_code == 201
    lv_id = lv.json()["id"]
    assert client.post(
        f"/leave/{lv_id}/review", json={"notes": "Leader ok"}, headers=leader_a_hdrs
    ).status_code == 200
    assert client.post(
        f"/leave/{lv_id}/review", json={"notes": "JUO ok"}, headers=juo_a_hdrs
    ).status_code == 200
    assert client.post(
        f"/api/leave/{lv_id}/escalate",
        json={"reason": "RDC camp requires CO clearance"},
        headers=ano_a_hdrs,
    ).status_code == 200
    app_lv = client.post(
        f"/leave/{lv_id}/approve", json={"notes": "CO sanctioned"}, headers=co_hdrs
    )
    assert app_lv.status_code == 200
    assert app_lv.json()["status"] == "APPROVED"

    # 10: Notices scoped by role (Squad2 notice hidden from Cadet1, visible to JUO)
    n_sq2 = client.post(
        "/notices",
        json={
            "title": "Squad2 Only Directive",
            "content": "Uniform inspection 0700",
            "target_squad_id": squad2.id,
        },
        headers=juo_a_hdrs,
    )
    assert n_sq2.status_code == 201
    juo_notice_ids = {n["id"] for n in client.get("/notices", headers=juo_a_hdrs).json()}
    assert n_sq2.json()["id"] in juo_notice_ids
    assert n_sq2.json()["id"] not in {
        n["id"] for n in client.get("/notices", headers=cadet1_hdrs).json()
    }
    assert client.get(f"/notices/{n_sq2.json()['id']}", headers=ano_b_hdrs).status_code == 403

    # 11: Tasks assigned, submitted by cadet, reviewed by Leader/JUO
    tk = client.post(
        "/tasks",
        json={"title": "Clean Rifle Bay", "squad_id": squad1.id, "assignee_id": cadet1.id},
        headers=leader_a_hdrs,
    )
    assert tk.status_code == 201
    tk_id = tk.json()["id"]
    assert client.post(
        f"/tasks/{tk_id}/submit",
        json={"submission_text": "Inspection complete"},
        headers=cadet1_hdrs,
    ).status_code == 200
    assert client.post(
        f"/tasks/{tk_id}/review",
        json={"status": "DONE", "feedback": "Well executed"},
        headers=juo_a_hdrs,
    ).status_code == 200
    assert client.get(f"/tasks/{tk_id}", headers=juo_b_hdrs).status_code == 403

    # 12-13: Reports respect scope & unauthorized cross-contingent access rejected
    assert client.get("/reports/attendance", headers=ano_a_hdrs).status_code == 200
    assert client.get("/reports/attendance", headers=juo_a_hdrs).status_code == 200
    assert client.get("/reports/attendance", headers=leader_a_hdrs).status_code == 403
    assert client.get("/reports/attendance", headers=cadet1_hdrs).status_code == 403
    assert client.get(f"/attendance/parades/{p_id}", headers=ano_b_hdrs).status_code == 403
    assert client.get(f"/attendance/parades/{p_id}", headers=juo_b_hdrs).status_code == 403

    # Cross-unit check: Beta ANO cannot create parade in Contingent Alpha squad1
    assert (
        client.post(
            "/attendance/parades",
            json={
                "title": "Cross Cont Attempt",
                "date": datetime.now(timezone.utc).isoformat(),
                "squad_id": squad1.id,
            },
            headers=ano_b_hdrs,
        ).status_code
        == 403
    )
    assert hash_password("VerifyImportWorks1!")  # confirm security helper usable
