"""FastAPI Router for Task Operations."""

from __future__ import annotations

import html

from database.models import Role, User
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import HTMLResponse
from pydantic import ValidationError
from sqlalchemy.orm import Session

from core.database import get_db
from core.dependencies import get_current_user, require_roles
from modules.tasks.schemas import (
    TaskCreateRequest,
    TaskPriority,
    TaskResponse,
    TaskReviewRequest,
    TaskStatus,
    TaskSubmitRequest,
    TaskUpdateRequest,
)
from modules.tasks.service import (
    create_task,
    get_task,
    list_tasks,
    review_task_submission,
    submit_task_work,
    update_task_progress,
)

router = APIRouter(prefix="/tasks", tags=["Tasks"])


def _is_htmx(request: Request) -> bool:
    return request.headers.get("hx-request", "").lower() == "true"


def _htmx_error(message: str) -> HTMLResponse:
    return HTMLResponse(
        '<div role="alert" class="alert alert-error text-sm">'
        f"<span>{html.escape(message)}</span></div>"
    )


def _htmx_redirect(url: str) -> Response:
    resp = Response(status_code=200)
    resp.headers["HX-Redirect"] = url
    return resp


@router.post("", response_model=TaskResponse, status_code=status.HTTP_201_CREATED)
async def create_new_task(
    request: Request,
    current_user: User = Depends(require_roles(Role.CO, Role.ANO, Role.JUO, Role.CADET_LEADER)),
    db: Session = Depends(get_db),
):
    """Assign a new task to a cadet or squad (Leader, JUO, ANO, CO)."""
    is_htmx = _is_htmx(request)
    ct = request.headers.get("content-type", "").lower()
    try:
        if "application/json" in ct:
            payload = TaskCreateRequest.model_validate(await request.json())
        else:
            form = await request.form()
            raw_due = str(form.get("due_date") or "").strip() or None
            raw_prio = str(form.get("priority") or "MEDIUM").strip().upper()
            payload = TaskCreateRequest(
                title=str(form.get("title") or "").strip(),
                description=str(form.get("description") or "").strip() or None,
                due_date=raw_due,  # type: ignore[arg-type]
                priority=TaskPriority(raw_prio),
                squad_id=str(form.get("squad_id") or "").strip() or None,
                assignee_id=str(form.get("assignee_id") or "").strip() or None,
            )
    except (ValidationError, ValueError) as exc:
        if is_htmx:
            return _htmx_error(
                "Please enter a valid task title (min 3 chars), priority, and due date."
            )
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc

    try:
        created = create_task(db, current_user, payload)
    except HTTPException as exc:
        if is_htmx:
            return _htmx_error(str(exc.detail or "Unable to create task."))
        raise

    if is_htmx:
        return _htmx_redirect("/tasks")
    return created


@router.get("", response_model=list[TaskResponse])
def get_all_tasks(
    status_filter: TaskStatus | str | None = Query(None, alias="status"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[TaskResponse]:
    """List tasks visible to user scope."""
    return list_tasks(db, current_user, status_filter=status_filter)


@router.get("/{id}", response_model=TaskResponse)
def get_task_by_id(
    id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TaskResponse:
    """Retrieve detailed task information."""
    return get_task(db, current_user, id)


@router.patch("/{id}", response_model=TaskResponse)
async def update_task(
    id: str,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Update task progress (Assignee) or metadata (Leader/Officers)."""
    is_htmx = _is_htmx(request)
    ct = request.headers.get("content-type", "").lower()
    try:
        if "application/json" in ct:
            payload = TaskUpdateRequest.model_validate(await request.json())
        else:
            form = await request.form()
            raw_prio = str(form.get("priority") or "").strip().upper() or None
            raw_desc = (
                str(form.get("description") or "").strip()
                if "description" in form
                else None
            )
            payload = TaskUpdateRequest(
                title=str(form.get("title") or "").strip() or None,
                description=raw_desc,
                due_date=str(form.get("due_date") or "").strip() or None,  # type: ignore[arg-type]
                priority=TaskPriority(raw_prio) if raw_prio else None,
                status=str(form.get("status") or "").strip() or None,
            )
    except (ValidationError, ValueError) as exc:
        if is_htmx:
            return _htmx_error("Invalid task update parameters.")
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc

    try:
        updated = update_task_progress(db, current_user, id, payload)
    except HTTPException as exc:
        if is_htmx:
            return _htmx_error(str(exc.detail or "Unable to update task."))
        raise

    if is_htmx:
        return _htmx_redirect(f"/tasks/{id}")
    return updated


@router.post("/{id}/submit", response_model=TaskResponse)
async def submit_task(
    id: str,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Submit completed work for review (Assignee cadet)."""
    is_htmx = _is_htmx(request)
    ct = request.headers.get("content-type", "").lower()
    try:
        if "application/json" in ct:
            payload = TaskSubmitRequest.model_validate(await request.json())
        else:
            form = await request.form()
            payload = TaskSubmitRequest(
                submission_text=str(form.get("submission_text") or "").strip(),
            )
    except ValidationError as exc:
        if is_htmx:
            return _htmx_error("Submission details must be at least 5 characters.")
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=exc.errors()
        ) from exc

    try:
        res = submit_task_work(db, current_user, id, payload)
    except HTTPException as exc:
        if is_htmx:
            return _htmx_error(str(exc.detail or "Unable to submit task."))
        raise

    if is_htmx:
        return _htmx_redirect(f"/tasks/{id}")
    return res


@router.post("/{id}/review", response_model=TaskResponse)
async def review_task(
    id: str,
    request: Request,
    current_user: User = Depends(require_roles(Role.CO, Role.ANO, Role.JUO, Role.CADET_LEADER)),
    db: Session = Depends(get_db),
):
    """Review and complete or reject task submission with feedback."""
    is_htmx = _is_htmx(request)
    ct = request.headers.get("content-type", "").lower()
    try:
        if "application/json" in ct:
            payload = TaskReviewRequest.model_validate(await request.json())
        else:
            form = await request.form()
            payload = TaskReviewRequest(
                status=str(form.get("status") or "").strip(),
                feedback=str(form.get("feedback") or "").strip() or None,
            )
    except ValidationError as exc:
        if is_htmx:
            return _htmx_error("Invalid review submission.")
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=exc.errors()
        ) from exc

    try:
        res = review_task_submission(db, current_user, id, payload)
    except HTTPException as exc:
        if is_htmx:
            return _htmx_error(str(exc.detail or "Unable to review task."))
        raise

    if is_htmx:
        return _htmx_redirect(f"/tasks/{id}")
    return res
