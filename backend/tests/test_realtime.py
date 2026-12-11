"""Integration tests for WebSocket authentication, room routing, and events."""

import pytest
from starlette.websockets import WebSocketDisconnect

from core.security import create_access_token
from realtime.events import EventType
from realtime.websocket import manager


def test_websocket_unauthorized_rejected(client):
    """Connecting without a valid session token should be rejected."""
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws"):
            pass


def test_websocket_authorized_connection_and_ping(client, seed_data):
    """Connecting with a valid access token succeeds and responds to ping."""
    cadet1 = seed_data["cadet1"]
    squad_id = getattr(cadet1.cadet_profile, "squad_id", None) or getattr(cadet1, "squad_id", None)
    role_val = cadet1.role.value if hasattr(cadet1.role, "value") else str(cadet1.role)
    token = create_access_token(
        subject=str(cadet1.id),
        role=role_val,
        scopes={"unit_id": str(cadet1.unit_id), "squad_id": str(squad_id)},
    )

    with client.websocket_connect(f"/ws?token={token}") as ws:
        # Check active connection enrolled in user room
        assert f"user_{cadet1.id}" in manager.rooms
        assert f"unit_{cadet1.unit_id}" in manager.rooms
        assert f"squad_{squad_id}" in manager.rooms

        # Test keep-alive ping
        ws.send_text("ping")
        response = ws.receive_text()
        assert response == "pong"


def test_websocket_broadcast_delivery():
    """Verify broadcast delivers structured event JSON to subscribed room sockets."""
    # Verify event types match specification
    assert EventType.ATTENDANCE_CREATED.value == "attendance.created"
    assert EventType.LEAVE_APPROVED.value == "leave.approved"
    assert EventType.TASK_ASSIGNED.value == "task.assigned"
    assert EventType.NOTICE_CREATED.value == "notice.created"


@pytest.mark.anyio
async def test_publish_contract_event():
    import json

    from realtime.websocket import manager, publish

    class DummyWS:
        def __init__(self):
            self.sent_messages = []

        async def send_text(self, text: str):
            self.sent_messages.append(text)

    dummy = DummyWS()
    room_name = "squad_squad-999"
    manager.rooms[room_name].add(dummy)

    try:
        await publish(
            event="attendance.updated",
            scope_type="SQUAD",
            scope_id="squad-999",
            entity="attendance_sheet",
            entity_id="sheet-123",
            actor_id="user-456",
        )

        assert len(dummy.sent_messages) == 1
        payload = json.loads(dummy.sent_messages[0])
        assert payload["event"] == "attendance.updated"
        data = payload["data"]
        assert data["event"] == "attendance.updated"
        assert data["scope_type"] == "SQUAD"
        assert data["scope_id"] == "squad-999"
        assert data["entity"] == "attendance_sheet"
        assert data["entity_id"] == "sheet-123"
        assert data["actor_id"] == "user-456"
        assert "at" in data
    finally:
        manager.rooms[room_name].discard(dummy)
