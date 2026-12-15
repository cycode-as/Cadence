"""FastAPI Router for Org Tree, Cadets Roster, Exam Resources, Audit, and Bell."""

from __future__ import annotations

import html

from database.models import Notice, Role, ScopeType, User
from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import ValidationError
from sqlalchemy.orm import Session

from core.database import get_db
from core.dependencies import get_current_user, require_roles
from modules.org.schemas import (
    CadetCreateRequest,
    CadetMoveRequest,
    ExamResourceCreateRequest,
    ExamResourceResponse,
    ExamResourceUpdateRequest,
    OrgNodeCreateRequest,
    RankUpdateRequest,
    RoleUpdateRequest,
    UserAccountSummary,
    UserCreateRequest,
    UserProvisionResponse,
)
from modules.org.service import (
    create_cadet,
    create_exam_resource,
    create_org_node,
    delete_exam_resource,
    get_bell_counts,
    get_cadet_detail,
    get_org_tree,
    import_cadets_csv,
    list_audit_logs,
    list_cadets,
    list_exam_resources,
    list_user_accounts,
    move_cadet_squad,
    provision_user,
    update_cadet_rank,
    update_cadet_role,
    update_exam_resource,
)

router = APIRouter(prefix="/api", tags=["Organization & Roster"])


@router.get("/org/tree")
def org_tree(
    current_user: User = Depends(require_roles(Role.ANO, Role.CO)),
    db: Session = Depends(get_db),
):
    return get_org_tree(db, current_user)


@router.post("/org/{kind}", status_code=status.HTTP_201_CREATED)
async def create_org_entity(
    kind: str,
    request: Request,
    current_user: User = Depends(require_roles(Role.ANO, Role.CO)),
    db: Session = Depends(get_db),
):
    is_htmx = request.headers.get("hx-request", "").lower() == "true"
    content_type = request.headers.get("content-type", "").lower()
    try:
        if "application/json" in content_type or not is_htmx:
            payload = OrgNodeCreateRequest.model_validate(await request.json())
        else:
            form = await request.form()
            payload = OrgNodeCreateRequest(
                name=str(form.get("name") or "").strip(),
                parent_id=str(form.get("parent_id") or "").strip() or None,
            )
    except ValidationError as exc:
        if is_htmx:
            return HTMLResponse(
                '<div role="alert" class="alert alert-error text-sm">'
                "<span>Please provide a valid name (min 2 characters).</span>"
                "</div>"
            )
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=exc.errors()
        ) from exc

    try:
        created = create_org_node(db, current_user, kind, payload)
    except HTTPException as exc:
        if is_htmx:
            msg = html.escape(str(exc.detail or "Unable to create organization unit."))
            return HTMLResponse(
                f'<div role="alert" class="alert alert-error text-sm"><span>{msg}</span></div>'
            )
        raise

    if is_htmx:
        resp = Response(status_code=200)
        resp.headers["HX-Redirect"] = "/admin/users"
        return resp
    return created


@router.get("/users", response_model=list[UserAccountSummary])
def get_users_api(
    current_user: User = Depends(require_roles(Role.ANO, Role.CO)),
    db: Session = Depends(get_db),
):
    """List provisioned user accounts within the actor's authorized scope."""
    return list_user_accounts(db, current_user)


