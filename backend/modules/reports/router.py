"""FastAPI Router for Reports and CSV Exports."""

from datetime import date

from database.models import Role, User
from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.orm import Session

from core.database import get_db
from core.dependencies import require_roles
from modules.reports.schemas import (
    AttendanceSummaryResponse,
    LeaveSummaryResponse,
    ParticipationReportResponse,
)
from modules.reports.service import (
    export_attendance_csv,
    get_attendance_summary,
    get_leave_summary,
    get_participation_report,
)

router = APIRouter(prefix="/reports", tags=["Reports & Analytics"])


@router.get("/attendance", response_model=AttendanceSummaryResponse)
def get_attendance_report(
    from_date: date | None = Query(None, alias="from"),
    to_date: date | None = Query(None, alias="to"),
    level: str | None = Query(None),
    current_user: User = Depends(require_roles(Role.CO, Role.ANO, Role.JUO)),
    db: Session = Depends(get_db),
) -> AttendanceSummaryResponse:
    """Retrieve unit/squad attendance summary metrics."""
    return get_attendance_summary(
        db, current_user, from_date=from_date, to_date=to_date, level=level
    )


@router.get("/leave", response_model=LeaveSummaryResponse)
def get_leave_report(
    from_date: date | None = Query(None, alias="from"),
    to_date: date | None = Query(None, alias="to"),
    level: str | None = Query(None),
    current_user: User = Depends(require_roles(Role.CO, Role.ANO, Role.JUO)),
    db: Session = Depends(get_db),
) -> LeaveSummaryResponse:
    """Retrieve leave statistics."""
    return get_leave_summary(db, current_user, from_date=from_date, to_date=to_date, level=level)


@router.get("/participation", response_model=ParticipationReportResponse)
def get_participation_summary(
    current_user: User = Depends(require_roles(Role.CO, Role.ANO, Role.JUO)),
    db: Session = Depends(get_db),
) -> ParticipationReportResponse:
    """Retrieve per-cadet participation report."""
    return get_participation_report(db, current_user)


@router.get("/attendance/export")
def download_attendance_csv(
    from_date: date | None = Query(None, alias="from"),
    to_date: date | None = Query(None, alias="to"),
    level: str | None = Query(None),
    current_user: User = Depends(require_roles(Role.CO, Role.ANO, Role.JUO)),
    db: Session = Depends(get_db),
) -> Response:
    """Download attendance dataset formatted as CSV."""
    csv_content = export_attendance_csv(
        db, current_user, from_date=from_date, to_date=to_date, level=level
    )
    return Response(
        content=csv_content,
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=cadence_attendance_report.csv"},
    )
