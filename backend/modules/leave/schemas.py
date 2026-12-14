"""Pydantic schemas for Leave Management."""

from datetime import date, datetime
from typing import Any

from database.models import LeaveStatus
from pydantic import BaseModel, ConfigDict, Field, model_validator


class LeaveCreateRequest(BaseModel):
    """Payload to submit a leave request."""

    start_date: datetime | date | None = None
    end_date: datetime | date | None = None
    from_date: datetime | date | None = None
    to_date: datetime | date | None = None
    reason: str = Field(min_length=5, max_length=1000)

    @model_validator(mode="before")
    @classmethod
    def unify_dates(cls, data: Any) -> Any:
        if isinstance(data, dict):
            if "start_date" in data and "from_date" not in data:
                data["from_date"] = data["start_date"]
            elif "from_date" in data and "start_date" not in data:
                data["start_date"] = data["from_date"]
            if "end_date" in data and "to_date" not in data:
                data["to_date"] = data["end_date"]
            elif "to_date" in data and "end_date" not in data:
                data["end_date"] = data["to_date"]
        return data

    @model_validator(mode="after")
    def validate_dates(self):
        start = self.from_date or self.start_date
        end = self.to_date or self.end_date
        if not start or not end:
            raise ValueError("Both start_date/from_date and end_date/to_date are required")
        start_d = start.date() if isinstance(start, datetime) else start
        end_d = end.date() if isinstance(end, datetime) else end
        if end_d < start_d:
            raise ValueError("end_date must be greater than or equal to start_date")
        return self


class LeaveReviewRequest(BaseModel):
    """Payload for reviewing a leave request."""

    notes: str | None = None


class LeaveApproveRequest(BaseModel):
    """Payload for approving a leave request."""

    notes: str | None = None


class LeaveRejectRequest(BaseModel):
    """Payload for rejecting a leave request."""

    rejection_reason: str = Field(
        min_length=5, description="Mandatory reason explaining why the leave was rejected"
    )


class LeaveResponse(BaseModel):
    """Leave request response structure."""

    id: str
    cadet_id: str
    cadet_name: str | None = None
    cadet_number: str | None = None
    squad_id: str | None = None
    start_date: datetime | date
    end_date: datetime | date
    from_date: date | None = None
    to_date: date | None = None
    reason: str
    status: LeaveStatus | str
    reviewed_by_id: str | None = None
    approved_by_id: str | None = None
    decided_by_id: str | None = None
    rejection_reason: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None

    model_config = ConfigDict(from_attributes=True)