@router.post("/users", response_model=UserProvisionResponse, status_code=status.HTTP_201_CREATED)
async def create_user_account_api(
    request: Request,
    current_user: User = Depends(require_roles(Role.ANO, Role.CO)),
    db: Session = Depends(get_db),
):
    """Provision an ANO, JUO, CADET_LEADER, or CADET account with temporary password."""
    is_htmx = request.headers.get("hx-request", "").lower() == "true"
    content_type = request.headers.get("content-type", "").lower()

    try:
        if "application/json" in content_type or not is_htmx:
            payload = UserCreateRequest.model_validate(await request.json())
        else:
            form = await request.form()
            raw_role = str(form.get("role") or "").strip().upper()
            payload = UserCreateRequest(
                full_name=str(form.get("full_name") or ""),
                email=str(form.get("email") or ""),
                phone=str(form.get("phone") or "") or None,
                role=Role(raw_role),
                contingent_id=str(form.get("contingent_id") or "") or None,
                company_id=str(form.get("company_id") or "") or None,
                squad_id=str(form.get("squad_id") or "") or None,
                cadet_no=str(form.get("cadet_no") or "") or None,
                division=str(form.get("division") or "SD") or "SD",
            )
    except (ValidationError, ValueError) as exc:
        if is_htmx:
            msg = "Please provide a valid full name, email address, role, and target scope."
            if isinstance(exc, ValidationError) and exc.errors():
                msg = str(exc.errors()[0].get("msg") or msg)
            return HTMLResponse(
                '<div role="alert" class="alert alert-error text-sm">'
                f"<span>{html.escape(msg)}</span>"
                "</div>"
            )
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=exc.errors() if isinstance(exc, ValidationError) else str(exc),
        ) from exc

    try:
        result = provision_user(db, current_user, payload)
    except HTTPException as exc:
        if is_htmx:
            msg = html.escape(str(exc.detail or "Unable to provision account."))
            return HTMLResponse(
                f'<div role="alert" class="alert alert-error text-sm"><span>{msg}</span></div>'
            )
        raise

    if is_htmx:
        u = result["user"]
        temp_pw = result["temporary_password"]
        body_html = (
            '<div role="status" class="alert alert-success text-sm '
            'flex flex-col items-start gap-2">'
            '<div class="font-semibold">'
            f"Account created for {html.escape(u['full_name'])} ({html.escape(u['email'])}) "
            f"&mdash; Role: {html.escape(u['role'])} ({html.escape(u['scope_name'])})"
            "</div>"
            '<div class="text-xs">'
            "One-time temporary password (shown once; user must change it on first login): "
            '<code id="provisioned-temp-pw" '
            'class="px-2 py-1 rounded bg-base-100 text-base-content font-mono select-all">'
            f"{html.escape(temp_pw)}</code>"
            "</div>"
            "</div>"
        )
        resp = HTMLResponse(body_html, status_code=200)
        resp.headers["HX-Trigger"] = "usersUpdated"
        return resp

    return JSONResponse(
        status_code=status.HTTP_201_CREATED,
        content={
            "user": UserAccountSummary.model_validate(result["user"]).model_dump(mode="json"),
            "temporary_password": result["temporary_password"],
        },
    )


@router.get("/cadets")
def get_cadets(
    squad_id: str | None = None,
    company_id: str | None = None,
    rank: str | None = None,
    q: str | None = None,
    current_user: User = Depends(require_roles(Role.CADET_LEADER, Role.JUO, Role.ANO, Role.CO)),
    db: Session = Depends(get_db),
):
    return list_cadets(db, current_user, squad_id=squad_id, company_id=company_id, rank=rank, q=q)


@router.get("/cadets/import/template")
def download_cadets_csv_template(
    current_user: User = Depends(require_roles(Role.ANO, Role.CO)),
):
    header = (
        "full_name,email,phone,cadet_no,rank,division,company,squad,"
        "enrollment_date,guardian_name,guardian_phone\n"
    )
    sample = (
        "Cadet Demo,demo@cadence.test,9876543210,NCC-2026-0999,CADET,SD,"
        "Alpha Company,Alpha Squad,2026-07-01,Guardian Name,9876500000\n"
    )
    return Response(
        content=header + sample,
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=cadence_cadets_template.csv"},
    )


