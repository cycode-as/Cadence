"""WebSocket connection manager, scope-aware rooms, and realtime event distribution."""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

from database.models import (
    AttendanceSheet,
    LeaveRequest,
    Task,
    User,
)
from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect, status
from sqlalchemy.orm import Session

from core.security import TOKEN_TYPE_ACCESS, decode_token
from database.session import get_db
from policy.permissions import (
    _get_assigned_scope_ids,
    enforce_scope,
    resolve_company_scope,
    resolve_squad_scope,
)

router = APIRouter(tags=["Realtime"])


class ConnectionManager:
    """Manages scoped WebSocket connections grouped by unit, company, squad, and user rooms."""

    def __init__(self):
        # Room name -> set of active WebSockets
        self.rooms: dict[str, set[WebSocket]] = defaultdict(set)
        # WebSocket -> set of room names it belongs to
        self.socket_rooms: dict[WebSocket, set[str]] = defaultdict(set)
        # (entity, entity_id) -> {user_id: {"name": ..., "role": ...}}
        self.presence: dict[tuple[str, str], dict[str, dict[str, str]]] = defaultdict(dict)
        # WebSocket -> (user_id, set[(entity, entity_id)])
        self.socket_presence: dict[WebSocket, tuple[str, set[tuple[str, str]]]] = {}
        # WebSocket -> user_id for authorized room filtering
        self.socket_users: dict[WebSocket, str] = {}

    async def connect(self, websocket: WebSocket, user: User) -> None:
        """Accept connection and enroll socket in authorized scope rooms."""
        await websocket.accept()

        rooms_to_join = [f"user_{user.id}"]
        role_val = user.role.value if hasattr(user.role, "value") else str(user.role)
        if role_val != "PARENT":
            if user.unit_id:
                rooms_to_join.append(f"unit_{user.unit_id}")
                rooms_to_join.append(f"battalion_{user.unit_id}")
            if user.contingent_id:
                rooms_to_join.append(f"contingent_{user.contingent_id}")
            cadet_prof = getattr(user, "cadet_profile", None)
            company_id = getattr(cadet_prof, "company_id", None)
            squad_id = getattr(cadet_prof, "squad_id", getattr(user, "squad_id", None))
            ra_comp, ra_squad = _get_assigned_scope_ids(user)
            company_id = ra_comp or company_id
            squad_id = ra_squad or squad_id
            if company_id:
                rooms_to_join.append(f"company_{company_id}")
            if squad_id:
                rooms_to_join.append(f"squad_{squad_id}")

        for room in rooms_to_join:
            self.rooms[room].add(websocket)
            self.socket_rooms[websocket].add(room)

        self.socket_presence[websocket] = (str(user.id), set())
        self.socket_users[websocket] = str(user.id)

    def disconnect(self, websocket: WebSocket) -> None:
        """Remove disconnected socket from all subscribed rooms and presence entries."""
        joined_rooms = self.socket_rooms.pop(websocket, set())
        for room in joined_rooms:
            self.rooms[room].discard(websocket)
            if not self.rooms[room]:
                del self.rooms[room]

        self.socket_users.pop(websocket, None)
        pres_info = self.socket_presence.pop(websocket, None)
        if pres_info:
            user_id, watched = pres_info
            for key in watched:
                if key in self.presence:
                    self.presence[key].pop(user_id, None)
                    if not self.presence[key]:
                        del self.presence[key]

    def update_presence(
        self, websocket: WebSocket, user: User, entity: str, entity_id: str, join: bool
    ) -> list[dict[str, str]]:
        key = (entity, entity_id)
        role_val = user.role.value if hasattr(user.role, "value") else str(user.role)
        if join:
            self.presence[key][str(user.id)] = {"name": user.full_name, "role": role_val}
            if websocket in self.socket_presence:
                self.socket_presence[websocket][1].add(key)
        else:
            if key in self.presence:
                self.presence[key].pop(str(user.id), None)
                if not self.presence[key]:
                    del self.presence[key]
            if websocket in self.socket_presence:
                self.socket_presence[websocket][1].discard(key)
        return list(self.presence.get(key, {}).values())

    def get_viewers(self, entity: str, entity_id: str) -> list[dict[str, str]]:
        return list(self.presence.get((entity, entity_id), {}).values())

    async def broadcast_to_room(self, room: str, event_type: str, payload: dict[str, Any]) -> None:
        """Broadcast contract-compliant JSON message to all active sockets in a room."""
        envelope = {
            **payload,
            "event": event_type,
            "data": payload,
        }
        message = json.dumps(envelope)
        sockets = list(self.rooms.get(room, []))
        for socket in sockets:
            try:
                await socket.send_text(message)
            except Exception:
                self.disconnect(socket)

    async def broadcast_to_unit(
        self, unit_id: str | int, event_type: str, payload: dict[str, Any]
    ) -> None:
        """Broadcast event to all connected personnel in a unit."""
        await self.broadcast_to_room(f"unit_{unit_id}", event_type, payload)

    async def broadcast_to_squad(
        self, squad_id: str | int, event_type: str, payload: dict[str, Any]
    ) -> None:
        """Broadcast event to all connected personnel in a squad."""
        await self.broadcast_to_room(f"squad_{squad_id}", event_type, payload)

    async def send_to_user(
        self, user_id: str | int, event_type: str, payload: dict[str, Any]
    ) -> None:
        """Send direct notification to a specific user."""
        await self.broadcast_to_room(f"user_{user_id}", event_type, payload)


