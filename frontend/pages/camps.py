from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from frontend.pages.common import render_page, require_role

router = APIRouter()

@router.get("/camps", response_class=HTMLResponse)
def camps_index(request: Request) -> HTMLResponse:
    guard = require_role(request, ["CADET", "CADET_LEADER", "JUO", "ANO", "CO"])
    if guard:
        return guard
    return render_page(request, "camps/index.html", "camps/index.json")
@router.get("/camps/{camp_id}", response_class=HTMLResponse)
def camp_detail(request: Request, camp_id: str) -> HTMLResponse:
    guard = require_role(request, ["CADET", "CADET_LEADER", "JUO", "ANO", "CO"])
    if guard:
        return guard
    return render_page(request, f"camps/{camp_id}.html", f"camps/{camp_id}.json")

