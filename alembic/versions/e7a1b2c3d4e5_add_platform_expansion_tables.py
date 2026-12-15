"""add platform expansion tables and parent role

Revision ID: e7a1b2c3d4e5
Revises: c33f0a65cdf3
Create Date: 2026-12-15 00:30:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "e7a1b2c3d4e5"
down_revision: str | None = "c33f0a65cdf3"
branch_labels: tuple[str, ...] | None = None
depends_on: str | None = None


def _exam_level_type():
    return sa.Enum("A", "B", "C", name="exam_level_enum").with_variant(
        postgresql.ENUM("A", "B", "C", name="exam_level_enum", create_type=False),
        "postgresql",
    )


def _rank_type():
    vals = ("CADET", "LCPL", "CPL", "SGT", "CQMS", "CSM", "JUO", "SUO", "OFFICER")
    return sa.Enum(*vals, name="rank_enum").with_variant(
        postgresql.ENUM(*vals, name="rank_enum", create_type=False),
        "postgresql",
    )


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        with op.get_context().autocommit_block():
            op.execute("ALTER TYPE role_enum ADD VALUE IF NOT EXISTS 'PARENT'")

    op.add_column("cadet_profile", sa.Column("date_of_birth", sa.Date(), nullable=True))

    # 1. Parent Portal base tables (consent_record created before camp_application FK)
    op.create_table(
        "guardian_link",
        sa.Column("unit_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("contingent_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("parent_user_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("cadet_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("relationship_label", sa.String(length=32), nullable=False),
        sa.Column("verified", sa.Boolean(), nullable=False),
        sa.Column("linked_by_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["cadet_id"], ["cadet_profile.id"], name=op.f("fk_guardian_link_cadet_id_cadet_profile"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["contingent_id"], ["contingent.id"], name=op.f("fk_guardian_link_contingent_id_contingent"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["linked_by_id"], ["user.id"], name=op.f("fk_guardian_link_linked_by_id_user"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["parent_user_id"], ["user.id"], name=op.f("fk_guardian_link_parent_user_id_user"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["unit_id"], ["unit.id"], name=op.f("fk_guardian_link_unit_id_unit"), ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_guardian_link")),
        sa.UniqueConstraint("parent_user_id", "cadet_id", name="uq_guardian_link_parent_cadet"),
    )
    op.create_index(op.f("ix_guardian_link_cadet_id"), "guardian_link", ["cadet_id"], unique=False)
    op.create_index(op.f("ix_guardian_link_contingent_id"), "guardian_link", ["contingent_id"], unique=False)
    op.create_index(op.f("ix_guardian_link_parent_user_id"), "guardian_link", ["parent_user_id"], unique=False)
    op.create_index(op.f("ix_guardian_link_unit_id"), "guardian_link", ["unit_id"], unique=False)

    op.create_table(
        "visibility_setting",
        sa.Column("unit_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("contingent_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("cadet_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("section", sa.String(length=32), nullable=False),
        sa.Column("level", sa.String(length=16), nullable=False),
        sa.Column("ceiling", sa.String(length=16), nullable=False),
        sa.Column("updated_by_id", sa.Uuid(as_uuid=False), nullable=True),
        sa.Column("id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("ceiling IN ('HIDDEN', 'SUMMARY', 'FULL')", name=op.f("ck_visibility_setting_vis_ceiling_valid")),
        sa.CheckConstraint("level IN ('HIDDEN', 'SUMMARY', 'FULL')", name=op.f("ck_visibility_setting_vis_level_valid")),
        sa.ForeignKeyConstraint(["cadet_id"], ["cadet_profile.id"], name=op.f("fk_visibility_setting_cadet_id_cadet_profile"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["contingent_id"], ["contingent.id"], name=op.f("fk_visibility_setting_contingent_id_contingent"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["unit_id"], ["unit.id"], name=op.f("fk_visibility_setting_unit_id_unit"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["updated_by_id"], ["user.id"], name=op.f("fk_visibility_setting_updated_by_id_user"), ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_visibility_setting")),
        sa.UniqueConstraint("cadet_id", "section", name="uq_visibility_cadet_section"),
    )
    op.create_index(op.f("ix_visibility_setting_cadet_id"), "visibility_setting", ["cadet_id"], unique=False)
    op.create_index(op.f("ix_visibility_setting_contingent_id"), "visibility_setting", ["contingent_id"], unique=False)
    op.create_index(op.f("ix_visibility_setting_unit_id"), "visibility_setting", ["unit_id"], unique=False)

    op.create_table(
        "consent_record",
        sa.Column("unit_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("contingent_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("cadet_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("parent_user_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("consent_type", sa.String(length=32), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("details", sa.Text(), nullable=True),
        sa.Column("deadline", sa.Date(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("response_notes", sa.Text(), nullable=True),
        sa.Column("responded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("requested_by_id", sa.Uuid(as_uuid=False), nullable=True),
        sa.Column("id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("status IN ('PENDING', 'APPROVED', 'DECLINED')", name=op.f("ck_consent_record_consent_status_valid")),
        sa.ForeignKeyConstraint(["cadet_id"], ["cadet_profile.id"], name=op.f("fk_consent_record_cadet_id_cadet_profile"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["contingent_id"], ["contingent.id"], name=op.f("fk_consent_record_contingent_id_contingent"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["parent_user_id"], ["user.id"], name=op.f("fk_consent_record_parent_user_id_user"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["requested_by_id"], ["user.id"], name=op.f("fk_consent_record_requested_by_id_user"), ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["unit_id"], ["unit.id"], name=op.f("fk_consent_record_unit_id_unit"), ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_consent_record")),
    )
    op.create_index(op.f("ix_consent_record_cadet_id"), "consent_record", ["cadet_id"], unique=False)
    op.create_index(op.f("ix_consent_record_contingent_id"), "consent_record", ["contingent_id"], unique=False)
    op.create_index(op.f("ix_consent_record_parent_user_id"), "consent_record", ["parent_user_id"], unique=False)
    op.create_index(op.f("ix_consent_record_status"), "consent_record", ["status"], unique=False)
    op.create_index(op.f("ix_consent_record_unit_id"), "consent_record", ["unit_id"], unique=False)

    # 2. Camps & Training
    op.create_table(
        "camp",
        sa.Column("unit_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("contingent_id", sa.Uuid(as_uuid=False), nullable=True),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("camp_type", sa.String(length=32), nullable=False),
        sa.Column("location", sa.String(length=255), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=False),
        sa.Column("capacity", sa.Integer(), nullable=False),
        sa.Column("eligibility_notes", sa.Text(), nullable=True),
        sa.Column("latitude", sa.Float(), nullable=True),
        sa.Column("longitude", sa.Float(), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("created_by_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("capacity >= 1", name=op.f("ck_camp_camp_capacity_positive")),
        sa.CheckConstraint("end_date >= start_date", name=op.f("ck_camp_camp_dates_valid")),
        sa.CheckConstraint("status IN ('OPEN', 'CLOSED', 'COMPLETED')", name=op.f("ck_camp_camp_status_valid")),
        sa.ForeignKeyConstraint(["contingent_id"], ["contingent.id"], name=op.f("fk_camp_contingent_id_contingent"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by_id"], ["user.id"], name=op.f("fk_camp_created_by_id_user"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["unit_id"], ["unit.id"], name=op.f("fk_camp_unit_id_unit"), ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_camp")),
    )
    op.create_index(op.f("ix_camp_contingent_id"), "camp", ["contingent_id"], unique=False)
    op.create_index(op.f("ix_camp_start_date"), "camp", ["start_date"], unique=False)
    op.create_index(op.f("ix_camp_status"), "camp", ["status"], unique=False)
    op.create_index(op.f("ix_camp_unit_id"), "camp", ["unit_id"], unique=False)

    op.create_table(
        "camp_application",
        sa.Column("unit_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("contingent_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("camp_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("cadet_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("mode", sa.String(length=24), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("decided_by_id", sa.Uuid(as_uuid=False), nullable=True),
        sa.Column("consent_id", sa.Uuid(as_uuid=False), nullable=True),
        sa.Column("id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("mode IN ('REGISTRATION', 'NOMINATION')", name=op.f("ck_camp_application_camp_app_mode_valid")),
        sa.CheckConstraint("status IN ('PENDING_CONSENT', 'APPLIED', 'NOMINATED', 'APPROVED', 'REJECTED', 'ATTENDED', 'CANCELLED')", name=op.f("ck_camp_application_camp_app_status_valid")),
        sa.ForeignKeyConstraint(["cadet_id"], ["cadet_profile.id"], name=op.f("fk_camp_application_cadet_id_cadet_profile"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["camp_id"], ["camp.id"], name=op.f("fk_camp_application_camp_id_camp"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["consent_id"], ["consent_record.id"], name=op.f("fk_camp_application_consent_id_consent_record"), ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["contingent_id"], ["contingent.id"], name=op.f("fk_camp_application_contingent_id_contingent"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["decided_by_id"], ["user.id"], name=op.f("fk_camp_application_decided_by_id_user"), ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["unit_id"], ["unit.id"], name=op.f("fk_camp_application_unit_id_unit"), ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_camp_application")),
        sa.UniqueConstraint("camp_id", "cadet_id", name="uq_camp_application_camp_cadet"),
    )
    op.create_index(op.f("ix_camp_application_cadet_id"), "camp_application", ["cadet_id"], unique=False)
    op.create_index(op.f("ix_camp_application_camp_id"), "camp_application", ["camp_id"], unique=False)
    op.create_index(op.f("ix_camp_application_contingent_id"), "camp_application", ["contingent_id"], unique=False)
    op.create_index(op.f("ix_camp_application_status"), "camp_application", ["status"], unique=False)
    op.create_index(op.f("ix_camp_application_unit_id"), "camp_application", ["unit_id"], unique=False)

    op.create_table(
        "training_session",
        sa.Column("unit_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("contingent_id", sa.Uuid(as_uuid=False), nullable=True),
        sa.Column("company_id", sa.Uuid(as_uuid=False), nullable=True),
        sa.Column("squad_id", sa.Uuid(as_uuid=False), nullable=True),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("category", sa.String(length=32), nullable=False),
        sa.Column("topic", sa.String(length=255), nullable=True),
        sa.Column("session_date", sa.Date(), nullable=False),
        sa.Column("instructor_name", sa.String(length=150), nullable=True),
        sa.Column("location", sa.String(length=200), nullable=True),
        sa.Column("created_by_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["company.id"], name=op.f("fk_training_session_company_id_company"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["contingent_id"], ["contingent.id"], name=op.f("fk_training_session_contingent_id_contingent"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by_id"], ["user.id"], name=op.f("fk_training_session_created_by_id_user"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["squad_id"], ["squad.id"], name=op.f("fk_training_session_squad_id_squad"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["unit_id"], ["unit.id"], name=op.f("fk_training_session_unit_id_unit"), ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_training_session")),
    )
    op.create_index(op.f("ix_training_session_company_id"), "training_session", ["company_id"], unique=False)
    op.create_index(op.f("ix_training_session_contingent_id"), "training_session", ["contingent_id"], unique=False)
    op.create_index(op.f("ix_training_session_session_date"), "training_session", ["session_date"], unique=False)
    op.create_index(op.f("ix_training_session_squad_id"), "training_session", ["squad_id"], unique=False)
    op.create_index(op.f("ix_training_session_unit_id"), "training_session", ["unit_id"], unique=False)

    op.create_table(
        "training_participation",
        sa.Column("unit_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("contingent_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("session_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("cadet_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("attended", sa.Boolean(), nullable=False),
        sa.Column("assessment_score", sa.Float(), nullable=True),
        sa.Column("remarks", sa.Text(), nullable=True),
        sa.Column("recorded_by_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("assessment_score IS NULL OR (assessment_score >= 0 AND assessment_score <= 100)", name=op.f("ck_training_participation_training_score_range")),
        sa.ForeignKeyConstraint(["cadet_id"], ["cadet_profile.id"], name=op.f("fk_training_participation_cadet_id_cadet_profile"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["contingent_id"], ["contingent.id"], name=op.f("fk_training_participation_contingent_id_contingent"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["recorded_by_id"], ["user.id"], name=op.f("fk_training_participation_recorded_by_id_user"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["session_id"], ["training_session.id"], name=op.f("fk_training_participation_session_id_training_session"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["unit_id"], ["unit.id"], name=op.f("fk_training_participation_unit_id_unit"), ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_training_participation")),
        sa.UniqueConstraint("session_id", "cadet_id", name="uq_training_part_session_cadet"),
    )
    op.create_index(op.f("ix_training_participation_cadet_id"), "training_participation", ["cadet_id"], unique=False)
    op.create_index(op.f("ix_training_participation_contingent_id"), "training_participation", ["contingent_id"], unique=False)
    op.create_index(op.f("ix_training_participation_session_id"), "training_participation", ["session_id"], unique=False)
    op.create_index(op.f("ix_training_participation_unit_id"), "training_participation", ["unit_id"], unique=False)

    # 3. Academics & Examinations & Certificates
    op.create_table(
        "academic_record",
        sa.Column("unit_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("contingent_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("cadet_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("semester", sa.String(length=32), nullable=False),
        sa.Column("academic_year", sa.String(length=32), nullable=False),
        sa.Column("cgpa", sa.Float(), nullable=False),
        sa.Column("attendance_pct", sa.Float(), nullable=False),
        sa.Column("backlogs", sa.Integer(), nullable=False),
        sa.Column("standing", sa.String(length=16), nullable=False),
        sa.Column("remarks", sa.Text(), nullable=True),
        sa.Column("recorded_by_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("attendance_pct >= 0 AND attendance_pct <= 100", name=op.f("ck_academic_record_acad_att_pct_range")),
        sa.CheckConstraint("backlogs >= 0", name=op.f("ck_academic_record_acad_backlogs_non_negative")),
        sa.CheckConstraint("cgpa >= 0 AND cgpa <= 10", name=op.f("ck_academic_record_acad_cgpa_range")),
        sa.CheckConstraint("standing IN ('GOOD', 'WATCH', 'AT_RISK')", name=op.f("ck_academic_record_acad_standing_valid")),
        sa.ForeignKeyConstraint(["cadet_id"], ["cadet_profile.id"], name=op.f("fk_academic_record_cadet_id_cadet_profile"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["contingent_id"], ["contingent.id"], name=op.f("fk_academic_record_contingent_id_contingent"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["recorded_by_id"], ["user.id"], name=op.f("fk_academic_record_recorded_by_id_user"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["unit_id"], ["unit.id"], name=op.f("fk_academic_record_unit_id_unit"), ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_academic_record")),
        sa.UniqueConstraint("cadet_id", "semester", "academic_year", name="uq_acad_cadet_sem_year"),
    )
    op.create_index(op.f("ix_academic_record_cadet_id"), "academic_record", ["cadet_id"], unique=False)
    op.create_index(op.f("ix_academic_record_contingent_id"), "academic_record", ["contingent_id"], unique=False)
    op.create_index(op.f("ix_academic_record_unit_id"), "academic_record", ["unit_id"], unique=False)

    op.create_table(
        "exam_registration",
        sa.Column("unit_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("contingent_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("cadet_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("exam_level", _exam_level_type(), nullable=False),
        sa.Column("exam_year", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("registered_by_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("status IN ('REGISTERED', 'ADMITTED', 'CANCELLED')", name=op.f("ck_exam_registration_exam_reg_st")),
        sa.ForeignKeyConstraint(["cadet_id"], ["cadet_profile.id"], name=op.f("fk_exam_registration_cadet_id_cadet_profile"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["contingent_id"], ["contingent.id"], name=op.f("fk_exam_registration_contingent_id_contingent"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["registered_by_id"], ["user.id"], name=op.f("fk_exam_registration_registered_by_id_user"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["unit_id"], ["unit.id"], name=op.f("fk_exam_registration_unit_id_unit"), ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_exam_registration")),
        sa.UniqueConstraint("cadet_id", "exam_level", "exam_year", name="uq_exam_reg_cadet_lvl_yr"),
    )
    op.create_index(op.f("ix_exam_registration_cadet_id"), "exam_registration", ["cadet_id"], unique=False)
    op.create_index(op.f("ix_exam_registration_contingent_id"), "exam_registration", ["contingent_id"], unique=False)
    op.create_index(op.f("ix_exam_registration_unit_id"), "exam_registration", ["unit_id"], unique=False)

    op.create_table(
        "exam_result",
        sa.Column("unit_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("contingent_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("registration_id", sa.Uuid(as_uuid=False), nullable=True),
        sa.Column("cadet_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("exam_level", _exam_level_type(), nullable=False),
        sa.Column("exam_year", sa.Integer(), nullable=False),
        sa.Column("marks", sa.Float(), nullable=False),
        sa.Column("grade", sa.String(length=8), nullable=False),
        sa.Column("passed", sa.Boolean(), nullable=False),
        sa.Column("remarks", sa.Text(), nullable=True),
        sa.Column("recorded_by_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("marks >= 0 AND marks <= 100", name=op.f("ck_exam_result_exam_marks_range")),
        sa.ForeignKeyConstraint(["cadet_id"], ["cadet_profile.id"], name=op.f("fk_exam_result_cadet_id_cadet_profile"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["contingent_id"], ["contingent.id"], name=op.f("fk_exam_result_contingent_id_contingent"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["recorded_by_id"], ["user.id"], name=op.f("fk_exam_result_recorded_by_id_user"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["registration_id"], ["exam_registration.id"], name=op.f("fk_exam_result_registration_id_exam_registration"), ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["unit_id"], ["unit.id"], name=op.f("fk_exam_result_unit_id_unit"), ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_exam_result")),
        sa.UniqueConstraint("cadet_id", "exam_level", "exam_year", name="uq_exam_res_cadet_lvl_yr"),
    )
    op.create_index(op.f("ix_exam_result_cadet_id"), "exam_result", ["cadet_id"], unique=False)
    op.create_index(op.f("ix_exam_result_contingent_id"), "exam_result", ["contingent_id"], unique=False)
    op.create_index(op.f("ix_exam_result_unit_id"), "exam_result", ["unit_id"], unique=False)

    op.create_table(
        "certificate",
        sa.Column("unit_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("contingent_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("cadet_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("cert_type", sa.String(length=32), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("certificate_no", sa.String(length=64), nullable=False),
        sa.Column("issued_date", sa.Date(), nullable=False),
        sa.Column("issuer", sa.String(length=150), nullable=False),
        sa.Column("level", sa.String(length=16), nullable=True),
        sa.Column("issued_by_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["cadet_id"], ["cadet_profile.id"], name=op.f("fk_certificate_cadet_id_cadet_profile"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["contingent_id"], ["contingent.id"], name=op.f("fk_certificate_contingent_id_contingent"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["issued_by_id"], ["user.id"], name=op.f("fk_certificate_issued_by_id_user"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["unit_id"], ["unit.id"], name=op.f("fk_certificate_unit_id_unit"), ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_certificate")),
        sa.UniqueConstraint("certificate_no", name=op.f("uq_certificate_certificate_no")),
    )
    op.create_index(op.f("ix_certificate_cadet_id"), "certificate", ["cadet_id"], unique=False)
    op.create_index(op.f("ix_certificate_contingent_id"), "certificate", ["contingent_id"], unique=False)
    op.create_index(op.f("ix_certificate_unit_id"), "certificate", ["unit_id"], unique=False)

    # 4. Achievements & Promotions
    op.create_table(
        "achievement",
        sa.Column("unit_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("contingent_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("cadet_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("category", sa.String(length=32), nullable=False),
        sa.Column("level", sa.String(length=32), nullable=False),
        sa.Column("awarded_date", sa.Date(), nullable=False),
        sa.Column("issuer", sa.String(length=150), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("recorded_by_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["cadet_id"], ["cadet_profile.id"], name=op.f("fk_achievement_cadet_id_cadet_profile"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["contingent_id"], ["contingent.id"], name=op.f("fk_achievement_contingent_id_contingent"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["recorded_by_id"], ["user.id"], name=op.f("fk_achievement_recorded_by_id_user"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["unit_id"], ["unit.id"], name=op.f("fk_achievement_unit_id_unit"), ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_achievement")),
    )
    op.create_index(op.f("ix_achievement_cadet_id"), "achievement", ["cadet_id"], unique=False)
    op.create_index(op.f("ix_achievement_contingent_id"), "achievement", ["contingent_id"], unique=False)
    op.create_index(op.f("ix_achievement_unit_id"), "achievement", ["unit_id"], unique=False)

    op.create_table(
        "promotion_proposal",
        sa.Column("unit_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("contingent_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("cadet_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("from_rank", _rank_type(), nullable=False),
        sa.Column("to_rank", _rank_type(), nullable=False),
        sa.Column("proposed_by_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("decided_by_id", sa.Uuid(as_uuid=False), nullable=True),
        sa.Column("decision_notes", sa.Text(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("status IN ('PENDING', 'APPROVED', 'REJECTED')", name=op.f("ck_promotion_proposal_promo_status_valid")),
        sa.ForeignKeyConstraint(["cadet_id"], ["cadet_profile.id"], name=op.f("fk_promotion_proposal_cadet_id_cadet_profile"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["contingent_id"], ["contingent.id"], name=op.f("fk_promotion_proposal_contingent_id_contingent"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["decided_by_id"], ["user.id"], name=op.f("fk_promotion_proposal_decided_by_id_user"), ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["proposed_by_id"], ["user.id"], name=op.f("fk_promotion_proposal_proposed_by_id_user"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["unit_id"], ["unit.id"], name=op.f("fk_promotion_proposal_unit_id_unit"), ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_promotion_proposal")),
    )
    op.create_index(op.f("ix_promotion_proposal_cadet_id"), "promotion_proposal", ["cadet_id"], unique=False)
    op.create_index(op.f("ix_promotion_proposal_contingent_id"), "promotion_proposal", ["contingent_id"], unique=False)
    op.create_index(op.f("ix_promotion_proposal_status"), "promotion_proposal", ["status"], unique=False)
    op.create_index(op.f("ix_promotion_proposal_unit_id"), "promotion_proposal", ["unit_id"], unique=False)

    # 5. Events & Community Service
    op.create_table(
        "event",
        sa.Column("unit_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("contingent_id", sa.Uuid(as_uuid=False), nullable=True),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        sa.Column("event_date", sa.Date(), nullable=False),
        sa.Column("location", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("capacity", sa.Integer(), nullable=False),
        sa.Column("created_by_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["contingent_id"], ["contingent.id"], name=op.f("fk_event_contingent_id_contingent"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by_id"], ["user.id"], name=op.f("fk_event_created_by_id_user"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["unit_id"], ["unit.id"], name=op.f("fk_event_unit_id_unit"), ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_event")),
    )
    op.create_index(op.f("ix_event_contingent_id"), "event", ["contingent_id"], unique=False)
    op.create_index(op.f("ix_event_event_date"), "event", ["event_date"], unique=False)
    op.create_index(op.f("ix_event_unit_id"), "event", ["unit_id"], unique=False)

    op.create_table(
        "event_registration",
        sa.Column("unit_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("contingent_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("event_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("cadet_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("status IN ('REGISTERED', 'ATTENDED', 'CANCELLED')", name=op.f("ck_event_registration_event_reg_status_valid")),
        sa.ForeignKeyConstraint(["cadet_id"], ["cadet_profile.id"], name=op.f("fk_event_registration_cadet_id_cadet_profile"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["contingent_id"], ["contingent.id"], name=op.f("fk_event_registration_contingent_id_contingent"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["event_id"], ["event.id"], name=op.f("fk_event_registration_event_id_event"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["unit_id"], ["unit.id"], name=op.f("fk_event_registration_unit_id_unit"), ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_event_registration")),
        sa.UniqueConstraint("event_id", "cadet_id", name="uq_event_reg_event_cadet"),
    )
    op.create_index(op.f("ix_event_registration_cadet_id"), "event_registration", ["cadet_id"], unique=False)
    op.create_index(op.f("ix_event_registration_contingent_id"), "event_registration", ["contingent_id"], unique=False)
    op.create_index(op.f("ix_event_registration_event_id"), "event_registration", ["event_id"], unique=False)
    op.create_index(op.f("ix_event_registration_unit_id"), "event_registration", ["unit_id"], unique=False)

    op.create_table(
        "service_activity",
        sa.Column("unit_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("contingent_id", sa.Uuid(as_uuid=False), nullable=True),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("activity_type", sa.String(length=32), nullable=False),
        sa.Column("activity_date", sa.Date(), nullable=False),
        sa.Column("location", sa.String(length=200), nullable=False),
        sa.Column("default_hours", sa.Float(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("created_by_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("default_hours > 0", name=op.f("ck_service_activity_service_default_hours_pos")),
        sa.ForeignKeyConstraint(["contingent_id"], ["contingent.id"], name=op.f("fk_service_activity_contingent_id_contingent"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by_id"], ["user.id"], name=op.f("fk_service_activity_created_by_id_user"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["unit_id"], ["unit.id"], name=op.f("fk_service_activity_unit_id_unit"), ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_service_activity")),
    )
    op.create_index(op.f("ix_service_activity_activity_date"), "service_activity", ["activity_date"], unique=False)
    op.create_index(op.f("ix_service_activity_contingent_id"), "service_activity", ["contingent_id"], unique=False)
    op.create_index(op.f("ix_service_activity_unit_id"), "service_activity", ["unit_id"], unique=False)

    op.create_table(
        "service_participation",
        sa.Column("unit_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("contingent_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("activity_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("cadet_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("hours", sa.Float(), nullable=False),
        sa.Column("verified", sa.Boolean(), nullable=False),
        sa.Column("verified_by_id", sa.Uuid(as_uuid=False), nullable=True),
        sa.Column("remarks", sa.Text(), nullable=True),
        sa.Column("id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("hours > 0", name=op.f("ck_service_participation_service_hours_positive")),
        sa.ForeignKeyConstraint(["activity_id"], ["service_activity.id"], name=op.f("fk_service_participation_activity_id_service_activity"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["cadet_id"], ["cadet_profile.id"], name=op.f("fk_service_participation_cadet_id_cadet_profile"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["contingent_id"], ["contingent.id"], name=op.f("fk_service_participation_contingent_id_contingent"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["unit_id"], ["unit.id"], name=op.f("fk_service_participation_unit_id_unit"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["verified_by_id"], ["user.id"], name=op.f("fk_service_participation_verified_by_id_user"), ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_service_participation")),
        sa.UniqueConstraint("activity_id", "cadet_id", name="uq_service_part_act_cadet"),
    )
    op.create_index(op.f("ix_service_participation_activity_id"), "service_participation", ["activity_id"], unique=False)
    op.create_index(op.f("ix_service_participation_cadet_id"), "service_participation", ["cadet_id"], unique=False)
    op.create_index(op.f("ix_service_participation_contingent_id"), "service_participation", ["contingent_id"], unique=False)
    op.create_index(op.f("ix_service_participation_unit_id"), "service_participation", ["unit_id"], unique=False)

    # 6. Stores & Inventory
    op.create_table(
        "inventory_item",
        sa.Column("unit_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("contingent_id", sa.Uuid(as_uuid=False), nullable=True),
        sa.Column("item_name", sa.String(length=150), nullable=False),
        sa.Column("category", sa.String(length=32), nullable=False),
        sa.Column("size", sa.String(length=32), nullable=True),
        sa.Column("total_qty", sa.Integer(), nullable=False),
        sa.Column("available_qty", sa.Integer(), nullable=False),
        sa.Column("low_stock_threshold", sa.Integer(), nullable=False),
        sa.Column("created_by_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("available_qty <= total_qty", name=op.f("ck_inventory_item_inv_avail_lte_total")),
        sa.CheckConstraint("available_qty >= 0", name=op.f("ck_inventory_item_inv_avail_non_neg")),
        sa.CheckConstraint("low_stock_threshold >= 0", name=op.f("ck_inventory_item_inv_threshold_non_neg")),
        sa.CheckConstraint("total_qty >= 0", name=op.f("ck_inventory_item_inv_total_non_neg")),
        sa.ForeignKeyConstraint(["contingent_id"], ["contingent.id"], name=op.f("fk_inventory_item_contingent_id_contingent"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by_id"], ["user.id"], name=op.f("fk_inventory_item_created_by_id_user"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["unit_id"], ["unit.id"], name=op.f("fk_inventory_item_unit_id_unit"), ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_inventory_item")),
    )
    op.create_index(op.f("ix_inventory_item_contingent_id"), "inventory_item", ["contingent_id"], unique=False)
    op.create_index(op.f("ix_inventory_item_unit_id"), "inventory_item", ["unit_id"], unique=False)

    op.create_table(
        "inventory_issue",
        sa.Column("unit_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("contingent_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("item_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("cadet_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("issued_by_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("issued_date", sa.Date(), nullable=False),
        sa.Column("returned_date", sa.Date(), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("remarks", sa.Text(), nullable=True),
        sa.Column("id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("quantity >= 1", name=op.f("ck_inventory_issue_inv_issue_qty_positive")),
        sa.CheckConstraint("status IN ('ISSUED', 'RETURNED', 'LOST')", name=op.f("ck_inventory_issue_inv_issue_status_valid")),
        sa.ForeignKeyConstraint(["cadet_id"], ["cadet_profile.id"], name=op.f("fk_inventory_issue_cadet_id_cadet_profile"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["contingent_id"], ["contingent.id"], name=op.f("fk_inventory_issue_contingent_id_contingent"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["issued_by_id"], ["user.id"], name=op.f("fk_inventory_issue_issued_by_id_user"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["item_id"], ["inventory_item.id"], name=op.f("fk_inventory_issue_item_id_inventory_item"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["unit_id"], ["unit.id"], name=op.f("fk_inventory_issue_unit_id_unit"), ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_inventory_issue")),
    )
    op.create_index(op.f("ix_inventory_issue_cadet_id"), "inventory_issue", ["cadet_id"], unique=False)
    op.create_index(op.f("ix_inventory_issue_contingent_id"), "inventory_issue", ["contingent_id"], unique=False)
    op.create_index(op.f("ix_inventory_issue_item_id"), "inventory_issue", ["item_id"], unique=False)
    op.create_index(op.f("ix_inventory_issue_status"), "inventory_issue", ["status"], unique=False)
    op.create_index(op.f("ix_inventory_issue_unit_id"), "inventory_issue", ["unit_id"], unique=False)

    # 7. Discipline & Welfare
    op.create_table(
        "discipline_record",
        sa.Column("unit_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("contingent_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("cadet_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("record_type", sa.String(length=32), nullable=False),
        sa.Column("incident_date", sa.Date(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("action_taken", sa.Text(), nullable=True),
        sa.Column("resolved", sa.Boolean(), nullable=False),
        sa.Column("recorded_by_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["cadet_id"], ["cadet_profile.id"], name=op.f("fk_discipline_record_cadet_id_cadet_profile"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["contingent_id"], ["contingent.id"], name=op.f("fk_discipline_record_contingent_id_contingent"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["recorded_by_id"], ["user.id"], name=op.f("fk_discipline_record_recorded_by_id_user"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["unit_id"], ["unit.id"], name=op.f("fk_discipline_record_unit_id_unit"), ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_discipline_record")),
    )
    op.create_index(op.f("ix_discipline_record_cadet_id"), "discipline_record", ["cadet_id"], unique=False)
    op.create_index(op.f("ix_discipline_record_contingent_id"), "discipline_record", ["contingent_id"], unique=False)
    op.create_index(op.f("ix_discipline_record_unit_id"), "discipline_record", ["unit_id"], unique=False)

    op.create_table(
        "welfare_request",
        sa.Column("unit_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("contingent_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("cadet_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("subject", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("assigned_to_id", sa.Uuid(as_uuid=False), nullable=True),
        sa.Column("resolution_notes", sa.Text(), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("kind IN ('WELFARE', 'GRIEVANCE', 'MEDICAL_SUPPORT')", name=op.f("ck_welfare_request_welfare_kind_valid")),
        sa.CheckConstraint("status IN ('OPEN', 'ASSIGNED', 'IN_REVIEW', 'RESOLVED', 'CLOSED')", name=op.f("ck_welfare_request_welfare_status_valid")),
        sa.ForeignKeyConstraint(["assigned_to_id"], ["user.id"], name=op.f("fk_welfare_request_assigned_to_id_user"), ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["cadet_id"], ["cadet_profile.id"], name=op.f("fk_welfare_request_cadet_id_cadet_profile"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["contingent_id"], ["contingent.id"], name=op.f("fk_welfare_request_contingent_id_contingent"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by_id"], ["user.id"], name=op.f("fk_welfare_request_created_by_id_user"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["unit_id"], ["unit.id"], name=op.f("fk_welfare_request_unit_id_unit"), ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_welfare_request")),
    )
    op.create_index(op.f("ix_welfare_request_assigned_to_id"), "welfare_request", ["assigned_to_id"], unique=False)
    op.create_index(op.f("ix_welfare_request_cadet_id"), "welfare_request", ["cadet_id"], unique=False)
    op.create_index(op.f("ix_welfare_request_contingent_id"), "welfare_request", ["contingent_id"], unique=False)
    op.create_index(op.f("ix_welfare_request_status"), "welfare_request", ["status"], unique=False)
    op.create_index(op.f("ix_welfare_request_unit_id"), "welfare_request", ["unit_id"], unique=False)


def downgrade() -> None:
    op.drop_table("welfare_request")
    op.drop_table("discipline_record")
    op.drop_table("inventory_issue")
    op.drop_table("inventory_item")
    op.drop_table("service_participation")
    op.drop_table("service_activity")
    op.drop_table("event_registration")
    op.drop_table("event")
    op.drop_table("promotion_proposal")
    op.drop_table("achievement")
    op.drop_table("certificate")
    op.drop_table("exam_result")
    op.drop_table("exam_registration")
    op.drop_table("academic_record")
    op.drop_table("training_participation")
    op.drop_table("training_session")
    op.drop_table("camp_application")
    op.drop_table("camp")
    op.drop_table("consent_record")
    op.drop_table("visibility_setting")
    op.drop_table("guardian_link")
    op.drop_column("cadet_profile", "date_of_birth")
