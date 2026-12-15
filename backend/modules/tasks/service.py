"""Tasks management service backed by shared database.models.Task and AuditLog."""

from __future__ import annotations

from datetime import date, datetime

from database.base import new_uuid, utc_now
from database.models import AuditLog, CadetProfile, Squad, Task, User
from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from modules.tasks.schemas import (
    TaskCreateRequest,
    TaskPriority,
    TaskResponse,
    TaskReviewRequest,
    TaskStatus,
    TaskSubmitRequest,
    TaskUpdateRequest,
)
from policy.permissions import (
    _get_assigned_scope_ids,
    enforce_scope,
    require_ano_contingent,
    require_juo_company,
    require_leader_squad,
    resolve_squad_scope,
)

_STATUS_ALIAS_MAP = {
    "ASSIGNED": TaskStatus.TODO.value,
    "TODO": TaskStatus.TODO.value,
    "IN_PROGRESS": TaskStatus.IN_PROGRESS.value,
    "SUBMITTED": TaskStatus.IN_PROGRESS.value,
    "UNDER_REVIEW": TaskStatus.IN_PROGRESS.value,
    "DONE": TaskStatus.DONE.value,
    "COMPLETED": TaskStatus.DONE.value,
    "APPROVED": TaskStatus.DONE.value,
    "CANCELLED": TaskStatus.CANCELLED.value,
    "REJECTED": TaskStatus.TODO.value,
}


def _normalize_due_date(val: date | datetime | None) -> date | None:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.date()
    return val


def _normalize_status(val: TaskStatus | str) -> str:
    raw = val.value if hasattr(val, "value") else str(val)
    normalized = _STATUS_ALIAS_MAP.get(raw.upper())
    if not normalized:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported task status '{raw}'. Use TODO, IN_PROGRESS, DONE, or CANCELLED.",
        )
    return normalized


def _get_user_squad_id(user: User) -> str | None:
    _, squad_id = _get_assigned_scope_ids(user)
    return squad_id


def _get_user_company_id(user: User) -> str | None:
    company_id, _ = _get_assigned_scope_ids(user)
    return company_id


def _resolve_contingent_id(
    db: Session,
    user: User,
    squad: Squad | None = None,
    assignee: User | None = None,
    explicit_contingent_id: str | None = None,
) -> str | None:
    if squad and squad.contingent_id:
        if explicit_contingent_id and str(explicit_contingent_id) != str(squad.contingent_id):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Selected squad does not belong to the specified contingent",
            )
        return squad.contingent_id
    if assignee:
        assignee_cp = getattr(assignee, "cadet_profile", None)
        assignee_cont = (
            assignee_cp.contingent_id if assignee_cp else None
        ) or assignee.contingent_id
        if (
            explicit_contingent_id
            and assignee_cont
            and str(explicit_contingent_id) != str(assignee_cont)
        ):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Selected assignee does not belong to the specified contingent",
            )
        if assignee_cont:
            return assignee_cont
    if explicit_contingent_id:
        return str(explicit_contingent_id)
    if user.contingent_id:
        return user.contingent_id
    cadet_profile = getattr(user, "cadet_profile", None)
    return getattr(cadet_profile, "contingent_id", None)


