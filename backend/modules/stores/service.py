"""Business logic for Quartermaster Stores & Inventory."""

from __future__ import annotations

from datetime import date
from typing import Any

from database.base import new_uuid
from database.models import CadetProfile, Contingent, InventoryIssue, InventoryItem
from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from modules.expansion_common import (
    apply_unit_or_contingent_read_filter,
    enforce_cadet_target_scope,
    enforce_contingent_or_unit_write,
    record_audit,
    role_str,
    scoped_cadet_profiles_query,
)
from modules.stores.schemas import (
    InventoryIssueCreateRequest,
    InventoryItemCreateRequest,
    InventoryRestockRequest,
    InventoryReturnRequest,
)
from policy.permissions import require_ano_contingent


def _item_dict(item: InventoryItem) -> dict[str, Any]:
    return {
        "id": item.id,
        "unit_id": item.unit_id,
        "contingent_id": item.contingent_id,
        "item_name": item.item_name,
        "category": item.category,
        "size": item.size,
        "total_qty": item.total_qty,
        "available_qty": item.available_qty,
        "issued_qty": max(0, item.total_qty - item.available_qty),
        "low_stock_threshold": item.low_stock_threshold,
        "is_low_stock": item.available_qty <= item.low_stock_threshold,
    }


def _issue_dict(issue: InventoryIssue) -> dict[str, Any]:
    cp = issue.cadet
    return {
        "id": issue.id,
        "item_id": issue.item_id,
        "item_name": issue.item.item_name if issue.item else "Item",
        "item_size": issue.item.size if issue.item else None,
        "cadet_id": issue.cadet_id,
        "cadet_name": cp.user.full_name if cp and cp.user else "Cadet",
        "cadet_no": cp.cadet_no if cp else "",
        "quantity": issue.quantity,
        "issued_date": issue.issued_date.isoformat(),
        "returned_date": issue.returned_date.isoformat() if issue.returned_date else None,
        "status": issue.status,
        "remarks": issue.remarks,
    }


def list_inventory_items(
    db: Session, actor: Any, *, low_stock_only: bool = False
) -> list[dict[str, Any]]:
    q = apply_unit_or_contingent_read_filter(db.query(InventoryItem), InventoryItem, actor)
    if low_stock_only:
        q = q.filter(InventoryItem.available_qty <= InventoryItem.low_stock_threshold)
    rows = q.order_by(InventoryItem.item_name.asc()).all()
    return [_item_dict(it) for it in rows]


def create_inventory_item(
    db: Session, actor: Any, payload: InventoryItemCreateRequest
) -> dict[str, Any]:
    target_cont = None
    if role_str(actor) == "ANO":
        ano_cont = require_ano_contingent(actor)
        if payload.contingent_id and str(payload.contingent_id) != str(ano_cont):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="ANO cannot create inventory for another contingent",
            )
        target_cont = ano_cont
    elif payload.contingent_id:
        cont = (
            db.query(Contingent)
            .filter(
                Contingent.id == str(payload.contingent_id),
                Contingent.unit_id == str(actor.unit_id),
            )
            .first()
        )
        if not cont:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Contingent not found in unit"
            )
        target_cont = cont.id

    enforce_contingent_or_unit_write(actor, actor.unit_id, target_cont)

    item = InventoryItem(
        id=new_uuid(),
        unit_id=actor.unit_id,
        contingent_id=target_cont,
        item_name=payload.item_name.strip(),
        category=payload.category,
        size=payload.size.strip() if payload.size else None,
        total_qty=payload.total_qty,
        available_qty=payload.total_qty,
        low_stock_threshold=payload.low_stock_threshold,
        created_by_id=actor.id,
    )
    db.add(item)
    record_audit(
        db,
        actor,
        "INVENTORY_ITEM_CREATED",
        "InventoryItem",
        item.id,
        unit_id=item.unit_id,
        contingent_id=item.contingent_id,
        after_data={"item_name": item.item_name, "total_qty": item.total_qty},
    )
    db.commit()
    db.refresh(item)
    return _item_dict(item)


