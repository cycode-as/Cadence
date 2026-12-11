"""Tasks management service backed by shared database.models.Task and AuditLog."""

from __future__ import annotations

from datetime import date, datetime

from fastapi import HTTPException, status
from policy.permissions import enforce_scope
from sqlalchemy.orm import Session

from database.base import new_uuid, utc_now
from database.models import AuditLog, Squad, Task, User
from modules.tasks.schemas import (
    TaskCreateRequest,
    TaskPriority,
    TaskResponse,
    TaskReviewRequest,
    TaskStatus,
    TaskSubmitRequest,
    TaskUpdateRequest,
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
    if hasattr(user, "cadet_profile") and user.cadet_profile:
        return user.cadet_profile.squad_id
    return getattr(user, "squad_id", None)


def _resolve_contingent_id(
    db: Session,
    user: User,
    squad_id: str | None = None,
    assignee: User | None = None,
    explicit_contingent_id: str | None = None,
) -> str | None:
    if explicit_contingent_id:
        return str(explicit_contingent_id)
    if squad_id:
        squad = db.query(Squad).filter(Squad.id == str(squad_id)).first()
        if squad and squad.contingent_id:
            return squad.contingent_id
    if assignee and assignee.contingent_id:
        return assignee.contingent_id
    if user.contingent_id:
        return user.contingent_id
    cadet_profile = getattr(user, "cadet_profile", None)
    return getattr(cadet_profile, "contingent_id", None)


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

    if data.squad_id:
        squad = db.query(Squad).filter(Squad.id == str(data.squad_id)).first()
        if not squad:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Squad ID {data.squad_id} not found",
            )
        enforce_scope(
            user,
            target_unit_id=squad.unit_id,
            target_contingent_id=squad.contingent_id,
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
        if user_role_val in ("Leader", "CADET_LEADER") and cadet_squad != user_squad:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Leaders may only assign tasks to cadets in their own squad",
            )
        enforce_scope(
            user,
            target_unit_id=assignee.unit_id,
            target_contingent_id=assignee.contingent_id,
            target_squad_id=cadet_squad,
            target_cadet_id=assignee.id,
        )

    contingent_id = _resolve_contingent_id(
        db,
        user,
        squad_id=data.squad_id,
        assignee=assignee,
        explicit_contingent_id=data.contingent_id,
    )
    priority_val = (
        data.priority.value if isinstance(data.priority, TaskPriority) else str(data.priority)
    )

    task = Task(
        id=new_uuid(),
        unit_id=user.unit_id,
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
        query = query.filter(
            (Task.assignee_id == user.id)
            | ((Task.squad_id == user_squad) & (Task.assignee_id.is_(None)))
        )
    elif user_role_val in ("Leader", "CADET_LEADER"):
        query = query.filter((Task.squad_id == user_squad) | (Task.created_by_id == user.id))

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
        is_assigned_to_squad = task.squad_id == user_squad and task.assignee_id is None
        if not (is_assigned_individually or is_assigned_to_squad):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Forbidden: You are not assigned to this task",
            )
    elif user_role_val in ("Leader", "CADET_LEADER"):
        if task.squad_id and task.squad_id != user_squad and task.created_by_id != user.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Forbidden: Outside your squad scope",
            )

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

    enforce_scope(
        user,
        target_unit_id=task.unit_id,
        target_contingent_id=task.contingent_id,
        target_squad_id=task.squad_id,
        target_cadet_id=task.assignee_id,
    )

    prev_state = task.status
    user_role_val = user.role.value if hasattr(user.role, "value") else str(user.role)
    user_squad = _get_user_squad_id(user)

    if user_role_val in ("Cadet", "CADET"):
        if task.assignee_id != user.id and task.squad_id != user_squad:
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
        if (
            user_role_val in ("Leader", "CADET_LEADER")
            and task.squad_id
            and task.squad_id != user_squad
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Forbidden: Outside your authorized scope",
            )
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
        if task.assignee_id != user.id and task.squad_id != user_squad:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Forbidden: Only assigned cadet may submit task work",
            )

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

    user_role_val = user.role.value if hasattr(user.role, "value") else str(user.role)
    user_squad = _get_user_squad_id(user)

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
        # Clear submitted_at on rejection/rework so cadet can revise and re-submit
        task.submitted_at = None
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
