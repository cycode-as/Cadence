"""FastAPI Router for Quartermaster Stores & Inventory."""

from __future__ import annotations

from database.models import Role, User
from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from core.database import get_db
from core.dependencies import require_roles
from modules.expansion_common import (
    htmx_or_json_redirect,
    parse_request_schema,
    render_page,
    require_page_auth,
    role_str,
    scoped_cadet_profiles_query,
)
from modules.stores.schemas import (
    InventoryIssueCreateRequest,
    InventoryItemCreateRequest,
    InventoryRestockRequest,
    InventoryReturnRequest,
)
from modules.stores.service import (
    create_inventory_item,
    issue_inventory_item,
    list_inventory_issues,
    list_inventory_items,
    restock_inventory_item,
    return_inventory_issue,
)

router = APIRouter(tags=["Stores & Inventory"])


@router.get("/stores", response_class=HTMLResponse)
def stores_page(request: Request, low_stock: bool = False, db: Session = Depends(get_db)):
    user, err = require_page_auth(
        request, db, {"CADET", "CADET_LEADER", "JUO", "ANO", "CO"}
    )
    if err:
        return err
    items = list_inventory_items(db, user, low_stock_only=low_stock)
    all_items = list_inventory_items(db, user)
    low_stock_count = sum(1 for it in all_items if it["is_low_stock"])
    issues = list_inventory_issues(db, user)
    cadets = scoped_cadet_profiles_query(db, user).all() if role_str(user) in {"CO", "ANO"} else []
    return render_page(
        request,
        "stores/index.html",
        db,
        user,
        extra={
            "items": items,
            "all_items": all_items,
            "low_stock_only": low_stock,
            "low_stock_count": low_stock_count,
            "issues": issues,
            "cadets": cadets,
            "can_manage": role_str(user) in {"CO", "ANO"},
        },
    )


@router.get("/api/stores/items")
def api_list_items(
    low_stock: bool = False,
    current_user: User = Depends(
        require_roles(Role.CO, Role.ANO, Role.JUO, Role.CADET_LEADER, Role.CADET)
    ),
    db: Session = Depends(get_db),
):
    return list_inventory_items(db, current_user, low_stock_only=low_stock)


@router.post("/api/stores/items", status_code=status.HTTP_201_CREATED)
async def api_create_item(
    request: Request,
    current_user: User = Depends(require_roles(Role.CO, Role.ANO)),
    db: Session = Depends(get_db),
):
    payload = await parse_request_schema(
        request,
        InventoryItemCreateRequest,
        form_coerce={"total_qty": int, "low_stock_threshold": int},
    )
    created = create_inventory_item(db, current_user, payload)
    return htmx_or_json_redirect(request, "/stores", created, status_code=201)


@router.post("/api/stores/items/{item_id}/restock")
async def api_restock_item(
    item_id: str,
    request: Request,
    current_user: User = Depends(require_roles(Role.CO, Role.ANO)),
    db: Session = Depends(get_db),
):
    payload = await parse_request_schema(
        request, InventoryRestockRequest, form_coerce={"delta_qty": int}
    )
    updated = restock_inventory_item(db, current_user, item_id, payload)
    return htmx_or_json_redirect(request, "/stores", updated)


@router.get("/api/stores/issues")
def api_list_issues(
    current_user: User = Depends(
        require_roles(Role.CO, Role.ANO, Role.JUO, Role.CADET_LEADER, Role.CADET)
    ),
    db: Session = Depends(get_db),
):
    return list_inventory_issues(db, current_user)


@router.post("/api/stores/issues", status_code=status.HTTP_201_CREATED)
async def api_issue_item(
    request: Request,
    current_user: User = Depends(require_roles(Role.CO, Role.ANO)),
    db: Session = Depends(get_db),
):
    payload = await parse_request_schema(
        request, InventoryIssueCreateRequest, form_coerce={"quantity": int}
    )
    created = issue_inventory_item(db, current_user, payload)
    return htmx_or_json_redirect(request, "/stores", created, status_code=201)


@router.post("/api/stores/issues/{issue_id}/return")
async def api_return_issue(
    issue_id: str,
    request: Request,
    current_user: User = Depends(require_roles(Role.CO, Role.ANO)),
    db: Session = Depends(get_db),
):
    payload = await parse_request_schema(request, InventoryReturnRequest)
    updated = return_inventory_issue(db, current_user, issue_id, payload)
    return htmx_or_json_redirect(request, "/stores", updated)