def _enforce_task_scope(db: Session, user: User, task: Task) -> None:
    """Resolve authoritative task hierarchy and enforce caller scope."""
    role_val = user.role.value if hasattr(user.role, "value") else str(user.role)
    if role_val == "ANO":
        require_ano_contingent(user, "Forbidden: ANO account has no assigned contingent.")
    elif role_val == "JUO":
        require_juo_company(user, "Forbidden: JUO account has no assigned company.")
    elif role_val in ("Leader", "CADET_LEADER"):
        require_leader_squad(user, "Forbidden: Leader account has no assigned squad.")

    if (
        role_val in ("Leader", "CADET_LEADER", "JUO")
        and not task.squad_id
        and not task.assignee_id
        and str(task.created_by_id or "") != str(user.id)
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden: Task is outside your assigned scope",
        )

    target_unit_id = task.unit_id
    target_contingent_id = task.contingent_id
    target_company_id: str | None = None
    target_squad_id = task.squad_id
    target_cadet_id = task.assignee_id

    if task.squad_id:
        sq = resolve_squad_scope(db, str(task.squad_id))
        if (task.unit_id and str(task.unit_id) != str(sq.unit_id)) or (
            task.contingent_id and str(task.contingent_id) != str(sq.contingent_id)
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Inconsistent task squad hierarchy",
            )
        target_unit_id = sq.unit_id
        target_contingent_id = sq.contingent_id
        target_company_id = sq.company_id
    elif task.assignee_id:
        assignee = db.query(User).filter(User.id == str(task.assignee_id)).first()
        if assignee:
            cp = getattr(assignee, "cadet_profile", None)
            ass_company, ass_squad = _get_assigned_scope_ids(assignee)
            target_company_id = ass_company
            target_squad_id = ass_squad
            if not target_contingent_id:
                target_contingent_id = (cp.contingent_id if cp else None) or assignee.contingent_id

    enforce_scope(
        user,
        target_unit_id=target_unit_id,
        target_contingent_id=target_contingent_id,
        target_company_id=target_company_id,
        target_squad_id=target_squad_id,
        target_cadet_id=target_cadet_id,
    )


def _latest_feedback(db: Session, task_id: str) -> str | None:
    audit = (
        db.query(AuditLog)
        .filter(
            AuditLog.entity_type == "Task",
            AuditLog.entity_id == str(task_id),
            AuditLog.action == "TASK_REVIEWED",
        )
        .order_by(AuditLog.created_at.desc())
        .first()
    )
    if not audit:
        return None
    after = audit.after_data or {}
    return after.get("feedback")


def map_task_response(task: Task, db: Session | None = None) -> TaskResponse:
    """Format Task ORM entity into TaskResponse schema."""
    assignee_name = task.assignee.full_name if getattr(task, "assignee", None) else None
    creator_name = task.creator.full_name if getattr(task, "creator", None) else None
    feedback = _latest_feedback(db, task.id) if db else None

    if db and task.assignee_id and not assignee_name:
        u = db.query(User).filter(User.id == str(task.assignee_id)).first()
        if u:
            assignee_name = u.full_name
    if db and task.created_by_id and not creator_name:
        u = db.query(User).filter(User.id == str(task.created_by_id)).first()
        if u:
            creator_name = u.full_name

    return TaskResponse(
        id=task.id,
        unit_id=task.unit_id,
        contingent_id=task.contingent_id,
        squad_id=task.squad_id,
        assignee_id=task.assignee_id,
        assignee_name=assignee_name,
        title=task.title,
        description=task.description,
        due_date=task.due_date,
        status=task.status,
        priority=task.priority,
        submission_text=task.submission_text,
        submitted_at=task.submitted_at,
        feedback=feedback,
        created_by_id=task.created_by_id,
        creator_name=creator_name,
        created_at=task.created_at,
        updated_at=task.updated_at,
    )


