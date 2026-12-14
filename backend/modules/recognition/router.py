"""FastAPI Router for Achievements & Promotion Proposals."""

from __future__ import annotations

from database.models import Rank, Role, User
from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from core.database import get_db
from core.dependencies import get_current_user, require_roles
from modules.expansion_common import (
    htmx_or_json_redirect,
    parse_request_schema,
    render_page,
    require_page_auth,
    role_str,
    scoped_cadet_profiles_query,
)
from modules.org.service import CADET_RANK_ORDER
from modules.recognition.schemas import (
    AchievementCreateRequest,
    PromotionDecisionRequest,
    PromotionProposalCreateRequest,
)
from modules.recognition.service import (
    compute_rank_eligibility,
    create_achievement,
    create_promotion_proposal,
    decide_promotion_proposal,
    list_achievements,
    list_promotion_proposals,
)

router = APIRouter(tags=["Achievements & Promotions"])


@router.get("/achievements", response_class=HTMLResponse)
def achievements_page(request: Request, db: Session = Depends(get_db)):
    user, err = require_page_auth(
        request, db, {"CADET", "CADET_LEADER", "JUO", "ANO", "CO"}
    )
    if err:
        return err
    achievements = list_achievements(db, user)
    cadets = scoped_cadet_profiles_query(db, user).all()
    return render_page(
        request,
        "achievements/list.html",
        db,
        user,
        extra={
            "achievements": achievements,
            "cadets": cadets,
            "can_record": role_str(user) in {"CO", "ANO", "JUO"},
        },
    )


@router.get("/promotions", response_class=HTMLResponse)
def promotions_page(request: Request, db: Session = Depends(get_db)):
    user, err = require_page_auth(
        request, db, {"CADET", "CADET_LEADER", "JUO", "ANO", "CO"}
    )
    if err:
        return err
    proposals = list_promotion_proposals(db, user)
    cadets = scoped_cadet_profiles_query(db, user).all()
    eligibility_rows = [compute_rank_eligibility(db, cp) for cp in cadets[:50]]
    return render_page(
        request,
        "promotions/index.html",
        db,
        user,
        extra={
            "proposals": proposals,
            "cadets": cadets,
            "eligibility_rows": eligibility_rows,
            "ranks": [r for r in Rank if r.value in CADET_RANK_ORDER[1:]],
            "can_propose": role_str(user) in {"CO", "ANO", "JUO", "CADET_LEADER"},
            "can_decide": role_str(user) in {"CO", "ANO"},
        },
    )


@router.get("/api/achievements")
def api_list_achievements(
    cadet_id: str | None = None,
    current_user: User = Depends(
        require_roles(Role.CO, Role.ANO, Role.JUO, Role.CADET_LEADER, Role.CADET)
    ),
    db: Session = Depends(get_db),
):
    return list_achievements(db, current_user, cadet_id=cadet_id)


@router.post("/api/achievements", status_code=status.HTTP_201_CREATED)
async def api_create_achievement(
    request: Request,
    current_user: User = Depends(require_roles(Role.CO, Role.ANO, Role.JUO)),
    db: Session = Depends(get_db),
):
    payload = await parse_request_schema(request, AchievementCreateRequest)
    created = create_achievement(db, current_user, payload)
    return htmx_or_json_redirect(request, "/achievements", created, status_code=201)


@router.get("/api/promotions")
def api_list_promotions(
    status_filter: str | None = None,
    cadet_id: str | None = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if role_str(current_user) not in {"CO", "ANO", "JUO", "CADET_LEADER", "CADET"}:
        from fastapi import HTTPException

        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden")
    return list_promotion_proposals(
        db, current_user, status_filter=status_filter, cadet_id=cadet_id
    )


@router.post("/api/promotions", status_code=status.HTTP_201_CREATED)
async def api_create_promotion(
    request: Request,
    current_user: User = Depends(
        require_roles(Role.CO, Role.ANO, Role.JUO, Role.CADET_LEADER)
    ),
    db: Session = Depends(get_db),
):
    payload = await parse_request_schema(request, PromotionProposalCreateRequest)
    created = create_promotion_proposal(db, current_user, payload)
    return htmx_or_json_redirect(request, "/promotions", created, status_code=201)


@router.post("/api/promotions/{proposal_id}/decide")
async def api_decide_promotion(
    proposal_id: str,
    request: Request,
    current_user: User = Depends(require_roles(Role.CO, Role.ANO)),
    db: Session = Depends(get_db),
):
    payload = await parse_request_schema(request, PromotionDecisionRequest)
    decided = decide_promotion_proposal(db, current_user, proposal_id, payload)
    return htmx_or_json_redirect(request, "/promotions", decided)
