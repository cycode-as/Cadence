"""Pydantic schemas for Attendance and Parade management."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ParadeCreateRequest(BaseModel):
    """Payload to create a new parade or attendance session."""

    title: str = Field(min_length=3, max_length=100)
    date: datetime
    squad_id: str | None = None


class ParadeResponse(BaseModel):
    """Parade session summary."""

    id: str
    unit_id: str | None = None
    squad_id: str | None = None
    title: str
    date: datetime
    status: str
    created_by_id: str | None = None
    created_at: datetime | None = None

    model_config = ConfigDict(from_attributes=True)

    @model_validator(mode="before")
    @classmethod
    def extract_fields(cls, data: Any) -> Any:
        if hasattr(data, "id") and hasattr(data, "title"):
            created_at = getattr(data, "created_at", None) or getattr(data, "scheduled_at", None)
            date_val = getattr(data, "date", None) or getattr(data, "parade_date", None)
            if isinstance(date_val, datetime):
                dt = date_val
            elif date_val is not None:
                dt = datetime.combine(date_val, datetime.min.time())
            else:
                dt = datetime.now()

            status_val = getattr(data, "status", "DRAFT")
            if hasattr(status_val, "value"):
                status_val = status_val.value

            return {
                "id": str(data.id),
                "unit_id": str(data.unit_id) if getattr(data, "unit_id", None) else None,
                "squad_id": str(data.squad_id) if getattr(data, "squad_id", None) else None,
                "title": data.title,
                "date": dt,
                "status": str(status_val),
                "created_by_id": str(data.created_by_id)
                if getattr(data, "created_by_id", None)
                else None,
                "created_at": created_at,
            }
        return data


class AttendanceRecordItem(BaseModel):
    """Individual cadet presence status within a submission."""

    cadet_id: str
    status: str
    remarks: str | None = None


class SubmitAttendanceRequest(BaseModel):
    """Payload for squad leader submitting attendance records."""

    squad_id: str | None = None
    records: list[AttendanceRecordItem] = Field(min_length=1)


class ReviewAttendanceRequest(BaseModel):
    """Payload for JUO review step."""

    notes: str | None = None


class ApproveAttendanceRequest(BaseModel):
    """Payload for ANO approval step."""

    notes: str | None = None


class CorrectRecordRequest(BaseModel):
    """Payload to correct an attendance record after locking/approval."""

    status: str
    reason: str = Field(min_length=5, description="Mandatory reason for audit trail")
    remarks: str | None = None


class AttendanceRecordResponse(BaseModel):
    """Individual cadet attendance record response."""

    id: str
    session_id: str | None = None
    sheet_id: str | None = None
    cadet_id: str
    cadet_name: str | None = None
    cadet_number: str | None = None
    status: str
    remarks: str | None = None
    recorded_by_id: str | None = None
    updated_at: datetime | None = None

    model_config = ConfigDict(from_attributes=True)


class ParadeDetailResponse(ParadeResponse):
    """Detailed parade session including all individual cadet records."""

    records: list[AttendanceRecordResponse] = []
