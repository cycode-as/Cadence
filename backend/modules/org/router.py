"""FastAPI Router for Org Tree, Cadets Roster, Exam Resources, Audit, and Bell."""

from __future__ import annotations

from core.database import get_db
from core.dependencies import get_current_user, require_roles
from fastapi import APIRouter, Depends, File, Query, Response, UploadFile, status
from sqlalchemy.orm import Session

from database.models import Notice, Role, User
from modules.org.schemas import (
    CadetCreateRequest,
    CadetMoveRequest,
    ExamResourceCreateRequest,
    ExamResourceResponse,
    ExamResourceUpdateRequest,
    OrgNodeCreateRequest,
    RankUpdateRequest,
    RoleUpdateRequest,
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
    move_cadet_squad,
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
def create_org_entity(
    kind: str,
    payload: OrgNodeCreateRequest,
    current_user: User = Depends(require_roles(Role.ANO, Role.CO)),
    db: Session = Depends(get_db),
):
    return create_org_node(db, current_user, kind, payload)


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
    file: UploadFile = File(...),
    current_user: User = Depends(require_roles(Role.ANO, Role.CO)),
    db: Session = Depends(get_db),
):
    raw = await file.read()
    result = import_cadets_csv(db, current_user, raw)
    return result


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
def change_cadet_rank(
    id: str,
    payload: RankUpdateRequest,
    current_user: User = Depends(require_roles(Role.ANO, Role.CO)),
    db: Session = Depends(get_db),
):
    return update_cadet_rank(db, current_user, id, payload)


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
    db: Session = Depends(get_db),
):
    return list_exam_resources(db, level=level)


@router.post(
    "/exam-resources",
    response_model=ExamResourceResponse,
    status_code=status.HTTP_201_CREATED,
)
def add_exam_resource_api(
    payload: ExamResourceCreateRequest,
    current_user: User = Depends(require_roles(Role.ANO, Role.CO)),
    db: Session = Depends(get_db),
):
    return create_exam_resource(db, current_user, payload)


@router.patch("/exam-resources/{id}", response_model=ExamResourceResponse)
def patch_exam_resource_api(
    id: str,
    payload: ExamResourceUpdateRequest,
    current_user: User = Depends(require_roles(Role.ANO, Role.CO)),
    db: Session = Depends(get_db),
):
    return update_exam_resource(db, current_user, id, payload)


@router.delete("/exam-resources/{id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_exam_resource_api(
    id: str,
    current_user: User = Depends(require_roles(Role.ANO, Role.CO)),
    db: Session = Depends(get_db),
):
    delete_exam_resource(db, current_user, id)


@router.get("/audit")
def get_audit_api(
    cursor: str | None = None,
    limit: int = Query(25, ge=1, le=100),
    current_user: User = Depends(require_roles(Role.ANO, Role.CO)),
    db: Session = Depends(get_db),
):
    return list_audit_logs(db, current_user, cursor=cursor, limit=limit)


@router.get("/public/notices")
def get_public_notices_api(db: Session = Depends(get_db)):
    notices = (
        db.query(Notice)
        .filter(Notice.is_public.is_(True))
        .order_by(Notice.created_at.desc())
        .limit(20)
        .all()
    )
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
