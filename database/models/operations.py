"""Operational & Guardian Portal SQLAlchemy models for CADENCE platform expansion."""

from __future__ import annotations

from datetime import date, datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from database.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from database.models.enums import ExamLevel, Rank, exam_level_enum, rank_enum

if TYPE_CHECKING:
    from database.models.people import CadetProfile, User


# ---------------------------------------------------------------------------
# 1. Camps & Training
# ---------------------------------------------------------------------------


class Camp(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """NCC training/annual camp scheduled by unit or contingent."""

    __tablename__ = "camp"
    __table_args__ = (
        CheckConstraint("end_date >= start_date", name="camp_dates_valid"),
        CheckConstraint("capacity >= 1", name="camp_capacity_positive"),
        CheckConstraint("status IN ('OPEN', 'CLOSED', 'COMPLETED')", name="camp_status_valid"),
    )

    unit_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("unit.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    contingent_id: Mapped[str | None] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey("contingent.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    camp_type: Mapped[str] = mapped_column(String(32), nullable=False, default="ATC")
    location: Mapped[str] = mapped_column(String(255), nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    capacity: Mapped[int] = mapped_column(Integer, nullable=False, default=50)
    eligibility_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    latitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    longitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="OPEN", index=True)
    created_by_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("user.id", ondelete="RESTRICT"), nullable=False
    )

    created_by: Mapped[User] = relationship("User", foreign_keys=[created_by_id])
    applications: Mapped[list[CampApplication]] = relationship(
        "CampApplication", back_populates="camp", cascade="all, delete-orphan"
    )


class CampApplication(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Cadet registration or ANO/CO nomination for a camp."""

    __tablename__ = "camp_application"
    __table_args__ = (
        UniqueConstraint("camp_id", "cadet_id", name="uq_camp_application_camp_cadet"),
        CheckConstraint("mode IN ('REGISTRATION', 'NOMINATION')", name="camp_app_mode_valid"),
        CheckConstraint(
            "status IN ('PENDING_CONSENT', 'APPLIED', 'NOMINATED', 'APPROVED', 'REJECTED', 'ATTENDED', 'CANCELLED')",
            name="camp_app_status_valid",
        ),
    )

    unit_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("unit.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    contingent_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey("contingent.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    camp_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("camp.id", ondelete="CASCADE"), nullable=False, index=True
    )
    cadet_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey("cadet_profile.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    mode: Mapped[str] = mapped_column(String(24), nullable=False, default="REGISTRATION")
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="APPLIED", index=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_by_id: Mapped[str | None] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("user.id", ondelete="SET NULL"), nullable=True
    )
    consent_id: Mapped[str | None] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("consent_record.id", ondelete="SET NULL"), nullable=True
    )

    camp: Mapped[Camp] = relationship("Camp", back_populates="applications")
    cadet: Mapped[CadetProfile] = relationship("CadetProfile", foreign_keys=[cadet_id])
    decided_by: Mapped[User | None] = relationship("User", foreign_keys=[decided_by_id])


class TrainingSession(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Scheduled NCC training session (drill, weapon, map reading, field craft)."""

    __tablename__ = "training_session"

    unit_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("unit.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    contingent_id: Mapped[str | None] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey("contingent.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    company_id: Mapped[str | None] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey("company.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    squad_id: Mapped[str | None] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("squad.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False, default="DRILL")
    topic: Mapped[str | None] = mapped_column(String(255), nullable=True)
    session_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    instructor_name: Mapped[str | None] = mapped_column(String(150), nullable=True)
    location: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_by_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("user.id", ondelete="RESTRICT"), nullable=False
    )

    participations: Mapped[list[TrainingParticipation]] = relationship(
        "TrainingParticipation", back_populates="session", cascade="all, delete-orphan"
    )


class TrainingParticipation(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Per-cadet training attendance and assessment score."""

    __tablename__ = "training_participation"
    __table_args__ = (
        UniqueConstraint("session_id", "cadet_id", name="uq_training_part_session_cadet"),
        CheckConstraint(
            "assessment_score IS NULL OR (assessment_score >= 0 AND assessment_score <= 100)",
            name="training_score_range",
        ),
    )

    unit_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("unit.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    contingent_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey("contingent.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    session_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey("training_session.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    cadet_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey("cadet_profile.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    attended: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    assessment_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    remarks: Mapped[str | None] = mapped_column(Text, nullable=True)
    recorded_by_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("user.id", ondelete="RESTRICT"), nullable=False
    )

    session: Mapped[TrainingSession] = relationship(
        "TrainingSession", back_populates="participations"
    )
    cadet: Mapped[CadetProfile] = relationship("CadetProfile", foreign_keys=[cadet_id])


# ---------------------------------------------------------------------------
# 2. Academics & Examinations
# ---------------------------------------------------------------------------


class AcademicRecord(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Semester academic performance record for a cadet."""

    __tablename__ = "academic_record"
    __table_args__ = (
        UniqueConstraint("cadet_id", "semester", "academic_year", name="uq_acad_cadet_sem_year"),
        CheckConstraint("cgpa >= 0 AND cgpa <= 10", name="acad_cgpa_range"),
        CheckConstraint(
            "attendance_pct >= 0 AND attendance_pct <= 100", name="acad_att_pct_range"
        ),
        CheckConstraint("backlogs >= 0", name="acad_backlogs_non_negative"),
        CheckConstraint("standing IN ('GOOD', 'WATCH', 'AT_RISK')", name="acad_standing_valid"),
    )

    unit_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("unit.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    contingent_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey("contingent.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    cadet_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey("cadet_profile.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    semester: Mapped[str] = mapped_column(String(32), nullable=False)
    academic_year: Mapped[str] = mapped_column(String(32), nullable=False)
    cgpa: Mapped[float] = mapped_column(Float, nullable=False)
    attendance_pct: Mapped[float] = mapped_column(Float, nullable=False, default=75.0)
    backlogs: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    standing: Mapped[str] = mapped_column(String(16), nullable=False, default="GOOD")
    remarks: Mapped[str | None] = mapped_column(Text, nullable=True)
    recorded_by_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("user.id", ondelete="RESTRICT"), nullable=False
    )

    cadet: Mapped[CadetProfile] = relationship("CadetProfile", foreign_keys=[cadet_id])


class ExamRegistration(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Cadet registration for A/B/C NCC certificate examinations."""

    __tablename__ = "exam_registration"
    __table_args__ = (
        UniqueConstraint("cadet_id", "exam_level", "exam_year", name="uq_exam_reg_cadet_lvl_yr"),
        CheckConstraint("status IN ('REGISTERED', 'ADMITTED', 'CANCELLED')", name="exam_reg_st"),
    )

    unit_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("unit.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    contingent_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey("contingent.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    cadet_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey("cadet_profile.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    exam_level: Mapped[ExamLevel] = mapped_column(exam_level_enum, nullable=False)
    exam_year: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="REGISTERED")
    registered_by_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("user.id", ondelete="RESTRICT"), nullable=False
    )

    cadet: Mapped[CadetProfile] = relationship("CadetProfile", foreign_keys=[cadet_id])


class ExamResult(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Official NCC certificate exam score & pass outcome."""

    __tablename__ = "exam_result"
    __table_args__ = (
        UniqueConstraint("cadet_id", "exam_level", "exam_year", name="uq_exam_res_cadet_lvl_yr"),
        CheckConstraint("marks >= 0 AND marks <= 100", name="exam_marks_range"),
    )

    unit_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("unit.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    contingent_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey("contingent.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    registration_id: Mapped[str | None] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey("exam_registration.id", ondelete="SET NULL"),
        nullable=True,
    )
    cadet_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey("cadet_profile.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    exam_level: Mapped[ExamLevel] = mapped_column(exam_level_enum, nullable=False)
    exam_year: Mapped[int] = mapped_column(Integer, nullable=False)
    marks: Mapped[float] = mapped_column(Float, nullable=False)
    grade: Mapped[str] = mapped_column(String(8), nullable=False, default="B")
    passed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    remarks: Mapped[str | None] = mapped_column(Text, nullable=True)
    recorded_by_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("user.id", ondelete="RESTRICT"), nullable=False
    )

    cadet: Mapped[CadetProfile] = relationship("CadetProfile", foreign_keys=[cadet_id])


class Certificate(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Issued NCC certificate (Exam A/B/C, Camp, Achievement, Merit)."""

    __tablename__ = "certificate"

    unit_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("unit.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    contingent_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey("contingent.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    cadet_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey("cadet_profile.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    cert_type: Mapped[str] = mapped_column(String(32), nullable=False, default="EXAM_CERT")
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    certificate_no: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    issued_date: Mapped[date] = mapped_column(Date, nullable=False)
    issuer: Mapped[str] = mapped_column(String(150), nullable=False)
    level: Mapped[str | None] = mapped_column(String(16), nullable=True)
    issued_by_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("user.id", ondelete="RESTRICT"), nullable=False
    )

    cadet: Mapped[CadetProfile] = relationship("CadetProfile", foreign_keys=[cadet_id])


# ---------------------------------------------------------------------------
# 3. Achievements & Promotion Proposals
# ---------------------------------------------------------------------------


class Achievement(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Cadet medal, commendation, competition, or NCC distinction."""

    __tablename__ = "achievement"

    unit_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("unit.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    contingent_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey("contingent.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    cadet_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey("cadet_profile.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False, default="COMMENDATION")
    level: Mapped[str] = mapped_column(String(32), nullable=False, default="UNIT")
    awarded_date: Mapped[date] = mapped_column(Date, nullable=False)
    issuer: Mapped[str] = mapped_column(String(150), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    recorded_by_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("user.id", ondelete="RESTRICT"), nullable=False
    )

    cadet: Mapped[CadetProfile] = relationship("CadetProfile", foreign_keys=[cadet_id])


class PromotionProposal(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Formal rank promotion proposal requiring ANO/CO approval."""

    __tablename__ = "promotion_proposal"
    __table_args__ = (
        CheckConstraint(
            "status IN ('PENDING', 'APPROVED', 'REJECTED')",
            name="promo_status_valid",
        ),
    )

    unit_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("unit.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    contingent_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey("contingent.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    cadet_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey("cadet_profile.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    from_rank: Mapped[Rank] = mapped_column(rank_enum, nullable=False)
    to_rank: Mapped[Rank] = mapped_column(rank_enum, nullable=False)
    proposed_by_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("user.id", ondelete="RESTRICT"), nullable=False
    )
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="PENDING", index=True)
    decided_by_id: Mapped[str | None] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("user.id", ondelete="SET NULL"), nullable=True
    )
    decision_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    cadet: Mapped[CadetProfile] = relationship("CadetProfile", foreign_keys=[cadet_id])
    proposed_by: Mapped[User] = relationship("User", foreign_keys=[proposed_by_id])
    decided_by: Mapped[User | None] = relationship("User", foreign_keys=[decided_by_id])


# ---------------------------------------------------------------------------
# 4. Events & Community Service
# ---------------------------------------------------------------------------


class Event(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """NCC event (ceremony, seminar, competition, parade)."""

    __tablename__ = "event"

    unit_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("unit.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    contingent_id: Mapped[str | None] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey("contingent.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False, default="CEREMONY")
    event_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    location: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    capacity: Mapped[int] = mapped_column(Integer, nullable=False, default=100)
    created_by_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("user.id", ondelete="RESTRICT"), nullable=False
    )

    registrations: Mapped[list[EventRegistration]] = relationship(
        "EventRegistration", back_populates="event", cascade="all, delete-orphan"
    )


class EventRegistration(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Cadet registration & attendance status for an Event."""

    __tablename__ = "event_registration"
    __table_args__ = (
        UniqueConstraint("event_id", "cadet_id", name="uq_event_reg_event_cadet"),
        CheckConstraint(
            "status IN ('REGISTERED', 'ATTENDED', 'CANCELLED')", name="event_reg_status_valid"
        ),
    )

    unit_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("unit.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    contingent_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey("contingent.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    event_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("event.id", ondelete="CASCADE"), nullable=False, index=True
    )
    cadet_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey("cadet_profile.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="REGISTERED")

    event: Mapped[Event] = relationship("Event", back_populates="registrations")
    cadet: Mapped[CadetProfile] = relationship("CadetProfile", foreign_keys=[cadet_id])


class ServiceActivity(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Social Service & Community Development (SSCD) activity."""

    __tablename__ = "service_activity"
    __table_args__ = (CheckConstraint("default_hours > 0", name="service_default_hours_pos"),)

    unit_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("unit.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    contingent_id: Mapped[str | None] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey("contingent.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    activity_type: Mapped[str] = mapped_column(String(32), nullable=False, default="AWARENESS")
    activity_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    location: Mapped[str] = mapped_column(String(200), nullable=False)
    default_hours: Mapped[float] = mapped_column(Float, nullable=False, default=4.0)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("user.id", ondelete="RESTRICT"), nullable=False
    )

    participations: Mapped[list[ServiceParticipation]] = relationship(
        "ServiceParticipation", back_populates="activity", cascade="all, delete-orphan"
    )


class ServiceParticipation(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Per-cadet community service hours & verification record."""

    __tablename__ = "service_participation"
    __table_args__ = (
        UniqueConstraint("activity_id", "cadet_id", name="uq_service_part_act_cadet"),
        CheckConstraint("hours > 0", name="service_hours_positive"),
    )

    unit_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("unit.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    contingent_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey("contingent.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    activity_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey("service_activity.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    cadet_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey("cadet_profile.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    hours: Mapped[float] = mapped_column(Float, nullable=False, default=4.0)
    verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    verified_by_id: Mapped[str | None] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("user.id", ondelete="SET NULL"), nullable=True
    )
    remarks: Mapped[str | None] = mapped_column(Text, nullable=True)

    activity: Mapped[ServiceActivity] = relationship(
        "ServiceActivity", back_populates="participations"
    )
    cadet: Mapped[CadetProfile] = relationship("CadetProfile", foreign_keys=[cadet_id])


# ---------------------------------------------------------------------------
# 5. Stores & Inventory
# ---------------------------------------------------------------------------


class InventoryItem(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Uniform, kit, or equipment stock item managed by Quartermaster/ANO/CO."""

    __tablename__ = "inventory_item"
    __table_args__ = (
        CheckConstraint("total_qty >= 0", name="inv_total_non_neg"),
        CheckConstraint("available_qty >= 0", name="inv_avail_non_neg"),
        CheckConstraint("available_qty <= total_qty", name="inv_avail_lte_total"),
        CheckConstraint("low_stock_threshold >= 0", name="inv_threshold_non_neg"),
    )

    unit_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("unit.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    contingent_id: Mapped[str | None] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey("contingent.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    item_name: Mapped[str] = mapped_column(String(150), nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False, default="UNIFORM")
    size: Mapped[str | None] = mapped_column(String(32), nullable=True)
    total_qty: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    available_qty: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    low_stock_threshold: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    created_by_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("user.id", ondelete="RESTRICT"), nullable=False
    )

    issues: Mapped[list[InventoryIssue]] = relationship(
        "InventoryIssue", back_populates="item", cascade="all, delete-orphan"
    )


class InventoryIssue(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Issue/return record of an InventoryItem to a cadet."""

    __tablename__ = "inventory_issue"
    __table_args__ = (
        CheckConstraint("quantity >= 1", name="inv_issue_qty_positive"),
        CheckConstraint(
            "status IN ('ISSUED', 'RETURNED', 'LOST')", name="inv_issue_status_valid"
        ),
    )

    unit_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("unit.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    contingent_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey("contingent.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    item_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey("inventory_item.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    cadet_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey("cadet_profile.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    quantity: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    issued_by_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("user.id", ondelete="RESTRICT"), nullable=False
    )
    issued_date: Mapped[date] = mapped_column(Date, nullable=False)
    returned_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="ISSUED", index=True)
    remarks: Mapped[str | None] = mapped_column(Text, nullable=True)

    item: Mapped[InventoryItem] = relationship("InventoryItem", back_populates="issues")
    cadet: Mapped[CadetProfile] = relationship("CadetProfile", foreign_keys=[cadet_id])


# ---------------------------------------------------------------------------
# 6. Discipline & Welfare / Grievances
# ---------------------------------------------------------------------------


class DisciplineRecord(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Confidential disciplinary/conduct record restricted to cadet, ANO, and CO."""

    __tablename__ = "discipline_record"

    unit_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("unit.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    contingent_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey("contingent.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    cadet_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey("cadet_profile.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    record_type: Mapped[str] = mapped_column(String(32), nullable=False, default="WARNING")
    incident_date: Mapped[date] = mapped_column(Date, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    action_taken: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    recorded_by_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("user.id", ondelete="RESTRICT"), nullable=False
    )

    cadet: Mapped[CadetProfile] = relationship("CadetProfile", foreign_keys=[cadet_id])


class WelfareRequest(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Confidential cadet welfare request or grievance with officer assignment."""

    __tablename__ = "welfare_request"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('WELFARE', 'GRIEVANCE', 'MEDICAL_SUPPORT')", name="welfare_kind_valid"
        ),
        CheckConstraint(
            "status IN ('OPEN', 'ASSIGNED', 'IN_REVIEW', 'RESOLVED', 'CLOSED')",
            name="welfare_status_valid",
        ),
    )

    unit_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("unit.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    contingent_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey("contingent.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    cadet_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey("cadet_profile.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    kind: Mapped[str] = mapped_column(String(24), nullable=False, default="WELFARE")
    subject: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="OPEN", index=True)
    assigned_to_id: Mapped[str | None] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("user.id", ondelete="SET NULL"), nullable=True, index=True
    )
    resolution_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("user.id", ondelete="RESTRICT"), nullable=False
    )

    cadet: Mapped[CadetProfile] = relationship("CadetProfile", foreign_keys=[cadet_id])
    assigned_to: Mapped[User | None] = relationship("User", foreign_keys=[assigned_to_id])


# ---------------------------------------------------------------------------
# 7. Parent / Guardian Portal
# ---------------------------------------------------------------------------


class GuardianLink(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Explicit admin-verified link between a PARENT user and a CadetProfile."""

    __tablename__ = "guardian_link"
    __table_args__ = (
        UniqueConstraint("parent_user_id", "cadet_id", name="uq_guardian_link_parent_cadet"),
    )

    unit_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("unit.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    contingent_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey("contingent.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    parent_user_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True
    )
    cadet_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey("cadet_profile.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    relationship_label: Mapped[str] = mapped_column(String(32), nullable=False, default="GUARDIAN")
    verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    linked_by_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("user.id", ondelete="RESTRICT"), nullable=False
    )

    parent_user: Mapped[User] = relationship("User", foreign_keys=[parent_user_id])
    cadet: Mapped[CadetProfile] = relationship("CadetProfile", foreign_keys=[cadet_id])


class VisibilitySetting(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Per-section parent visibility configuration respecting adult-cadet (18+) autonomy."""

    __tablename__ = "visibility_setting"
    __table_args__ = (
        UniqueConstraint("cadet_id", "section", name="uq_visibility_cadet_section"),
        CheckConstraint("level IN ('HIDDEN', 'SUMMARY', 'FULL')", name="vis_level_valid"),
        CheckConstraint("ceiling IN ('HIDDEN', 'SUMMARY', 'FULL')", name="vis_ceiling_valid"),
    )

    unit_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("unit.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    contingent_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey("contingent.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    cadet_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey("cadet_profile.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    section: Mapped[str] = mapped_column(String(32), nullable=False)
    level: Mapped[str] = mapped_column(String(16), nullable=False, default="SUMMARY")
    ceiling: Mapped[str] = mapped_column(String(16), nullable=False, default="FULL")
    updated_by_id: Mapped[str | None] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("user.id", ondelete="SET NULL"), nullable=True
    )

    cadet: Mapped[CadetProfile] = relationship("CadetProfile", foreign_keys=[cadet_id])


class ConsentRecord(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Explicit parent/guardian consent record (for camp participation, travel, etc.)."""

    __tablename__ = "consent_record"
    __table_args__ = (
        CheckConstraint(
            "status IN ('PENDING', 'APPROVED', 'DECLINED')", name="consent_status_valid"
        ),
    )

    unit_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("unit.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    contingent_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey("contingent.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    cadet_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey("cadet_profile.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    parent_user_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True
    )
    consent_type: Mapped[str] = mapped_column(String(32), nullable=False, default="CAMP")
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    details: Mapped[str | None] = mapped_column(Text, nullable=True)
    deadline: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="PENDING", index=True)
    response_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    responded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    requested_by_id: Mapped[str | None] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("user.id", ondelete="SET NULL"), nullable=True
    )

    cadet: Mapped[CadetProfile] = relationship("CadetProfile", foreign_keys=[cadet_id])
    parent_user: Mapped[User] = relationship("User", foreign_keys=[parent_user_id])


__all__ = [
    "AcademicRecord",
    "Achievement",
    "Camp",
    "CampApplication",
    "Certificate",
    "ConsentRecord",
    "DisciplineRecord",
    "Event",
    "EventRegistration",
    "ExamRegistration",
    "ExamResult",
    "GuardianLink",
    "InventoryIssue",
    "InventoryItem",
    "PromotionProposal",
    "ServiceActivity",
    "ServiceParticipation",
    "TrainingParticipation",
    "TrainingSession",
    "VisibilitySetting",
    "WelfareRequest",
]
