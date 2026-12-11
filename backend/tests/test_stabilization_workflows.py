"""Browser, HTMX, CSRF, and API workflow tests for CADENCE stabilization batches."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pyotp
from database.base import new_uuid
from database.models import (
    AttendanceRecord,
    AttendanceSheet,
    AttendanceStatus,
    LeaveRequest,
    LeaveStatus,
    Parade,
    SheetStatus,
)

from tests.conftest import auth_headers_for


def _login_browser_with_csrf(client, user, db_session=None, password: str = "CadencePass123!"):
    res = client.get("/login")
    assert res.status_code == 200
    csrf = client.cookies.get("csrf_token")
    assert csrf
    login_res = client.post(
        "/auth/login",
        data={"email": user.email, "password": password, "csrf_token": csrf},
        follow_redirects=False,
    )
    assert login_res.status_code in (200, 302, 303)
    loc = login_res.headers.get("location", "")
    if loc == "/mfa/setup":
        client.get("/mfa/setup")
        if db_session is not None:
            db_session.refresh(user)
        csrf_mfa = client.cookies.get("csrf_token") or csrf
        code = pyotp.TOTP(user.totp_secret).now()
        confirm = client.post(
            "/auth/mfa/setup/confirm",
            data={"code": code, "csrf_token": csrf_mfa},
            follow_redirects=False,
        )
        assert confirm.status_code in (200, 302, 303)
    elif loc == "/mfa/verify":
        client.get("/mfa/verify")
        if db_session is not None:
            db_session.refresh(user)
        csrf_mfa = client.cookies.get("csrf_token") or csrf
        code = pyotp.TOTP(user.totp_secret).now()
        verify = client.post(
            "/auth/mfa/verify",
            data={"code": code, "method": "totp", "csrf_token": csrf_mfa},
            follow_redirects=False,
        )
        assert verify.status_code in (200, 302, 303)

    dash = client.get("/dashboard", follow_redirects=True)
    assert dash.status_code == 200
    return client.cookies.get("csrf_token") or csrf


def test_batch1_csv_import_htmx_feedback_and_validation(client, seed_data, db_session):
    ano = seed_data["ano"]
    csrf = _login_browser_with_csrf(client, ano, db_session=db_session)

    page = client.get("/admin/import")
    assert page.status_code == 200
    assert 'hx-target="#csv-import-result"' in page.text
    assert "/api/cadets/import/template" in page.text

    # Empty CSV upload returns HTML alert
    empty_res = client.post(
        "/api/cadets/import",
        headers={"HX-Request": "true", "X-CSRF-Token": csrf},
        files={"file": ("empty.csv", b"   ", "text/csv")},
    )
    assert empty_res.status_code == 200
    assert "non-empty CSV file" in empty_res.text

    # Mixed valid + invalid CSV returns formatted HTML table with imported + error summary
    comp_name = seed_data["company"].name
    sq_name = seed_data["squad1"].name
    csv_bytes = (
        "full_name,email,phone,cadet_no,rank,division,company,squad,enrollment_date\n"
        f"Imported Cadet,imported.cadet@cadence.test,9876543210,NCC-IMP-01,"
        f"CADET,SD,{comp_name},{sq_name},2026-07-01\n"
        f"Bad Rank Cadet,bad.rank@cadence.test,9876543211,NCC-IMP-02,"
        f"INVALIDRANK,SD,{comp_name},{sq_name},2026-07-01\n"
    ).encode()

    htmx_res = client.post(
        "/api/cadets/import",
        headers={"HX-Request": "true", "X-CSRF-Token": csrf},
        files={"file": ("cadets.csv", csv_bytes, "text/csv")},
    )
    assert htmx_res.status_code == 200
    assert "Imported 1 cadet(s) with 1 failed row(s)." in htmx_res.text
    assert "INVALIDRANK" in htmx_res.text
    assert "/admin/roster" in htmx_res.text

    # Non-HTMX API caller still gets JSON
    json_bytes = (
        "full_name,email,phone,cadet_no,rank,division,company,squad\n"
        f"API Cadet,api.cadet@cadence.test,9876543212,NCC-IMP-03,CADET,SD,{comp_name},{sq_name}\n"
    ).encode()
    api_res = client.post(
        "/api/cadets/import",
        headers={**auth_headers_for(ano), "X-CSRF-Token": csrf},
        files={"file": ("api.csv", json_bytes, "text/csv")},
    )
    assert api_res.status_code == 200
    assert api_res.json()["imported"] == 1


def test_batch1_roster_search_and_rank_filter(client, seed_data, db_session):
    ano = seed_data["ano"]
    cadet1 = seed_data["cadet1"]
    cadet2 = seed_data["cadet2"]
    _login_browser_with_csrf(client, ano, db_session=db_session)

    page = client.get("/admin/roster")
    assert page.status_code == 200
    assert 'hx-get="/fragments/admin/roster"' in page.text
    assert cadet1.full_name in page.text
    assert cadet2.full_name in page.text

    # Search by cadet1's name narrows table
    frag = client.get(f"/fragments/admin/roster?q={cadet1.full_name}")
    assert frag.status_code == 200
    assert cadet1.full_name in frag.text
    assert cadet2.full_name not in frag.text

    # Non-existent query shows empty state
    empty_frag = client.get("/fragments/admin/roster?q=NONEXISTENT_XYZ_999")
    assert empty_frag.status_code == 200
    assert "No cadets match your search criteria" in empty_frag.text

    # Cadet cannot access roster search fragment
    _login_browser_with_csrf(client, cadet1)
    denied = client.get("/fragments/admin/roster", follow_redirects=False)
    assert denied.status_code in (302, 403)


def test_batch1_reports_filters_preview_and_csv_exports(client, seed_data, db_session):
    ano = seed_data["ano"]
    cadet1 = seed_data["cadet1"]
    unit = seed_data["unit"]
    contingent = seed_data["contingent"]
    company = seed_data["company"]
    squad1 = seed_data["squad1"]

    today = date.today()
    old_date = today - timedelta(days=30)

    for title, pdate in [("Recent Parade", today), ("Old Parade", old_date)]:
        parade = Parade(
            id=new_uuid(),
            unit_id=unit.id,
            contingent_id=contingent.id,
            company_id=company.id,
            title=title,
            parade_date=pdate,
            scheduled_at=datetime.now(timezone.utc),
            created_by_id=ano.id,
        )
        db_session.add(parade)
        db_session.flush()
        sheet = AttendanceSheet(
            id=new_uuid(),
            unit_id=unit.id,
            contingent_id=contingent.id,
            company_id=company.id,
            parade_id=parade.id,
            squad_id=squad1.id,
            status=SheetStatus.ANO_APPROVED,
        )
        db_session.add(sheet)
        db_session.flush()
        db_session.add(
            AttendanceRecord(
                id=new_uuid(),
                unit_id=unit.id,
                contingent_id=contingent.id,
                sheet_id=sheet.id,
                cadet_id=cadet1.cadet_profile.id,
                status=AttendanceStatus.PRESENT,
                marked_by_id=ano.id,
            )
        )

    db_session.add(
        LeaveRequest(
            id=new_uuid(),
            unit_id=unit.id,
            contingent_id=contingent.id,
            company_id=company.id,
            squad_id=squad1.id,
            cadet_id=cadet1.cadet_profile.id,
            from_date=today,
            to_date=today + timedelta(days=1),
            reason="Medical leave",
            status=LeaveStatus.APPROVED,
        )
    )
    db_session.commit()

    _login_browser_with_csrf(client, ano, db_session=db_session)

    # Reports page renders preview & query-synced links
    t_iso = today.isoformat()
    rep_page = client.get(f"/reports?from={t_iso}&to={t_iso}&level=contingent")
    assert rep_page.status_code == 200
    assert "Attendance Summary" in rep_page.text
    assert f"from={t_iso}" in rep_page.text

    # HTMX preview filters out Old Parade
    d_from = (today - timedelta(days=1)).isoformat()
    d_to = (today + timedelta(days=1)).isoformat()
    d_to2 = (today + timedelta(days=2)).isoformat()
    att_json = client.get(
        f"/api/reports/attendance?from={d_from}&to={d_to}",
        headers=auth_headers_for(ano),
    )
    assert att_json.status_code == 200
    assert att_json.json()["total_records"] == 1

    # CSV exports accept from/to/level (including leave-stats CSV fix)
    att_csv = client.get(
        f"/api/reports/attendance?format=csv&from={d_from}&to={d_to}&level=contingent"
    )
    assert att_csv.status_code == 200
    assert "Recent Parade" in att_csv.text
    assert "Old Parade" not in att_csv.text

    leave_csv = client.get(
        f"/api/reports/leave-stats?format=csv&from={t_iso}&to={d_to2}&level=contingent"
    )
    assert leave_csv.status_code == 200
    assert "Unit ID,Total Requests,Pending,Reviewed,Approved,Rejected" in leave_csv.text

    # Invalid range in preview fragment shows user-friendly alert
    d_bad = (today + timedelta(days=5)).isoformat()
    bad_preview = client.get(f"/fragments/reports/preview?from={d_bad}&to={t_iso}")
    assert bad_preview.status_code == 200
    assert "cannot be after" in bad_preview.text


def test_batch2_notices_mark_as_read_workflow(client, seed_data, db_session):
    from database.models import Notice, NoticeReceipt, ScopeType

    ano = seed_data["ano"]
    cadet1 = seed_data["cadet1"]
    notice = Notice(
        id=new_uuid(),
        unit_id=seed_data["unit"].id,
        contingent_id=seed_data["contingent"].id,
        author_id=ano.id,
        title="Uniform Inspection Tomorrow",
        body="Wear full ceremonial dress.",
        target_scope_type=ScopeType.BATTALION,
        target_scope_id=seed_data["unit"].id,
        is_public=False,
    )
    db_session.add(notice)
    db_session.commit()

    csrf = _login_browser_with_csrf(client, cadet1)
    inbox = client.get("/notices", headers={"Accept": "text/html"})
    assert inbox.status_code == 200
    assert "Uniform Inspection Tomorrow" in inbox.text
    assert f'hx-post="/api/notices/{notice.id}/read"' in inbox.text
    assert "Mark as Read" in inbox.text

    # HTMX click Mark as Read
    mark_res = client.post(
        f"/api/notices/{notice.id}/read",
        headers={"HX-Request": "true", "X-CSRF-Token": csrf},
    )
    assert mark_res.status_code == 200
    assert f'id="notice-card-{notice.id}"' in mark_res.text
    assert "Mark as Read" not in mark_res.text
    assert ">Read<" in mark_res.text

    receipt = (
        db_session.query(NoticeReceipt)
        .filter(NoticeReceipt.notice_id == notice.id, NoticeReceipt.user_id == cadet1.id)
        .first()
    )
    assert receipt is not None

    # Reload inbox shows Read persisted
    inbox_after = client.get("/notices", headers={"Accept": "text/html"})
    assert "Mark as Read" not in inbox_after.text


def test_batch2_create_parade_and_attendance_sheet_ui(client, seed_data, db_session):
    leader = seed_data["leader"]
    juo = seed_data["juo"]
    squad1 = seed_data["squad1"]

    # Leader can view review list but does not see Schedule Parade form
    _login_browser_with_csrf(client, leader)
    leader_page = client.get("/attendance/review")
    assert leader_page.status_code == 200
    assert "Schedule New Parade" not in leader_page.text

    # JUO sees Schedule Parade form and creates a parade + draft sheet
    csrf = _login_browser_with_csrf(client, juo)
    juo_page = client.get("/attendance/review")
    assert juo_page.status_code == 200
    assert 'hx-post="/api/parades"' in juo_page.text

    # Validation error returns inline HTML alert
    bad_res = client.post(
        "/api/parades",
        data={"title": "ab", "date": "2026-12-15T06:30", "squad_id": squad1.id},
        headers={"HX-Request": "true", "X-CSRF-Token": csrf},
    )
    assert bad_res.status_code == 200
    assert "valid parade title" in bad_res.text

    # Valid HTMX submission redirects to /attendance/review and persists Parade + AttendanceSheet
    ok_res = client.post(
        "/api/parades",
        data={
            "title": "Weekend Drill & Inspection",
            "date": "2026-12-15T06:30",
            "squad_id": squad1.id,
        },
        headers={"HX-Request": "true", "X-CSRF-Token": csrf},
    )
    assert ok_res.status_code == 200
    assert ok_res.headers.get("hx-redirect") == "/attendance/review"

    parade = (
        db_session.query(Parade)
        .filter(Parade.title == "Weekend Drill & Inspection")
        .first()
    )
    assert parade is not None
    sheet = db_session.query(AttendanceSheet).filter(AttendanceSheet.parade_id == parade.id).first()
    assert sheet is not None

    review_after = client.get("/attendance/review")
    assert "Weekend Drill &amp; Inspection" in review_after.text
    assert f"/attendance/sheet/{sheet.id}" in review_after.text


def test_batch2_exam_resource_crud_ui_and_permissions(client, seed_data, db_session):
    from database.models import ExamResource

    cadet1 = seed_data["cadet1"]
    ano = seed_data["ano"]

    # Cadet gets read-only exam resources view & 403 on mutations
    csrf_c = _login_browser_with_csrf(client, cadet1)
    c_page = client.get("/exam-resources")
    assert c_page.status_code == 200
    assert "Add Exam Resource" not in c_page.text
    forbidden = client.post(
        "/api/exam-resources",
        data={"title": "Hacked", "level": "B", "url": "https://example.com"},
        headers={"HX-Request": "true", "X-CSRF-Token": csrf_c},
    )
    assert forbidden.status_code == 403

    # ANO creates, edits, and deletes via HTMX forms
    csrf_a = _login_browser_with_csrf(client, ano, db_session=db_session)
    a_page = client.get("/exam-resources")
    assert a_page.status_code == 200
    assert 'hx-post="/api/exam-resources"' in a_page.text

    c_res = client.post(
        "/api/exam-resources",
        data={
            "title": "NCC C Cert Weapon Guide",
            "level": "C",
            "url": "https://indiancc.nic.in/c-weapon",
            "description": "Weapon training notes",
        },
        headers={"HX-Request": "true", "X-CSRF-Token": csrf_a},
    )
    assert c_res.status_code == 200
    assert c_res.headers.get("hx-redirect") == "/exam-resources"

    item = (
        db_session.query(ExamResource)
        .filter(ExamResource.title == "NCC C Cert Weapon Guide")
        .first()
    )
    assert item is not None

    # Edit
    e_res = client.patch(
        f"/api/exam-resources/{item.id}",
        data={
            "title": "NCC C Cert Weapon Manual v2",
            "level": "C",
            "url": "https://indiancc.nic.in/c-weapon-v2",
            "description": "Updated notes",
        },
        headers={"HX-Request": "true", "X-CSRF-Token": csrf_a},
    )
    assert e_res.status_code == 200
    assert e_res.headers.get("hx-redirect") == "/exam-resources"
    db_session.refresh(item)
    assert item.title == "NCC C Cert Weapon Manual v2"

    # Page renders updated title & edit/delete controls
    updated_page = client.get("/exam-resources")
    assert "NCC C Cert Weapon Manual v2" in updated_page.text
    assert f'hx-delete="/api/exam-resources/{item.id}"' in updated_page.text

    # Delete
    d_res = client.delete(
        f"/api/exam-resources/{item.id}",
        headers={"HX-Request": "true", "X-CSRF-Token": csrf_a},
    )
    assert d_res.status_code == 200
    assert d_res.headers.get("hx-redirect") == "/exam-resources"
    assert db_session.query(ExamResource).filter(ExamResource.id == item.id).first() is None


def test_batch3_attendance_history_chart_uses_real_db_data(client, seed_data, db_session):
    import json
    import re

    cadet1 = seed_data["cadet1"]
    ano = seed_data["ano"]
    _login_browser_with_csrf(client, cadet1)

    # With zero records, must NOT show hardcoded Jan/Feb/Mar 92/88/95
    empty_page = client.get("/attendance/history")
    assert empty_page.status_code == 200
    assert "No Parades Recorded" in empty_page.text
    assert '"Jan"' not in empty_page.text

    # Seed records across 2 distinct months: 1/2 attended in month1 (50%), 1/1 in month2 (100%)
    today = date.today()
    month2 = today
    month1 = (today.replace(day=1) - timedelta(days=5))
    entries = [
        ("Month 1 Drill A", month1, AttendanceStatus.PRESENT),
        ("Month 1 Drill B", month1, AttendanceStatus.ABSENT),
        ("Month 2 Drill C", month2, AttendanceStatus.PRESENT),
    ]
    for title, pdate, st_val in entries:
        parade = Parade(
            id=new_uuid(),
            unit_id=seed_data["unit"].id,
            contingent_id=seed_data["contingent"].id,
            company_id=seed_data["company"].id,
            title=title,
            parade_date=pdate,
            scheduled_at=datetime.now(timezone.utc),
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
            squad_id=seed_data["squad1"].id,
            status=SheetStatus.ANO_APPROVED,
        )
        db_session.add(sheet)
        db_session.flush()
        db_session.add(
            AttendanceRecord(
                id=new_uuid(),
                unit_id=seed_data["unit"].id,
                contingent_id=seed_data["contingent"].id,
                sheet_id=sheet.id,
                cadet_id=cadet1.cadet_profile.id,
                status=st_val,
                marked_by_id=ano.id,
            )
        )
    db_session.commit()

    page = client.get("/attendance/history")
    assert page.status_code == 200
    m = re.search(
        r'<script[^>]*id="attendance-chart-data"[^>]*>(.*?)</script>', page.text, re.DOTALL
    )
    assert m is not None
    cfg = json.loads(m.group(1).strip())
    assert cfg["labels"] == [month1.strftime("%b %Y"), month2.strftime("%b %Y")]
    assert cfg["datasets"][0]["data"] == [50.0, 100.0]


def test_batch3_tasks_ui_and_end_to_end_lifecycle(client, seed_data, db_session):
    from database.models import Task

    leader = seed_data["leader"]
    cadet1 = seed_data["cadet1"]

    # Leader creates a task via browser HTMX form
    csrf_l = _login_browser_with_csrf(client, leader)
    l_list = client.get("/tasks", headers={"Accept": "text/html"})
    assert l_list.status_code == 200
    assert "+ Assign Task" in l_list.text

    create_res = client.post(
        "/tasks",
        data={
            "title": "Clean Drill Rifles & Store Log",
            "description": "Verify serial numbers in armory register.",
            "priority": "HIGH",
            "due_date": (date.today() + timedelta(days=2)).isoformat(),
            "squad_id": seed_data["squad1"].id,
            "assignee_id": cadet1.id,
        },
        headers={"HX-Request": "true", "X-CSRF-Token": csrf_l},
    )
    assert create_res.status_code == 200
    assert create_res.headers.get("hx-redirect") == "/tasks"

    task = db_session.query(Task).filter(Task.title == "Clean Drill Rifles & Store Log").first()
    assert task is not None

    # Cadet sees task in /tasks list (no Assign button), opens detail, starts & submits
    csrf_c = _login_browser_with_csrf(client, cadet1)
    c_list = client.get("/tasks", headers={"Accept": "text/html"})
    assert c_list.status_code == 200
    assert "+ Assign Task" not in c_list.text
    assert "Clean Drill Rifles &amp; Store Log" in c_list.text

    c_detail = client.get(f"/tasks/{task.id}", headers={"Accept": "text/html"})
    assert c_detail.status_code == 200
    assert "Start Progress" in c_detail.text
    assert "Submit Work" in c_detail.text

    start_res = client.patch(
        f"/tasks/{task.id}",
        data={"status": "IN_PROGRESS"},
        headers={"HX-Request": "true", "X-CSRF-Token": csrf_c},
    )
    assert start_res.status_code == 200
    assert start_res.headers.get("hx-redirect") == f"/tasks/{task.id}"

    sub_res = client.post(
        f"/tasks/{task.id}/submit",
        data={"submission_text": "All rifles oiled and logged cleanly."},
        headers={"HX-Request": "true", "X-CSRF-Token": csrf_c},
    )
    assert sub_res.status_code == 200
    assert sub_res.headers.get("hx-redirect") == f"/tasks/{task.id}"

    # Leader reviews & approves task -> DONE
    csrf_l2 = _login_browser_with_csrf(client, leader)
    rev_res = client.post(
        f"/tasks/{task.id}/review",
        data={"status": "DONE", "feedback": "Well organized."},
        headers={"HX-Request": "true", "X-CSRF-Token": csrf_l2},
    )
    assert rev_res.status_code == 200
    assert rev_res.headers.get("hx-redirect") == f"/tasks/{task.id}"

    db_session.refresh(task)
    assert task.status == "DONE"
    assert task.submission_text == "All rifles oiled and logged cleanly."

    final_detail = client.get(f"/tasks/{task.id}", headers={"Accept": "text/html"})
    assert final_detail.status_code == 200
    assert "Well organized." in final_detail.text

    # Non-HTML API caller still gets JSON from GET /tasks
    api_list = client.get("/tasks", headers=auth_headers_for(cadet1))
    assert api_list.status_code == 200
    assert isinstance(api_list.json(), list)
