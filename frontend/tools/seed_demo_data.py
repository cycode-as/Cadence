#!/usr/bin/env python3
"""Demo data seeder for CADENCE NCC platform - generates realistic test data for all modules."""

import argparse
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

# Add backend to path - try multiple approaches
project_root = Path(__file__).parent.parent.parent
sys.path.insert(0, str(project_root))
sys.path.insert(0, str(project_root / "backend"))

try:
    from backend.core.models import (
        AttendanceRecord,
        AttendanceStatus,
        AuditLog,
        LeaveRequest,
        LeaveStatus,
        LegacyBase,
        Notice,
        ParadeSession,
        PresenceStatus,
        Role,
        Squad,
        Task,
        TaskStatus,
        Unit,
        User,
    )
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import sessionmaker
except ImportError as e:
    print(f"ERROR: Cannot import required modules: {e}")
    print("Please run from project root with: python -m frontend.tools.seed_demo_data")
    print("Or install dependencies: pip install -r backend/requirements.txt")
    sys.exit(1)


def get_database_url():
    """Get database URL from environment or use default."""
    return os.getenv("DATABASE_URL", "sqlite:///./cadence.db")


def utc_now():
    return datetime.now(timezone.utc)


def days_ago(n):
    return utc_now() - timedelta(days=n)


def days_from_now(n):
    return utc_now() + timedelta(days=n)


def confirm_non_production(db_url, force_yes):
    """Safety check to prevent accidental production data corruption."""
    if any(x in db_url.lower() for x in ["prod", "production", "rds.amazonaws"]):
        if not force_yes:
            print(f"ERROR: Database URL looks like production: {db_url}")
            print("Refusing to seed. Use --yes to override (dangerous).")
            sys.exit(1)


def reset_demo_data(session):
    """Remove all demo data (idempotent via DEMO tag in descriptions/remarks)."""
    print("Resetting existing demo data...")
    session.execute(text("DELETE FROM attendance_records WHERE remarks LIKE '%DEMO%'"))
    session.execute(text("DELETE FROM parade_sessions WHERE title LIKE '%DEMO%'"))
    session.execute(text("DELETE FROM leave_requests WHERE reason LIKE '%DEMO%'"))
    session.execute(text("DELETE FROM notices WHERE title LIKE '%DEMO%'"))
    session.execute(text("DELETE FROM tasks WHERE description LIKE '%DEMO%'"))
    session.execute(text("DELETE FROM audit_logs WHERE reason LIKE '%DEMO%'"))
    session.commit()
    print("Demo data cleared.")