def restock_inventory_item(
    db: Session, actor: Any, item_id: str, payload: InventoryRestockRequest
) -> dict[str, Any]:
    item = db.query(InventoryItem).filter(InventoryItem.id == str(item_id)).first()
    if not item:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Inventory item not found"
        )
    enforce_contingent_or_unit_write(actor, item.unit_id, item.contingent_id)
    prev_total = item.total_qty
    item.total_qty += payload.delta_qty
    item.available_qty += payload.delta_qty
    record_audit(
        db,
        actor,
        "INVENTORY_RESTOCKED",
        "InventoryItem",
        item.id,
        unit_id=item.unit_id,
        contingent_id=item.contingent_id,
        before_data={"total_qty": prev_total},
        after_data={"total_qty": item.total_qty, "available_qty": item.available_qty},
    )
    db.commit()
    db.refresh(item)
    return _item_dict(item)


def list_inventory_issues(db: Session, actor: Any) -> list[dict[str, Any]]:
    scoped_ids = [cp.id for cp in scoped_cadet_profiles_query(db, actor).all()]
    if not scoped_ids:
        return []
    rows = (
        db.query(InventoryIssue)
        .filter(InventoryIssue.cadet_id.in_(scoped_ids))
        .order_by(InventoryIssue.issued_date.desc(), InventoryIssue.created_at.desc())
        .all()
    )
    return [_issue_dict(row) for row in rows]


def issue_inventory_item(
    db: Session, actor: Any, payload: InventoryIssueCreateRequest
) -> dict[str, Any]:
    item = db.query(InventoryItem).filter(InventoryItem.id == str(payload.item_id)).first()
    if not item:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Inventory item not found"
        )
    cp = db.query(CadetProfile).filter(CadetProfile.id == str(payload.cadet_id)).first()
    if not cp:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Cadet not found")
    enforce_contingent_or_unit_write(actor, item.unit_id, item.contingent_id)
    enforce_cadet_target_scope(actor, cp)

    if str(item.unit_id) != str(cp.unit_id) or (
        item.contingent_id and str(item.contingent_id) != str(cp.contingent_id)
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Item stock belongs to another contingent/unit than cadet",
        )
    if item.available_qty < payload.quantity:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Insufficient stock available ({item.available_qty} left, "
                f"requested {payload.quantity})"
            ),
        )

    item.available_qty -= payload.quantity
    issue = InventoryIssue(
        id=new_uuid(),
        unit_id=cp.unit_id,
        contingent_id=cp.contingent_id,
        item_id=item.id,
        cadet_id=cp.id,
        quantity=payload.quantity,
        issued_by_id=actor.id,
        issued_date=payload.issued_date or date.today(),
        status="ISSUED",
        remarks=payload.remarks.strip() if payload.remarks else None,
    )
    db.add(issue)
    record_audit(
        db,
        actor,
        "INVENTORY_ISSUED",
        "InventoryIssue",
        issue.id,
        unit_id=cp.unit_id,
        contingent_id=cp.contingent_id,
        after_data={
            "item_id": item.id,
            "cadet_id": cp.id,
            "quantity": payload.quantity,
            "available_qty": item.available_qty,
        },
    )
    db.commit()
    db.refresh(issue)
    return _issue_dict(issue)


def return_inventory_issue(
    db: Session, actor: Any, issue_id: str, payload: InventoryReturnRequest
) -> dict[str, Any]:
    issue = db.query(InventoryIssue).filter(InventoryIssue.id == str(issue_id)).first()
    if not issue:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Inventory issue record not found"
        )
    enforce_contingent_or_unit_write(actor, issue.unit_id, issue.contingent_id)
    if issue.cadet:
        enforce_cadet_target_scope(actor, issue.cadet)
    if issue.status != "ISSUED":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Issue is already closed ({issue.status})",
        )

    issue.status = payload.status
    issue.returned_date = date.today()
    if payload.remarks:
        issue.remarks = payload.remarks.strip()
    if payload.status == "RETURNED" and issue.item:
        issue.item.available_qty = min(
            issue.item.total_qty, issue.item.available_qty + issue.quantity
        )

    record_audit(
        db,
        actor,
        f"INVENTORY_{payload.status}",
        "InventoryIssue",
        issue.id,
        unit_id=issue.unit_id,
        contingent_id=issue.contingent_id,
        after_data={
            "status": issue.status,
            "available_qty": issue.item.available_qty if issue.item else None,
        },
    )
    db.commit()
    db.refresh(issue)
    return _issue_dict(issue)
