"""Pydantic schemas for Academics, Exams, and Certificates."""

from __future__ import annotations

from datetime import date

from database.models.enums import ExamLevel
from pydantic import BaseModel, Field


class AcademicRecordRequest(BaseModel):
    cadet_id: str
    semester: str = Field(min_length=1, max_length=32)
    academic_year: str = Field(min_length=4, max_length=32)
    cgpa: float = Field(ge=0.0, le=10.0)
    attendance_pct: float = Field(default=75.0, ge=0.0, le=100.0)
    backlogs: int = Field(default=0, ge=0, le=20)
    remarks: str | None = None


class ExamRegisterRequest(BaseModel):
    cadet_id: str | None = None
    exam_level: ExamLevel
    exam_year: int = Field(default=2026, ge=2020, le=2035)


class ExamResultRequest(BaseModel):
    cadet_id: str
    exam_level: ExamLevel
    exam_year: int = Field(default=2026, ge=2020, le=2035)
    marks: float = Field(ge=0.0, le=100.0)
    remarks: str | None = None
    issue_certificate: bool = True


class CertificateIssueRequest(BaseModel):
    cadet_id: str
    cert_type: str = Field(default="MERIT", max_length=32)
    title: str = Field(min_length=3, max_length=200)
    issued_date: date | None = None
    issuer: str = Field(default="NCC Battalion HQ", min_length=2, max_length=150)
    level: str | None = None