def seed_demo_data(db_url, reset_only=False):
    """Main seeder: creates realistic Indian NCC demo data."""
    engine = create_engine(db_url)
    Session = sessionmaker(bind=engine)
    session = Session()

    try:
        # Fetch existing structure
        unit = session.query(Unit).first()
        if not unit:
            print("ERROR: No unit found. Run initial migrations first.")
            return

        squads = session.query(Squad).filter_by(unit_id=unit.id).all()
        if not squads:
            print("ERROR: No squads found.")
            return

        users = session.query(User).filter_by(unit_id=unit.id).all()
        if not users:
            print("ERROR: No users found.")
            return

        cadets = [u for u in users if u.role == Role.CADET]
        leaders = [u for u in users if u.role == Role.LEADER]
        juo = next((u for u in users if u.role == Role.JUO), None)
        ano = next((u for u in users if u.role == Role.ANO), None)
        co = next((u for u in users if u.role == Role.CO), None)

        if reset_only:
            reset_demo_data(session)
            print("Reset complete.")
            return

        reset_demo_data(session)
        print(f"Seeding demo data for unit: {unit.name}")

        # === PARADE SESSIONS AND ATTENDANCE ===
        print("Creating parade sessions and attendance records...")
        statuses = [
            (AttendanceStatus.DRAFT, days_ago(1)),
            (AttendanceStatus.SUBMITTED, days_ago(3)),
            (AttendanceStatus.JUO_REVIEWED, days_ago(7)),
            (AttendanceStatus.ANO_APPROVED, days_ago(14)),
            (AttendanceStatus.LOCKED, days_ago(21)),
        ]

        for status, date in statuses:
            for squad in squads[:3]:  # Alpha, Bravo, Charlie
                parade = ParadeSession(
                    unit_id=unit.id,
                    squad_id=squad.id,
                    title=f"Weekly Parade {squad.name} [DEMO]",
                    date=date,
                    status=status,
                    created_by_id=leaders[0].id if leaders else cadets[0].id,
                )
                session.add(parade)
                session.flush()

                squad_cadets = [c for c in cadets if c.squad_id == squad.id]
                for idx, cadet in enumerate(squad_cadets[:10]):
                    att_status = (
                        PresenceStatus.PRESENT
                        if idx < 8
                        else PresenceStatus.ABSENT if idx == 8 else PresenceStatus.ON_LEAVE
                    )
                    record = AttendanceRecord(
                        session_id=parade.id,
                        cadet_id=cadet.id,
                        status=att_status,
                        remarks=f"Marked by system [DEMO]",
                        recorded_by_id=leaders[0].id if leaders else cadets[0].id,
                    )
                    session.add(record)

        # === LEAVE REQUESTS ===
        print("Creating leave requests...")
        leave_statuses = [
            (LeaveStatus.PENDING, days_from_now(5), days_from_now(7), None, None, None),
            (LeaveStatus.REVIEWED, days_from_now(10), days_from_now(12), leaders[0].id if leaders else None, None, None),
            (LeaveStatus.APPROVED, days_from_now(15), days_from_now(17), leaders[0].id if leaders else None, ano.id if ano else None, None),
            (LeaveStatus.REJECTED, days_ago(2), days_ago(1), leaders[0].id if leaders else None, None, "Insufficient reason [DEMO]"),
        ]

        for cadet in cadets[:8]:
            for idx, (status, start, end, rev, appr, rejection) in enumerate(leave_statuses):
                leave = LeaveRequest(
                    cadet_id=cadet.id,
                    start_date=start,
                    end_date=end,
                    reason=f"Family function / Medical leave request {idx+1} [DEMO]",
                    status=status,
                    reviewed_by_id=rev,
                    approved_by_id=appr,
                    rejection_reason=rejection,
                )
                session.add(leave)
                if idx == 0:  # Only one per cadet for variety
                    break

        # === NOTICES ===
        print("Creating notices...")
        notice_data = [
            ("Annual Camp Notification [DEMO]", "All cadets to report for annual camp on 15th March. Full uniform mandatory.", days_ago(5), True, None),
            ("Exam Schedule Released [DEMO]", "NCC A, B, C certificate exams scheduled for April 2027.", days_ago(3), True, None),
            ("Squad Alpha Notice [DEMO]", "Alpha squad drill practice tomorrow at 0600 hrs.", days_ago(1), True, squads[0].id),
        ]

        for title, content, created, published, squad_id in notice_data:
            notice = Notice(
                unit_id=unit.id,
                target_squad_id=squad_id,
                title=title,
                content=content,
                author_id=ano.id if ano else leaders[0].id if leaders else cadets[0].id,
                is_published=published,
                created_at=created,
            )
            session.add(notice)

        # === TASKS ===
        print("Creating tasks...")
        task_statuses = [
            (TaskStatus.ASSIGNED, "Complete drill manual reading"),
            (TaskStatus.IN_PROGRESS, "Prepare squad inspection checklist"),
            (TaskStatus.SUBMITTED, "Submit community service report"),
            (TaskStatus.APPROVED, "Organize weapons training session"),
        ]

        for cadet in cadets[:5]:
            for idx, (status, title_text) in enumerate(task_statuses):
                task = Task(
                    unit_id=str(unit.id),
                    squad_id=str(cadet.squad_id) if cadet.squad_id else None,
                    assignee_id=str(cadet.id),
                    title=f"{title_text} [DEMO]",
                    description=f"Task description for {title_text}. This is a demo task. [DEMO]",
                    due_date=days_from_now(7 + idx * 3),
                    status=status,
                    submission_text="Completed as per instructions [DEMO]" if status in [TaskStatus.SUBMITTED, TaskStatus.APPROVED] else None,
                    feedback="Good work [DEMO]" if status == TaskStatus.APPROVED else None,
                    created_by_id=str(leaders[0].id if leaders else cadets[0].id),
                )
                session.add(task)
                if idx == 0:  # One task per cadet
                    break

        # === AUDIT LOGS ===
        print("Creating audit logs...")
        actions = [
            ("parade.created", "parade_sessions", "1", None, '{"status":"DRAFT"}', "Demo parade creation [DEMO]"),
            ("leave.approved", "leave_requests", "2", '{"status":"REVIEWED"}', '{"status":"APPROVED"}', "Leave approved by ANO [DEMO]"),
            ("user.login", "users", str(cadets[0].id), None, None, "Cadet login event [DEMO]"),
        ]

        for action, res_type, res_id, prev, new, reason in actions:
            log = AuditLog(
                actor_id=ano.id if ano else cadets[0].id,
                action=action,
                resource_type=res_type,
                resource_id=res_id,
                previous_state=prev,
                new_state=new,
                reason=reason,
                timestamp=days_ago(2),
            )
            session.add(log)

        session.commit()
        print("✓ Demo data seeded successfully!")
        print("\nDemo logins (use existing passwords from your setup):")
        print(f"  Cadet: {cadets[0].email if cadets else 'N/A'}")
        print(f"  Leader: {leaders[0].email if leaders else 'N/A'}")
        print(f"  JUO: {juo.email if juo else 'N/A'}")
        print(f"  ANO: {ano.email if ano else 'N/A'}")
        print(f"  CO: {co.email if co else 'N/A'}")
        print("\nSkipped modules (no tables or not in models.py): Academics, Exams, Certificates, Achievements, Camps, Training, Events, Service, Stores, Welfare, Discipline, Reports, Parents/Guardians, Promotions")
        print("\nTo seed with custom DB: python frontend/tools/seed_demo_data.py --database-url 'postgresql://...'")

    except Exception as e:
        session.rollback()
        print(f"ERROR: {e}")
        raise
    finally:
        session.close()


def main():
    parser = argparse.ArgumentParser(description="Seed CADENCE with realistic demo data")
    parser.add_argument("--database-url", help="Database URL (default: from DATABASE_URL env or sqlite)")
    parser.add_argument("--reset", action="store_true", help="Remove demo data only, do not seed")
    parser.add_argument("--yes", action="store_true", help="Skip production safety check (DANGEROUS)")
    args = parser.parse_args()

    db_url = args.database_url or get_database_url()
    if not db_url:
        print("ERROR: No database URL configured.")
        sys.exit(1)

    confirm_non_production(db_url, args.yes)
    seed_demo_data(db_url, reset_only=args.reset)


if __name__ == "__main__":
    main()


# USAGE INSTRUCTIONS:
# Local: python frontend/tools/seed_demo_data.py
# With custom DB: python frontend/tools/seed_demo_data.py --database-url 'postgresql://user:pass@host/db'
# Reset only: python frontend/tools/seed_demo_data.py --reset
# Note: Requires SQLAlchemy and project dependencies installed in environment
