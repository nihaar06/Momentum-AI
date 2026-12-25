"""Endpoint ownership checks. The database layer is mocked; no Supabase calls."""
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

import api
from src.auth import get_current_user_id

ALICE = "11111111-1111-1111-1111-111111111111"
BOB = "22222222-2222-2222-2222-222222222222"
ALICE_ROADMAP = 1
ALICE_TASK = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"

ROADMAPS = {(ALICE, ALICE_ROADMAP): {"roadmap_id": ALICE_ROADMAP, "user_id": ALICE}}
TASKS = {ALICE_TASK: {"id": ALICE_TASK, "roadmap_id": ALICE_ROADMAP, "day_number": 1, "completed": False}}


@pytest.fixture
def fake_ss(monkeypatch):
    ss = MagicMock()
    ss.get_roadmap.side_effect = lambda user_id, roadmap_id: ROADMAPS.get((user_id, roadmap_id))
    ss.get_roadmap_task.side_effect = lambda task_id: TASKS.get(task_id)
    ss.list_roadmaps.side_effect = lambda user_id: [r for (u, _), r in ROADMAPS.items() if u == user_id]
    ss.get_roadmap_tasks.return_value = list(TASKS.values())
    ss.get_roadmap_tasks_by_week.return_value = list(TASKS.values())
    ss.get_roadmap_weeks.return_value = []
    monkeypatch.setattr(api, "ss", ss)
    monkeypatch.setattr(api, "ai_roadmap_assistant", MagicMock(return_value={"response": "answer"}))
    monkeypatch.setattr(api, "index_roadmap_tasks_safely", MagicMock())
    materials_op = MagicMock()
    materials_op.list_documents.return_value = []
    monkeypatch.setattr(api.materials, "op", materials_op)
    return ss


def client_as(user_id):
    api.app.dependency_overrides[get_current_user_id] = lambda: user_id
    return TestClient(api.app)


@pytest.fixture(autouse=True)
def clear_overrides():
    yield
    api.app.dependency_overrides.clear()


def test_requests_without_token_are_rejected(fake_ss):
    client = TestClient(api.app)
    assert client.get("/roadmaps").status_code == 401
    assert client.get(f"/roadmap/{ALICE_ROADMAP}").status_code == 401
    assert client.post("/task/update", json={"task_id": ALICE_TASK, "completed": True}).status_code == 401
    assert client.get("/health").status_code == 200


def test_user_id_comes_from_token_not_from_query(fake_ss):
    resp = client_as(BOB).get(f"/roadmaps?user_id={ALICE}")
    assert resp.status_code == 200
    fake_ss.list_roadmaps.assert_called_once_with(BOB)
    assert resp.json() == []


def test_generate_uses_token_user_and_ignores_body_user_id(fake_ss):
    fake_ss.generate_and_persist_roadmap.return_value = {"roadmap_id": 9}
    body = {"user_id": ALICE, "goal": "SQL", "duration_weeks": 2, "daily_hours": 1, "level": "beginner"}
    assert client_as(BOB).post("/generate_roadmap", json=body).status_code == 200
    kwargs = fake_ss.generate_and_persist_roadmap.call_args.kwargs
    assert kwargs["user_id"] == BOB
    assert "user_id" not in kwargs["input_data"]
    # The new roadmap's tasks are indexed for RAG in the background.
    api.index_roadmap_tasks_safely.assert_called_once_with(BOB, 9)


@pytest.mark.parametrize("method,path", [
    ("get", f"/roadmap/{ALICE_ROADMAP}"),
    ("get", f"/roadmap/{ALICE_ROADMAP}/weeks"),
    ("get", f"/roadmap/{ALICE_ROADMAP}/week/1"),
    ("delete", f"/roadmap/{ALICE_ROADMAP}"),
])
def test_other_users_roadmap_is_not_found(fake_ss, method, path):
    assert getattr(client_as(BOB), method)(path).status_code == 404
    fake_ss.get_roadmap_tasks.assert_not_called()
    fake_ss.delete_roadmap.assert_not_called()


def test_owner_can_read_and_delete_roadmap(fake_ss):
    client = client_as(ALICE)
    assert client.get(f"/roadmap/{ALICE_ROADMAP}").status_code == 200
    assert client.get(f"/roadmap/{ALICE_ROADMAP}/week/1").json()["progress"] == 0
    assert client.delete(f"/roadmap/{ALICE_ROADMAP}").status_code == 200
    fake_ss.delete_roadmap.assert_called_once_with(ALICE_ROADMAP, ALICE)


def test_other_user_cannot_update_task(fake_ss):
    resp = client_as(BOB).post("/task/update", json={"task_id": ALICE_TASK, "completed": True})
    assert resp.status_code == 404
    fake_ss.update_roadmap_task_status.assert_not_called()


def test_owner_can_update_task(fake_ss):
    resp = client_as(ALICE).post("/task/update", json={"task_id": ALICE_TASK, "completed": True})
    assert resp.status_code == 200
    fake_ss.update_roadmap_task_status.assert_called_once_with(ALICE_TASK, True)


def test_malformed_task_id_is_422(fake_ss):
    resp = client_as(ALICE).post("/task/update", json={"task_id": "12", "completed": True})
    assert resp.status_code == 422


def test_assistant_checks_roadmap_owner(fake_ss):
    body = {"roadmap_id": ALICE_ROADMAP, "input_data": "What is today about?"}
    assert client_as(BOB).post("/ask-assistant", json=body).status_code == 404
    api.ai_roadmap_assistant.assert_not_called()

    resp = client_as(ALICE).post("/ask-assistant", json=body)
    assert resp.json() == {"response": "answer"}
    api.ai_roadmap_assistant.assert_called_once_with(ALICE, ALICE_ROADMAP, "What is today about?", None, None)


@pytest.mark.parametrize("body", [
    {"roadmap_id": ALICE_ROADMAP, "input_data": "hi"},              # too short
    {"roadmap_id": ALICE_ROADMAP, "input_data": "x" * 2001},        # too long
    {"roadmap_id": ALICE_ROADMAP, "input_data": "Hello", "week_number": 0},
])
def test_assistant_rejects_invalid_input(fake_ss, body):
    assert client_as(ALICE).post("/ask-assistant", json=body).status_code == 422
    api.ai_roadmap_assistant.assert_not_called()


def test_assistant_failure_is_502_not_a_stack_trace(fake_ss):
    api.ai_roadmap_assistant.side_effect = RuntimeError("LLM down")
    body = {"roadmap_id": ALICE_ROADMAP, "input_data": "What is today about?"}
    resp = client_as(ALICE).post("/ask-assistant", json=body)
    assert resp.status_code == 502
    assert resp.json() == {"detail": "The assistant is unavailable right now"}
