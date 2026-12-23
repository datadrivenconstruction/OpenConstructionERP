"""RFC 38 R10 / T5: measurements, BOQ positions and links sync live over the
presence rooms, and a client of another project never receives them."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update

from app.database import async_session_factory
from app.main import create_app
from app.modules.users.models import User
from tests.integration.test_collab_locks_ws import _add_project_member, _register_and_login

BASE = "/api/v1/collaboration_locks/presence/"


@pytest.fixture(scope="module")
def client() -> TestClient:
    with TestClient(create_app()) as c:
        yield c


def _h(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _project_with_boq(client: TestClient, token: str) -> tuple[str, str, str]:
    p = client.post("/api/v1/projects/", json={"name": "Live", "region": "DACH", "currency": "EUR"}, headers=_h(token))
    assert p.status_code == 201, p.text
    pid = str(p.json()["id"])
    b = client.post("/api/v1/boq/boqs/", json={"project_id": pid, "name": "Live BOQ"}, headers=_h(token))
    assert b.status_code == 201, b.text
    boq_id = b.json()["id"]
    pos = client.post(
        f"/api/v1/boq/boqs/{boq_id}/positions/",
        json={
            "boq_id": boq_id,
            "ordinal": "01.001",
            "description": "Slab sleeves",
            "unit": "pcs",
            "quantity": 1,
            "unit_rate": 2,
        },
        headers=_h(token),
    )
    assert pos.status_code == 201, pos.text
    return pid, boq_id, str(pos.json()["id"])


async def _make_editor(user_id: str) -> None:
    async with async_session_factory() as s:
        await s.execute(update(User).where(User.id == uuid.UUID(user_id)).values(role="editor"))
        await s.commit()


def _document(client: TestClient, token: str, project_id: str) -> str:
    r = client.post(
        "/api/v1/documents/upload/",
        params={"project_id": project_id},
        files={"file": ("plan.pdf", b"%PDF-1.4\n%%EOF\n", "application/pdf")},
        headers=_h(token),
    )
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


def _open(client: TestClient, kind: str, entity_id: str, token: str):
    ws = client.websocket_connect(f"{BASE}?entity_type={kind}&entity_id={entity_id}")
    sock = ws.__enter__()
    sock.send_json({"type": "auth", "token": token})
    assert sock.receive_json()["event"] == "presence_snapshot"
    return ws, sock


def _next_change(sock, entity: str, op: str | None = None) -> dict:
    for _ in range(8):
        frame = sock.receive_json()
        if frame["event"] == "entity_changed" and frame["entity"] == entity and (op is None or frame["op"] == op):
            return frame
    raise AssertionError(f"no entity_changed/{entity} frame")


def test_t5_two_clients_see_each_others_edits_and_presence(client: TestClient) -> None:
    alice, alice_id = _register_and_login(client, "lsa")
    # Only the database's first account is admin; uploading a document takes at least an editor.
    client.portal.call(_make_editor, alice_id)
    bob, bob_id = _register_and_login(client, "lsb")
    pid, boq_id, position_id = _project_with_boq(client, alice)
    _add_project_member(client, alice, pid, bob_id)
    doc_id = _document(client, alice, pid)

    ws_a, a = _open(client, "boq", boq_id, alice)
    ws_b, b = _open(client, "boq", boq_id, bob)
    try:
        # Presence: Alice learns Bob joined.
        assert a.receive_json()["event"] == "presence_join"

        # Position edit by Alice reaches Bob with its version.
        r = client.patch(f"/api/v1/boq/positions/{position_id}", json={"quantity": 5}, headers=_h(alice))
        assert r.status_code == 200, r.text
        frame = _next_change(b, "position", "updated")
        assert frame["id"] == position_id and frame["boq_id"] == boq_id
        assert frame["version"] is not None

        # Measurement on a document: Bob watches the document room while Alice draws.
        wd_a, da = _open(client, "document", doc_id, alice)
        wd_b, db = _open(client, "document", doc_id, bob)
        try:
            assert da.receive_json()["event"] == "presence_join"
            m = client.post(
                "/api/v1/takeoff/measurements/",
                json={
                    "project_id": pid,
                    "document_id": doc_id,
                    "type": "count",
                    "count_value": 3,
                    "measurement_unit": "pcs",
                    "points": [{"x": 1, "y": 1}],
                },
                headers=_h(alice),
            )
            assert m.status_code == 201, m.text
            mid = m.json()["id"]
            created = _next_change(db, "measurement", "created")
            assert created["id"] == mid and created["document_id"] == doc_id

            # Link measurement <-> position reaches the BOQ room and the document room.
            lk = client.post(
                f"/api/v1/takeoff/measurements/{mid}/link-to-boq/",
                json={"boq_position_id": position_id},
                headers=_h(alice),
            )
            assert lk.status_code == 200, lk.text
            assert _next_change(b, "link", "created")["position_id"] == position_id
            assert _next_change(db, "link", "created")["id"] == mid

            d = client.delete(f"/api/v1/takeoff/measurements/{mid}", headers=_h(alice))
            assert d.status_code in (200, 204), d.text
            assert _next_change(db, "measurement", "deleted")["id"] == mid
        finally:
            wd_b.__exit__(None, None, None)
            wd_a.__exit__(None, None, None)
    finally:
        ws_b.__exit__(None, None, None)
        # Presence: Alice sees Bob leave.
        leave = a.receive_json()
        while leave["event"] != "presence_leave":
            leave = a.receive_json()
        assert leave["user_id"] == bob_id
        ws_a.__exit__(None, None, None)


def test_other_project_never_receives_events(client: TestClient) -> None:
    alice, _ = _register_and_login(client, "isoa")
    mallory, _ = _register_and_login(client, "isom")
    pid_a, boq_a, position_a = _project_with_boq(client, alice)
    _, boq_m, _ = _project_with_boq(client, mallory)

    # Joining a foreign room is refused outright.
    with client.websocket_connect(f"{BASE}?entity_type=boq&entity_id={boq_a}") as ws:
        ws.send_json({"type": "auth", "token": mallory})
        with pytest.raises(Exception) as exc:
            ws.receive_json()
        assert getattr(exc.value, "code", None) == 1008

    # Her own room stays silent while A's data changes.
    ws_m, m = _open(client, "boq", boq_m, mallory)
    ws_a, a = _open(client, "boq", boq_a, alice)
    try:
        r = client.patch(f"/api/v1/boq/positions/{position_a}", json={"quantity": 9}, headers=_h(alice))
        assert r.status_code == 200, r.text
        _next_change(a, "position", "updated")
        m.send_text("ping")
        assert m.receive_json()["event"] == "pong"  # nothing else was queued ahead of the pong
    finally:
        ws_a.__exit__(None, None, None)
        ws_m.__exit__(None, None, None)
    assert uuid.UUID(boq_a) != uuid.UUID(boq_m)