manager = ConnectionManager()


def authenticate_ws(websocket: WebSocket, db: Session) -> User | None:
    """Extract and validate authentication token from cookies or query parameters."""
    token = websocket.cookies.get("access_token")
    if not token:
        token = websocket.query_params.get("token")

    if not token:
        return None

    try:
        payload = decode_token(token, expected_type=TOKEN_TYPE_ACCESS)
        sub = payload["sub"]
        user_id = str(sub)
        user = db.query(User).filter(User.id == user_id).first()
        if user and user.is_active and not getattr(user, "must_change_password", False):
            return user
    except Exception:
        return None

    return None


def authorize_presence_target(
    db: Session,
    user: User,
    entity: str,
    entity_id: str,
) -> bool:
    """Validate that an active user is authorized to view/join presence on a resource."""
    if not user or not user.is_active or getattr(user, "must_change_password", False):
        return False
    clean_entity = str(entity or "").strip().lower()
    clean_id = str(entity_id or "").strip()
    if not clean_entity or not clean_id or not user.unit_id:
        return False

    role_val = user.role.value if hasattr(user.role, "value") else str(user.role)
    _, user_squad = _get_assigned_scope_ids(user)

    try:
        if clean_entity in {"attendance_sheet", "sheet"}:
            sheet = db.query(AttendanceSheet).filter(AttendanceSheet.id == clean_id).first()
            if not sheet:
                return False
            if role_val in {"Cadet", "CADET"}:
                return str(user.unit_id) == str(sheet.unit_id) and (
                    bool(user_squad) and str(user_squad) == str(sheet.squad_id)
                )
            enforce_scope(
                user,
                target_unit_id=sheet.unit_id,
                target_contingent_id=sheet.contingent_id,
                target_company_id=sheet.company_id,
                target_squad_id=sheet.squad_id,
            )
            return True

        if clean_entity in {"leave_request", "leave"}:
            leave = db.query(LeaveRequest).filter(LeaveRequest.id == clean_id).first()
            if not leave:
                return False
            cadet_prof = leave.cadet
            cadet_user_id = (
                cadet_prof.user_id
                if (cadet_prof and hasattr(cadet_prof, "user_id"))
                else leave.cadet_id
            )
            if role_val in {"Cadet", "CADET"}:
                return str(cadet_user_id) == str(user.id)
            enforce_scope(
                user,
                target_unit_id=leave.unit_id,
                target_contingent_id=leave.contingent_id,
                target_company_id=leave.company_id,
                target_squad_id=leave.squad_id,
                target_cadet_id=cadet_user_id,
            )
            return True

        if clean_entity == "task":
            task = db.query(Task).filter(Task.id == clean_id).first()
            if not task:
                return False
            if role_val in {"Cadet", "CADET"}:
                if str(user.unit_id) != str(task.unit_id):
                    return False
                if task.assignee_id and str(task.assignee_id) == str(user.id):
                    return True
                return (
                    task.assignee_id is None
                    and bool(user_squad)
                    and str(task.squad_id) == str(user_squad)
                )
            if (
                role_val in {"Leader", "CADET_LEADER", "JUO"}
                and not task.squad_id
                and not task.assignee_id
                and str(task.created_by_id or "") != str(user.id)
            ):
                return False
            target_contingent_id = task.contingent_id
            target_company_id = None
            target_squad_id = task.squad_id
            if task.squad_id:
                sq = resolve_squad_scope(db, str(task.squad_id))
                target_contingent_id = sq.contingent_id
                target_company_id = sq.company_id
            enforce_scope(
                user,
                target_unit_id=task.unit_id,
                target_contingent_id=target_contingent_id,
                target_company_id=target_company_id,
                target_squad_id=target_squad_id,
                target_cadet_id=task.assignee_id,
            )
            return True

        if clean_entity == "squad":
            sq = resolve_squad_scope(db, clean_id)
            if role_val in {"Cadet", "CADET"}:
                return str(user.unit_id) == str(sq.unit_id) and (
                    bool(user_squad) and str(user_squad) == str(sq.id)
                )
            enforce_scope(
                user,
                target_unit_id=sq.unit_id,
                target_contingent_id=sq.contingent_id,
                target_company_id=sq.company_id,
                target_squad_id=sq.id,
            )
            return True

        if clean_entity == "company":
            if role_val in {"Cadet", "CADET", "Leader", "CADET_LEADER"}:
                return False
            comp = resolve_company_scope(db, clean_id)
            enforce_scope(
                user,
                target_unit_id=comp.unit_id,
                target_contingent_id=comp.contingent_id,
                target_company_id=comp.id,
            )
            return True
    except HTTPException:
        return False

    return False


