"""Pydantic schemas for Tasks management backed by shared database.models.Task."""

from __future__ import annotations

import enum
from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field


class TaskStatus(str, enum.Enum):
    """Canonical Task statuses enforced by the database check constraint."""

    TODO = "TODO"
    IN_PROGRESS = "IN_PROGRESS"
    DONE = "DONE"
    CANCELLED = "CANCELLED"


class TaskPriority(str, enum.Enum):
    """Task priority levels enforced by the database check constraint."""

    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    URGENT = "URGENT"


class TaskCreateRequest(BaseModel):
    """Payload to create and assign a new task."""

    title: str = Field(min_length=3, max_length=255)
    description: str | None = Field(default=None)
    due_date: date | datetime | None = None
    priority: TaskPriority = TaskPriority.MEDIUM
    contingent_id: str | None = None
    squad_id: str | None = None
    assignee_id: str | None = None


class TaskUpdateRequest(BaseModel):
    """Payload to update task metadata or progress."""

    title: str | None = Field(None, min_length=3, max_length=255)
    description: str | None = None
    due_date: date | datetime | None = None
    priority: TaskPriority | None = None
    status: str | None = None


class TaskSubmitRequest(BaseModel):
    """Payload for cadet submitting completed task work."""

    submission_text: str = Field(min_length=5, description="Details of completed work")


class TaskReviewRequest(BaseModel):
    """Payload for reviewing and approving or rejecting a task submission."""

    status: str = Field(
        description="Review decision: DONE (COMPLETED/APPROVED), TODO (REJECTED), or CANCELLED"
    )
    feedback: str | None = Field(None, description="Review feedback or rejection reason")


class TaskResponse(BaseModel):
    """Task response structure."""

    id: str
    unit_id: str
    contingent_id: str | None = None
    squad_id: str | None = None
    assignee_id: str | None = None
    assignee_name: str | None = None
    title: str
    description: str | None = None
    due_date: date | None = None
    status: str
    priority: str = "MEDIUM"
    submission_text: str | None = None
    submitted_at: datetime | None = None
    feedback: str | None = None
    created_by_id: str
    creator_name: str | None = None
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)
