"""Materials endpoints. Database, storage and ingestion are mocked."""
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

import api
from src.auth import get_current_user_id
from src.services import materials

REAL_ASSERT_PUBLIC_HOST = materials._assert_public_host

ALICE = "11111111-1111-1111-1111-111111111111"
BOB = "22222222-2222-2222-2222-222222222222"
ROADMAP = 1
DOC = {"document_id": 5, "user_id": ALICE, "roadmap_id": ROADMAP, "title": "notes.md",
       "source_type": "md", "storage_path": f"{ALICE}/1/abc-notes.md", "status": "ready",
       "created_at": "2026-12-24T10:00:00+00:00"}
TASK_INDEX = {**DOC, "document_id": 6, "source_type": "roadmap_task", "storage_path": None}


@pytest.fixture
def env(monkeypatch):
    ss = MagicMock()
    ss.get_roadmap.side_effect = lambda user_id, roadmap_id: (
        {"roadmap_id": roadmap_id} if (user_id, roadmap_id) == (ALICE, ROADMAP) else None)
    monkeypatch.setattr(api, "ss", ss)

    op = MagicMock()
    op.list_documents.return_value = [DOC, TASK_INDEX]
    op.get_document.side_effect = lambda i: {5: DOC, 6: TASK_INDEX}.get(i)
    op.create_document.side_effect = lambda payload: {**payload, "document_id": 99,
                                                      "created_at": "2026-12-24T11:00:00+00:00"}
    monkeypatch.setattr(materials, "op", op)
    monkeypatch.setattr(materials, "ingest_file", MagicMock())
    monkeypatch.setattr(materials, "ingest_url", MagicMock())
    monkeypatch.setattr(materials, "_assert_public_host", MagicMock())  # no DNS in tests
    yield ss, op
    api.app.dependency_overrides.clear()


def client_as(user_id):
    api.app.dependency_overrides[get_current_user_id] = lambda: user_id
    return TestClient(api.app)


def upload(client, name="notes.md", data=b"# Joins\n\nINNER JOIN...", roadmap=ROADMAP):
    return client.post(f"/roadmap/{roadmap}/documents", files={"file": (name, data)})


def test_list_shows_materials_but_not_the_task_index(env):
    resp = client_as(ALICE).get(f"/roadmap/{ROADMAP}/documents")
    assert resp.status_code == 200
    assert [d["document_id"] for d in resp.json()] == [5]
    assert "storage_path" not in resp.json()[0] and "user_id" not in resp.json()[0]


def test_other_user_cannot_list_upload_or_add_urls(env):
    client = client_as(BOB)
    assert client.get(f"/roadmap/{ROADMAP}/documents").status_code == 404
    assert upload(client).status_code == 404
    assert client.post(f"/roadmap/{ROADMAP}/documents/url", json={"url": "https://example.com/x"}).status_code == 404
    materials.op.upload_material.assert_not_called()


def test_upload_stores_file_and_schedules_ingestion(env):
    _, op = env
    resp = upload(client_as(ALICE))
    assert resp.status_code == 201
    assert resp.json()["status"] == "processing" and resp.json()["source_type"] == "md"

    path = op.upload_material.call_args.args[0]
    assert path.startswith(f"{ALICE}/{ROADMAP}/") and path.endswith("-notes.md")
    created = op.create_document.call_args.args[0]
    assert created["user_id"] == ALICE and created["storage_path"] == path
    document, data = materials.ingest_file.call_args.args
    assert document["document_id"] == 99 and data.startswith(b"# Joins")


def test_upload_rejects_unsupported_and_fake_files(env):
    client = client_as(ALICE)
    assert upload(client, "slides.pptx", b"PK..").status_code == 415
    assert upload(client, "fake.pdf", b"<html>").status_code == 415
    materials.op.upload_material.assert_not_called()


def test_upload_rejects_large_files(env, monkeypatch):
    monkeypatch.setattr(materials, "MAX_FILE_BYTES", 10)
    assert upload(client_as(ALICE), data=b"x" * 11).status_code == 413


def test_material_limit_per_roadmap(env, monkeypatch):
    monkeypatch.setattr(materials, "MAX_DOCUMENTS_PER_ROADMAP", 1)   # DOC already exists
    resp = upload(client_as(ALICE))
    assert resp.status_code == 409 and "at most 1" in resp.json()["detail"]


def test_failed_row_insert_removes_the_stored_file(env):
    _, op = env
    op.create_document.side_effect = ValueError("db down")
    with pytest.raises(ValueError):
        upload(client_as(ALICE))
    assert op.remove_materials.call_args.args[0] == [op.upload_material.call_args.args[0]]


def test_add_url(env):
    _, op = env
    resp = client_as(ALICE).post(f"/roadmap/{ROADMAP}/documents/url", json={"url": "https://docs.example.com/joins"})
    assert resp.status_code == 201
    created = op.create_document.call_args.args[0]
    assert created["source_type"] == "url" and created["source_url"] == "https://docs.example.com/joins"
    materials.ingest_url.assert_called_once()


def test_add_url_rejects_non_http(env):
    resp = client_as(ALICE).post(f"/roadmap/{ROADMAP}/documents/url", json={"url": "ftp://example.com/file"})
    assert resp.status_code == 422
    materials.ingest_url.assert_not_called()


def test_add_url_rejects_private_address_without_saving(env, monkeypatch):
    _, op = env
    monkeypatch.setattr(materials, "_assert_public_host", REAL_ASSERT_PUBLIC_HOST)
    resp = client_as(ALICE).post(f"/roadmap/{ROADMAP}/documents/url", json={"url": "http://localhost:8000"})
    assert resp.status_code == 422
    assert "not a public website" in resp.json()["detail"]
    op.create_document.assert_not_called()
    materials.ingest_url.assert_not_called()


def test_delete_removes_row_and_file(env):
    _, op = env
    assert client_as(ALICE).delete("/documents/5").status_code == 200
    op.delete_document.assert_called_once_with(5)
    op.remove_materials.assert_called_once_with([DOC["storage_path"]])


@pytest.mark.parametrize("user,doc_id", [(BOB, 5), (ALICE, 6), (ALICE, 404)])
def test_delete_refuses_others_internal_or_missing(env, user, doc_id):
    _, op = env
    assert client_as(user).delete(f"/documents/{doc_id}").status_code == 404
    op.delete_document.assert_not_called()


def test_deleting_a_roadmap_removes_its_stored_files(env):
    ss, op = env
    assert client_as(ALICE).delete(f"/roadmap/{ROADMAP}").status_code == 200
    ss.delete_roadmap.assert_called_once_with(ROADMAP, ALICE)
    op.remove_materials.assert_called_once_with([DOC["storage_path"]])
