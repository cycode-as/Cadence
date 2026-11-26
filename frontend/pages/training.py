from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from frontend.pages.common import render_page, require_role

router = APIRouter()

@router.get("/training", response_class=HTMLResponse)
def training_index(request: Request) -> HTMLResponse:
    guard = require_role(request, ["CADET", "CADET_LEADER", "JUO", "ANO", "CO"])
    if guard:
        return guard
    return render_page(request, "training/index.html", "training/index.json")