@router.post("/cadets/import")
async def upload_cadets_csv(
    request: Request,
    file: UploadFile = File(...),
    current_user: User = Depends(require_roles(Role.ANO, Role.CO)),
    db: Session = Depends(get_db),
):
    is_htmx = request.headers.get("hx-request", "").lower() == "true"
    raw = await file.read()
    if not is_htmx:
        return import_cadets_csv(db, current_user, raw)

    if not file.filename or not raw.strip():
        return HTMLResponse(
            '<div role="alert" class="alert alert-error text-sm">'
            "<span>Please select a non-empty CSV file before uploading.</span>"
            "</div>"
        )

    try:
        result = import_cadets_csv(db, current_user, raw)
    except HTTPException as exc:
        msg = html.escape(str(exc.detail or "CSV import failed."))
        return HTMLResponse(
            f'<div role="alert" class="alert alert-error text-sm"><span>{msg}</span></div>'
        )

    imported = int(result.get("imported", 0))
    failed = int(result.get("failed", 0))
    errors = result.get("errors") or []

    if imported > 0 and failed == 0:
        alert_cls = "alert-success"
        headline = f"Successfully imported {imported} cadet(s)."
    elif imported > 0 and failed > 0:
        alert_cls = "alert-warning"
        headline = f"Imported {imported} cadet(s) with {failed} failed row(s)."
    else:
        alert_cls = "alert-error"
        headline = f"Import finished with 0 imported and {failed} failed row(s)."

    parts = [
        (
            f'<div role="status" class="alert {alert_cls} '
            'text-sm flex flex-wrap justify-between gap-2">'
        ),
        f"<span>{html.escape(headline)}</span>",
    ]
    if imported > 0:
        parts.append('<a href="/admin/roster" class="btn btn-xs btn-outline">View Roster</a>')
    parts.append("</div>")

    if errors:
        rows_html = "".join(
            "<tr>"
            f"<td>{html.escape(str(err.get('row', '')))}</td>"
            f"<td><code>{html.escape(str(err.get('field', '')))}</code></td>"
            f"<td>{html.escape(str(err.get('message', '')))}</td>"
            "</tr>"
            for err in errors[:50]
        )
        parts.append(
            '<div class="mt-3 overflow-x-auto border border-base-300 rounded-lg">'
            '<table class="table table-xs w-full">'
            "<thead><tr><th>Row</th><th>Field</th><th>Message</th></tr></thead>"
            f"<tbody>{rows_html}</tbody>"
            "</table></div>"
        )
    return HTMLResponse("".join(parts))


@router.get("/cadets/{id}")
def get_single_cadet(
    id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return get_cadet_detail(db, current_user, id)


@router.post("/cadets", status_code=status.HTTP_201_CREATED)
def enroll_cadet(
    payload: CadetCreateRequest,
    current_user: User = Depends(require_roles(Role.ANO, Role.CO)),
    db: Session = Depends(get_db),
):
    return create_cadet(db, current_user, payload)


@router.patch("/cadets/{id}/rank")
async def change_cadet_rank(
    id: str,
    request: Request,
    current_user: User = Depends(require_roles(Role.ANO, Role.CO)),
    db: Session = Depends(get_db),
):
    is_htmx = request.headers.get("hx-request", "").lower() == "true"
    ct = request.headers.get("content-type", "").lower()
    try:
        if "application/json" in ct or (
            "application/x-www-form-urlencoded" not in ct and "multipart/form-data" not in ct
        ):
            payload = RankUpdateRequest.model_validate(await request.json())
        else:
            form = await request.form()
            raw_rank = str(form.get("rank") or "").strip().upper()
            raw_reason = str(form.get("reason") or "").strip()
            if not raw_reason:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="Reason is required when changing rank.",
                )
            payload = RankUpdateRequest(rank=raw_rank, reason=raw_reason)
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=exc.errors(),
        ) from exc

    updated = update_cadet_rank(db, current_user, id, payload)
    if is_htmx:
        resp = Response(status_code=200)
        resp.headers["HX-Redirect"] = f"/cadets/{updated['id']}/rank"
        return resp
    return updated


@router.patch("/cadets/{id}/role")
def change_cadet_role(
    id: str,
    payload: RoleUpdateRequest,
    current_user: User = Depends(require_roles(Role.ANO, Role.CO)),
    db: Session = Depends(get_db),
):
    return update_cadet_role(db, current_user, id, payload)


@router.post("/cadets/{id}/move")
def move_cadet(
    id: str,
    payload: CadetMoveRequest,
    current_user: User = Depends(require_roles(Role.ANO, Role.CO)),
    db: Session = Depends(get_db),
):
    return move_cadet_squad(db, current_user, id, payload)


