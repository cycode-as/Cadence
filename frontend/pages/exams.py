from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from frontend.pages.common import render_page, require_role

router = APIRouter()

@router.get("/exams", response_class=HTMLResponse)
def exams_index(request: Request) -> HTMLResponse:
    guard = require_role(request, ["CADET", "CADET_LEADER", "JUO", "ANO", "CO"])
    if guard:
        return guard
    return render_page(request, "exams/index.html", "exams/index.json")
