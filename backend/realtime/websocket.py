"""WebSocket connection manager, scope-aware rooms, and realtime event distribution."""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

from database.models import User
from fastapi import APIRouter, Depends, WebSocket, WebSocketDisconnect, status
from sqlalchemy.orm import Session

from core.security import TOKEN_TYPE_ACCESS, decode_token
from database.session import get_db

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

    async def connect(self, websocket: WebSocket, user: User) -> None:
        """Accept connection and enroll socket in authorized scope rooms."""
        await websocket.accept()

        rooms_to_join = [f"user_{user.id}"]
        if user.unit_id:
            rooms_to_join.append(f"unit_{user.unit_id}")
            rooms_to_join.append(f"battalion_{user.unit_id}")
        if user.contingent_id:
            rooms_to_join.append(f"contingent_{user.contingent_id}")
        cadet_prof = getattr(user, "cadet_profile", None)
        company_id = getattr(cadet_prof, "company_id", None)
        squad_id = getattr(cadet_prof, "squad_id", getattr(user, "squad_id", None))
        from policy.permissions import _get_assigned_scope_ids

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

    def disconnect(self, websocket: WebSocket) -> None:
        """Remove disconnected socket from all subscribed rooms and presence entries."""
        joined_rooms = self.socket_rooms.pop(websocket, set())
        for room in joined_rooms:
            self.rooms[room].discard(websocket)
            if not self.rooms[room]:
                del self.rooms[room]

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
        if user and user.is_active:
            return user
    except Exception:
        return None

    return None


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
                viewers = manager.update_presence(
                    websocket,
                    user,
                    entity=entity,
                    entity_id=entity_id,
                    join=(msg.get("type") == "presence.join"),
                )
                scope_room = f"unit_{user.unit_id}" if user.unit_id else f"user_{user.id}"
                await manager.broadcast_to_room(
                    scope_room,
                    "presence.updated",
                    {
                        "event": "presence.updated",
                        "scope_type": "UNIT",
                        "scope_id": str(user.unit_id or user.id),
                        "entity": entity,
                        "entity_id": entity_id,
                        "actor_id": str(user.id),
                        "at": datetime.now(timezone.utc).isoformat(),
                        "viewers": viewers,
                    },
                )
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