@router.websocket("/ws")
async def websocket_endpoint(
    websocket: WebSocket,
    db: Session = Depends(get_db),
):
    """Authenticated WebSocket endpoint supporting room-based realtime dispatch & presence."""
    user = authenticate_ws(websocket, db)
    if not user:
        try:
            await websocket.close(code=4401)
        except Exception:
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    await manager.connect(websocket, user)
    try:
        while True:
            data = await websocket.receive_text()
            if data == "ping":
                await websocket.send_text("pong")
                continue
            try:
                msg = json.loads(data)
            except json.JSONDecodeError:
                continue
            if isinstance(msg, dict) and msg.get("type") in {"presence.join", "presence.leave"}:
                entity = str(msg.get("entity") or "attendance_sheet")
                entity_id = str(msg.get("entity_id") or "")
                is_join = msg.get("type") == "presence.join"
                if not authorize_presence_target(db, user, entity, entity_id):
                    if is_join:
                        await websocket.send_text(
                            json.dumps(
                                {
                                    "event": "error",
                                    "detail": (
                                        "Forbidden: Cannot subscribe to presence "
                                        "for this resource"
                                    ),
                                }
                            )
                        )
                    continue
                viewers = manager.update_presence(
                    websocket,
                    user,
                    entity=entity,
                    entity_id=entity_id,
                    join=is_join,
                )
                payload = {
                    "event": "presence.updated",
                    "scope_type": "UNIT",
                    "scope_id": str(user.unit_id or user.id),
                    "entity": entity,
                    "entity_id": entity_id,
                    "actor_id": str(user.id),
                    "at": datetime.now(timezone.utc).isoformat(),
                    "viewers": viewers,
                }
                envelope_text = json.dumps({**payload, "data": payload})
                unit_room = f"unit_{user.unit_id}" if user.unit_id else f"user_{user.id}"
                for target_ws in list(manager.rooms.get(unit_room, [])):
                    sock_uid = manager.socket_users.get(target_ws)
                    if sock_uid == str(user.id):
                        sock_user = user
                    elif sock_uid:
                        sock_user = db.query(User).filter(User.id == sock_uid).first()
                    else:
                        sock_user = None
                    if sock_user and authorize_presence_target(db, sock_user, entity, entity_id):
                        try:
                            await target_ws.send_text(envelope_text)
                        except Exception:
                            manager.disconnect(target_ws)
    except WebSocketDisconnect:
        manager.disconnect(websocket)
    except Exception:
        manager.disconnect(websocket)


async def publish(
    event: str,
    scope_type: str,
    scope_id: str | int,
    entity: str,
    entity_id: str | int,
    actor_id: str | int,
) -> None:
    """Publish a contract-compliant realtime event to a scoped WebSocket room."""
    now_iso = datetime.now(timezone.utc).isoformat()
    envelope = {
        "event": event,
        "scope_type": str(scope_type),
        "scope_id": str(scope_id),
        "entity": str(entity),
        "entity_id": str(entity_id),
        "actor_id": str(actor_id),
        "at": now_iso,
    }
    room = f"{str(scope_type).lower()}_{scope_id}"
    await manager.broadcast_to_room(room, event, envelope)