@router.get("/exam-resources", response_model=list[ExamResourceResponse])
def get_exam_resources_api(
    level: str | None = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return list_exam_resources(db, level=level, unit_id=current_user.unit_id)


@router.post(
    "/exam-resources",
    response_model=ExamResourceResponse,
    status_code=status.HTTP_201_CREATED,
)
async def add_exam_resource_api(
    request: Request,
    current_user: User = Depends(require_roles(Role.ANO, Role.CO)),
    db: Session = Depends(get_db),
):
    is_htmx = request.headers.get("hx-request", "").lower() == "true"
    content_type = request.headers.get("content-type", "").lower()
    try:
        if "application/json" in content_type:
            payload = ExamResourceCreateRequest.model_validate(await request.json())
        else:
            form = await request.form()
            payload = ExamResourceCreateRequest(
                title=str(form.get("title") or "").strip(),
                description=str(form.get("description") or "").strip() or None,
                level=str(form.get("level") or "").strip().upper(),  # type: ignore[arg-type]
                url=str(form.get("url") or "").strip(),
            )
    except ValidationError as exc:
        if is_htmx:
            return HTMLResponse(
                '<div role="alert" class="alert alert-error text-sm">'
                "<span>Please provide a valid title (min 3 chars), "
                "level (A/B/C), and URL (min 4 chars).</span>"
                "</div>"
            )
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=exc.errors()
        ) from exc

    try:
        created = create_exam_resource(db, current_user, payload)
    except HTTPException as exc:
        if is_htmx:
            msg = html.escape(str(exc.detail or "Failed to create exam resource."))
            return HTMLResponse(
                f'<div role="alert" class="alert alert-error text-sm"><span>{msg}</span></div>'
            )
        raise

    if is_htmx:
        resp = Response(status_code=200)
        resp.headers["HX-Redirect"] = "/exam-resources"
        return resp
    return created


@router.patch("/exam-resources/{id}", response_model=ExamResourceResponse)
async def patch_exam_resource_api(
    id: str,
    request: Request,
    current_user: User = Depends(require_roles(Role.ANO, Role.CO)),
    db: Session = Depends(get_db),
):
    is_htmx = request.headers.get("hx-request", "").lower() == "true"
    content_type = request.headers.get("content-type", "").lower()
    try:
        if "application/json" in content_type:
            payload = ExamResourceUpdateRequest.model_validate(await request.json())
        else:
            form = await request.form()
            raw_level = str(form.get("level") or "").strip().upper() or None
            raw_title = str(form.get("title") or "").strip() or None
            raw_url = str(form.get("url") or "").strip() or None
            raw_desc = str(form.get("description") or "").strip()
            payload = ExamResourceUpdateRequest(
                title=raw_title,
                description=raw_desc if "description" in form else None,
                level=raw_level,  # type: ignore[arg-type]
                url=raw_url,
            )
    except ValidationError as exc:
        if is_htmx:
            return HTMLResponse(
                '<div role="alert" class="alert alert-error text-sm">'
                "<span>Please provide valid title, level (A/B/C), and URL values.</span>"
                "</div>"
            )
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=exc.errors()
        ) from exc

    try:
        updated = update_exam_resource(db, current_user, id, payload)
    except HTTPException as exc:
        if is_htmx:
            msg = html.escape(str(exc.detail or "Failed to update exam resource."))
            return HTMLResponse(
                f'<div role="alert" class="alert alert-error text-sm"><span>{msg}</span></div>'
            )
        raise

    if is_htmx:
        resp = Response(status_code=200)
        resp.headers["HX-Redirect"] = "/exam-resources"
        return resp
    return updated


@router.delete("/exam-resources/{id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_exam_resource_api(
    id: str,
    request: Request,
    current_user: User = Depends(require_roles(Role.ANO, Role.CO)),
    db: Session = Depends(get_db),
):
    delete_exam_resource(db, current_user, id)
    if request.headers.get("hx-request", "").lower() == "true":
        resp = Response(status_code=200)
        resp.headers["HX-Redirect"] = "/exam-resources"
        return resp
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/audit")
def get_audit_api(
    cursor: str | None = None,
    limit: int = Query(25, ge=1, le=100),
    current_user: User = Depends(require_roles(Role.ANO, Role.CO)),
    db: Session = Depends(get_db),
):
    return list_audit_logs(db, current_user, cursor=cursor, limit=limit)


@router.get("/public/notices")
def get_public_notices_api(unit_id: str | None = None, db: Session = Depends(get_db)):
    query = db.query(Notice).filter(
        Notice.is_public.is_(True),
        Notice.target_scope_type == ScopeType.BATTALION,
    )
    if unit_id:
        query = query.filter(Notice.unit_id == unit_id)
    notices = query.order_by(Notice.created_at.desc()).limit(20).all()
    return [
        {
            "id": n.id,
            "title": n.title,
            "content": n.body,
            "created_at": n.created_at.isoformat() if n.created_at else None,
        }
        for n in notices
    ]


@router.get("/me/bell")
def get_my_bell_api(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return get_bell_counts(db, current_user)