def create_task(
    db: Session,
    user: User,
    data: TaskCreateRequest,
) -> TaskResponse:
    """Create and assign a task to a squad or cadet (Leader, JUO, ANO, CO)."""
    user_squad = _get_user_squad_id(user)
    user_role_val = user.role.value if hasattr(user.role, "value") else str(user.role)
    if user_role_val == "ANO":
        require_ano_contingent(user, "Forbidden: ANO account has no assigned contingent.")
    elif user_role_val == "JUO":
        require_juo_company(user, "Forbidden: JUO account has no assigned company.")
        if not data.squad_id and not data.assignee_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="JUO must assign tasks to a squad or cadet within their company",
            )
    elif user_role_val in ("Leader", "CADET_LEADER"):
        user_squad = require_leader_squad(user, "Forbidden: Leader account has no assigned squad.")
        if not data.squad_id and not data.assignee_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Leaders must assign tasks to a squad or cadet within their squad",
            )

    squad: Squad | None = None
    if data.squad_id:
        try:
            squad = resolve_squad_scope(db, str(data.squad_id))
        except HTTPException as exc:
            if exc.status_code == status.HTTP_404_NOT_FOUND:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Squad ID {data.squad_id} not found",
                ) from exc
            raise
        enforce_scope(
            user,
            target_unit_id=squad.unit_id,
            target_contingent_id=squad.contingent_id,
            target_company_id=squad.company_id,
            target_squad_id=squad.id,
        )

    assignee: User | None = None
    if data.assignee_id:
        assignee = db.query(User).filter(User.id == str(data.assignee_id)).first()
        if not assignee:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Assignee cadet ID {data.assignee_id} not found",
            )
        cadet_squad = _get_user_squad_id(assignee)
        cadet_company = _get_user_company_id(assignee)
        assignee_cp = getattr(assignee, "cadet_profile", None)
        assignee_contingent = (
            (assignee_cp.contingent_id if assignee_cp else None) or assignee.contingent_id
        )
        if squad and cadet_squad and str(cadet_squad) != str(squad.id):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Assignee does not belong to the selected squad",
            )
        if user_role_val in ("Leader", "CADET_LEADER") and cadet_squad != user_squad:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Leaders may only assign tasks to cadets in their own squad",
            )
        enforce_scope(
            user,
            target_unit_id=assignee.unit_id,
            target_contingent_id=assignee_contingent,
            target_company_id=cadet_company,
            target_squad_id=cadet_squad,
            target_cadet_id=assignee.id,
        )

    contingent_id = _resolve_contingent_id(
        db,
        user,
        squad=squad,
        assignee=assignee,
        explicit_contingent_id=data.contingent_id,
    )
    target_unit_id = (
        squad.unit_id
        if squad
        else (assignee.unit_id if assignee else user.unit_id)
    )
    if data.contingent_id or user_role_val == "ANO":
        enforce_scope(
            user,
            target_unit_id=target_unit_id,
            target_contingent_id=contingent_id,
        )
    priority_val = (
        data.priority.value if isinstance(data.priority, TaskPriority) else str(data.priority)
    )

    task = Task(
        id=new_uuid(),
        unit_id=target_unit_id,
        contingent_id=contingent_id,
        squad_id=str(data.squad_id) if data.squad_id else None,
        created_by_id=user.id,
        assignee_id=str(data.assignee_id) if data.assignee_id else None,
        title=data.title,
        description=data.description,
        status=TaskStatus.TODO.value,
        priority=priority_val,
        due_date=_normalize_due_date(data.due_date),
    )
    db.add(task)
    db.flush()

    audit = AuditLog(
        id=new_uuid(),
        unit_id=user.unit_id,
        contingent_id=contingent_id,
        actor_id=user.id,
        action="TASK_CREATED",
        entity_type="Task",
        entity_id=task.id,
        before_data=None,
        after_data={"status": task.status, "priority": task.priority},
        reason=f"Task '{task.title}' assigned to squad {task.squad_id} / cadet {task.assignee_id}",
    )
    db.add(audit)
    db.commit()
    db.refresh(task)

    return map_task_response(task, db)


def list_tasks(
    db: Session,
    user: User,
    status_filter: TaskStatus | str | None = None,
) -> list[TaskResponse]:
    """Retrieve tasks accessible to the user based on role and assignment."""
    query = db.query(Task).filter(Task.unit_id == user.unit_id)

    user_role_val = user.role.value if hasattr(user.role, "value") else str(user.role)
    user_squad = _get_user_squad_id(user)

    if user_role_val in ("Cadet", "CADET"):
        if user_squad:
            query = query.filter(
                (Task.assignee_id == user.id)
                | ((Task.squad_id == user_squad) & (Task.assignee_id.is_(None)))
            )
        else:
            query = query.filter(Task.assignee_id == user.id)
    elif user_role_val in ("Leader", "CADET_LEADER"):
        user_squad = require_leader_squad(user, "Forbidden: Leader account has no assigned squad.")
        query = query.filter((Task.squad_id == user_squad) | (Task.created_by_id == user.id))
    elif user_role_val == "JUO":
        user_company = require_juo_company(user, "Forbidden: JUO account has no assigned company.")
        comp_squad_ids = [
            s[0] for s in db.query(Squad.id).filter(Squad.company_id == user_company).all()
        ]
        comp_user_ids = [
            cp[0]
            for cp in db.query(CadetProfile.user_id)
            .filter(CadetProfile.company_id == user_company)
            .all()
        ]
        filters = [Task.created_by_id == user.id]
        if comp_squad_ids:
            filters.append(Task.squad_id.in_(comp_squad_ids))
        if comp_user_ids:
            filters.append(Task.assignee_id.in_(comp_user_ids))
        from sqlalchemy import or_

        query = query.filter(or_(*filters))
    elif user_role_val == "ANO":
        require_ano_contingent(user, "Forbidden: ANO account has no assigned contingent.")
        query = query.filter(Task.contingent_id == user.contingent_id)

    if status_filter:
        query = query.filter(Task.status == _normalize_status(status_filter))

    tasks = query.order_by(Task.due_date.asc().nullslast(), Task.created_at.desc()).all()
    return [map_task_response(t, db) for t in tasks]


def get_task(
    db: Session,
    user: User,
    task_id: str,
) -> TaskResponse:
    """Retrieve details of a specific task within scope."""
    task = db.query(Task).filter(Task.id == str(task_id)).first()
    if not task:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Task not found",
        )

    if user.unit_id and task.unit_id != user.unit_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden: Task belongs to another unit",
        )

    user_role_val = user.role.value if hasattr(user.role, "value") else str(user.role)
    user_squad = _get_user_squad_id(user)

    if user_role_val in ("Cadet", "CADET"):
        is_assigned_individually = task.assignee_id == user.id
        is_assigned_to_squad = (
            bool(user_squad) and task.squad_id == user_squad and task.assignee_id is None
        )
        if not (is_assigned_individually or is_assigned_to_squad):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Forbidden: You are not assigned to this task",
            )
    elif user_role_val in ("Leader", "CADET_LEADER"):
        user_squad = require_leader_squad(user, "Forbidden: Leader account has no assigned squad.")
        if task.squad_id or task.assignee_id:
            _enforce_task_scope(db, user, task)
        elif task.created_by_id != user.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Forbidden: Outside your squad scope",
            )
    elif user_role_val == "JUO":
        require_juo_company(user, "Forbidden: JUO account has no assigned company.")
        if task.squad_id or task.assignee_id:
            _enforce_task_scope(db, user, task)
        elif task.created_by_id != user.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Forbidden: Outside your company scope",
            )
    elif user_role_val == "ANO":
        _enforce_task_scope(db, user, task)

    return map_task_response(task, db)


def update_task_progress(
    db: Session,
    user: User,
    task_id: str,
    data: TaskUpdateRequest,
) -> TaskResponse:
    """Update task metadata (Leaders/Officers) or progress status (Assignee)."""
    task = db.query(Task).filter(Task.id == str(task_id)).first()
    if not task:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Task not found",
        )

    prev_state = task.status
    user_role_val = user.role.value if hasattr(user.role, "value") else str(user.role)
    user_squad = _get_user_squad_id(user)

    if user_role_val in ("Cadet", "CADET"):
        if user.unit_id and task.unit_id != user.unit_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Forbidden: Task belongs to another unit",
            )
        is_individual = task.assignee_id == user.id
        is_squad_wide = (
            task.assignee_id is None and bool(user_squad) and task.squad_id == user_squad
        )
        if not (is_individual or is_squad_wide):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Forbidden: Cannot update task you are not assigned to",
            )
        if data.status and _normalize_status(data.status) == TaskStatus.IN_PROGRESS.value:
            task.status = TaskStatus.IN_PROGRESS.value
        else:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cadets may only update status to IN_PROGRESS",
            )
    else:
        _enforce_task_scope(db, user, task)
        if data.title is not None:
            task.title = data.title
        if data.description is not None:
            task.description = data.description
        if data.due_date is not None:
            task.due_date = _normalize_due_date(data.due_date)
        if data.priority is not None:
            task.priority = (
                data.priority.value
                if isinstance(data.priority, TaskPriority)
                else str(data.priority)
            )
        if data.status is not None:
            task.status = _normalize_status(data.status)

    task.updated_at = utc_now()
    db.add(task)

    audit = AuditLog(
        id=new_uuid(),
        unit_id=user.unit_id,
        contingent_id=task.contingent_id or user.contingent_id,
        actor_id=user.id,
        action="TASK_UPDATED",
        entity_type="Task",
        entity_id=task.id,
        before_data={"status": prev_state},
        after_data={"status": task.status},
        reason=f"Task updated by {user.full_name}",
    )
    db.add(audit)
    db.commit()
    db.refresh(task)

    return map_task_response(task, db)


def submit_task_work(
    db: Session,
    user: User,
    task_id: str,
    data: TaskSubmitRequest,
) -> TaskResponse:
    """Assignee submits completed task work."""
    task = db.query(Task).filter(Task.id == str(task_id)).first()
    if not task:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Task not found",
        )

    user_role_val = user.role.value if hasattr(user.role, "value") else str(user.role)
    user_squad = _get_user_squad_id(user)

    if user_role_val in ("Cadet", "CADET"):
        if user.unit_id and task.unit_id != user.unit_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Forbidden: Task belongs to another unit",
            )
        is_individual = task.assignee_id == user.id
        is_squad_wide = (
            task.assignee_id is None and bool(user_squad) and task.squad_id == user_squad
        )
        if not (is_individual or is_squad_wide):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Forbidden: Only assigned cadet may submit task work",
            )
    else:
        _enforce_task_scope(db, user, task)

    if task.status not in (TaskStatus.TODO.value, TaskStatus.IN_PROGRESS.value):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot submit task work when status is {task.status}",
        )

    prev_state = task.status
    task.submission_text = data.submission_text
    task.submitted_at = utc_now()
    task.status = TaskStatus.IN_PROGRESS.value
    task.updated_at = utc_now()
    db.add(task)

    audit = AuditLog(
        id=new_uuid(),
        unit_id=user.unit_id,
        contingent_id=task.contingent_id or user.contingent_id,
        actor_id=user.id,
        action="TASK_SUBMITTED",
        entity_type="Task",
        entity_id=task.id,
        before_data={"status": prev_state},
        after_data={
            "status": task.status,
            "submitted_at": task.submitted_at.isoformat(),
        },
        reason="Task work submitted for review",
    )
    db.add(audit)
    db.commit()
    db.refresh(task)

    return map_task_response(task, db)


def review_task_submission(
    db: Session,
    user: User,
    task_id: str,
    data: TaskReviewRequest,
) -> TaskResponse:
    """Authorized reviewer reviews task submission (DONE / TODO / CANCELLED)."""
    task = db.query(Task).filter(Task.id == str(task_id)).first()
    if not task:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Task not found",
        )

    if task.assignee_id and str(task.assignee_id) == str(user.id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden: Cannot review your own task submission",
        )

    user_role_val = user.role.value if hasattr(user.role, "value") else str(user.role)
    user_squad = _get_user_squad_id(user)
    _enforce_task_scope(db, user, task)

    if task.status in (TaskStatus.DONE.value, TaskStatus.CANCELLED.value):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot review task already in final status {task.status}",
        )

    if not task.submitted_at and not task.submission_text:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Task has no submission to review yet",
        )

    normalized_target = _normalize_status(data.status)
    raw_upper = data.status.upper() if isinstance(data.status, str) else str(data.status).upper()
    if normalized_target not in (
        TaskStatus.DONE.value,
        TaskStatus.TODO.value,
        TaskStatus.CANCELLED.value,
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Review status must resolve to DONE, TODO (rejected for rework), or CANCELLED",
        )

    if (
        user_role_val in ("Leader", "CADET_LEADER")
        and task.squad_id
        and task.squad_id != user_squad
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Leaders may only review tasks in their squad",
        )

    prev_state = task.status
    task.status = normalized_target
    if raw_upper == "REJECTED" or normalized_target == TaskStatus.TODO.value:
        # Clear submitted_at and submission_text on rework so cadet must resubmit cleanly
        task.submitted_at = None
        task.submission_text = None
    task.updated_at = utc_now()
    db.add(task)

    audit = AuditLog(
        id=new_uuid(),
        unit_id=user.unit_id,
        contingent_id=task.contingent_id or user.contingent_id,
        actor_id=user.id,
        action="TASK_REVIEWED",
        entity_type="Task",
        entity_id=task.id,
        before_data={"status": prev_state},
        after_data={"status": task.status, "feedback": data.feedback, "decision": raw_upper},
        reason=f"Reviewed: {data.feedback or 'No feedback provided'}",
    )
    db.add(audit)
    db.commit()
    db.refresh(task)

    return map_task_response(task, db)
