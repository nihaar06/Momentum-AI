"""Task indexing. Database and embeddings are faked; no network calls."""
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

from src.services import embeddings, rag

USER = "11111111-1111-1111-1111-111111111111"
TASKS = [
    {"id": "t1", "week_number": 1, "day_number": 1, "weekly_goal": "SQL basics",
     "task_text": "Learn SELECT", "category": "reading", "effort": "light", "completed": True},
    {"id": "t2", "week_number": 1, "day_number": 2, "weekly_goal": "SQL basics",
     "task_text": "Practice WHERE", "category": "practice", "effort": None, "completed": False},
]


@pytest.fixture
def fake_op(monkeypatch):
    op = MagicMock()
    op.get_task_index_document.return_value = None
    op.create_document.return_value = {"document_id": 42}
    op.get_roadmap_tasks.return_value = TASKS
    monkeypatch.setattr(rag, "op", op)
    return op


@pytest.fixture
def fake_embed(monkeypatch):
    calls = []

    def embed(texts):
        calls.append(texts)
        return [[float(i)] * 3 for i in range(len(texts))]

    monkeypatch.setattr(embeddings, "embed_texts", embed)
    return calls


def test_chunk_text_has_position_goal_task_and_tags():
    text = rag.task_chunk_text(TASKS[0])
    assert text.splitlines() == [
        "Week 1, Day 1",
        "Weekly goal: SQL basics",
        "Task: Learn SELECT",
        "Type: reading, light",
    ]


def test_chunk_text_skips_missing_fields():
    text = rag.task_chunk_text({"week_number": 2, "day_number": 3, "task_text": "Build"})
    assert text == "Week 2, Day 3\nTask: Build"


def test_index_embeds_all_tasks_in_one_request(fake_op, fake_embed):
    assert rag.index_roadmap_tasks(USER, 7) == 2
    assert len(fake_embed) == 1 and len(fake_embed[0]) == 2

    doc = fake_op.create_document.call_args.args[0]
    assert doc == {"user_id": USER, "roadmap_id": 7, "title": "Roadmap tasks",
                   "source_type": "roadmap_task", "status": "processing"}

    rows = fake_op.add_document_chunks.call_args.args[0]
    assert [r["task_id"] for r in rows] == ["t1", "t2"]
    assert [r["chunk_index"] for r in rows] == [0, 1]
    assert rows[1]["metadata"] == {"week_number": 1, "day_number": 2}
    assert all(r["user_id"] == USER and r["roadmap_id"] == 7 and r["document_id"] == 42 for r in rows)
    fake_op.update_document.assert_called_once_with(42, {"status": "ready", "chunk_count": 2})


def test_reindex_replaces_the_old_document(fake_op, fake_embed):
    fake_op.get_task_index_document.return_value = {"document_id": 5}
    rag.index_roadmap_tasks(USER, 7)
    fake_op.delete_document.assert_called_once_with(5)


def test_embedding_failure_marks_document_failed(fake_op, monkeypatch):
    def fail(texts):
        raise embeddings.EmbeddingError("quota exceeded")

    monkeypatch.setattr(embeddings, "embed_texts", fail)
    with pytest.raises(embeddings.EmbeddingError):
        rag.index_roadmap_tasks(USER, 7)
    fake_op.add_document_chunks.assert_not_called()
    fields = fake_op.update_document.call_args.args[1]
    assert fields["status"] == "failed" and "quota exceeded" in fields["error"]


def test_safe_indexing_never_raises(fake_op, monkeypatch):
    monkeypatch.setattr(rag, "index_roadmap_tasks", MagicMock(side_effect=RuntimeError("boom")))
    rag.index_roadmap_tasks_safely(USER, 7)  # logged, not raised


def _doc(status, age_minutes=0):
    created = datetime.now(timezone.utc) - timedelta(minutes=age_minutes)
    return {"document_id": 1, "status": status, "created_at": created.isoformat()}


@pytest.mark.parametrize("document,rebuilds", [
    (None, True),
    (_doc("ready"), False),
    (_doc("failed"), True),
    (_doc("processing", age_minutes=1), False),   # being built right now
    (_doc("processing", age_minutes=30), True),   # crashed mid-build
])
def test_ensure_task_index(fake_op, monkeypatch, document, rebuilds):
    fake_op.get_task_index_document.return_value = document
    build = MagicMock()
    monkeypatch.setattr(rag, "index_roadmap_tasks", build)
    rag.ensure_task_index(USER, 7)
    assert build.called == rebuilds


@pytest.mark.parametrize("provider,key_var", [
    ("openrouter", "OPENAI_API_KEY"),
    ("openai", "OPENAI_EMBEDDINGS_API_KEY"),
])
def test_missing_key_is_an_embedding_error(monkeypatch, provider, key_var):
    monkeypatch.setenv("EMBEDDINGS_PROVIDER", provider)
    for var in ("OPENAI_API_KEY", "OPEN_AI_API_KEY", "OPENAI_EMBEDDINGS_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    embeddings._client.cache_clear()
    with pytest.raises(embeddings.EmbeddingError, match=key_var):
        embeddings.embed_texts(["hello"])
    embeddings._client.cache_clear()


def test_unknown_provider_is_an_embedding_error(monkeypatch):
    monkeypatch.setenv("EMBEDDINGS_PROVIDER", "cohere")
    embeddings._client.cache_clear()
    with pytest.raises(embeddings.EmbeddingError, match="Unknown"):
        embeddings.embed_texts(["hello"])
    embeddings._client.cache_clear()


# --- balanced retrieval -------------------------------------------------------

def _c(kind, sim):
    return {"source_type": kind, "similarity": sim, "content": f"{kind}-{sim}"}


def test_materials_keep_their_slots_when_tasks_score_higher():
    candidates = [_c("roadmap_task", 0.9 - i / 100) for i in range(10)] + [_c("md", 0.4), _c("pdf", 0.35)]
    picked = rag.select_balanced(candidates, max_materials=4, max_tasks=3)
    kinds = [c["source_type"] for c in picked]
    assert kinds.count("roadmap_task") == 3
    assert {"md", "pdf"} <= set(kinds)
    assert [c["similarity"] for c in picked] == sorted((c["similarity"] for c in picked), reverse=True)


@pytest.fixture
def search_op(monkeypatch):
    op = MagicMock()
    op.match_chunks.return_value = [_c("md", 0.5)] * 6 + [_c("roadmap_task", 0.6)] * 6
    op.match_chunks_hybrid.return_value = op.match_chunks.return_value
    monkeypatch.setattr(rag, "op", op)
    monkeypatch.setattr(embeddings, "embed_query", lambda q: [0.0] * 3)
    return op


def test_vector_mode_asks_for_a_candidate_pool(search_op, monkeypatch):
    monkeypatch.setattr(rag, "RETRIEVAL_MODE", "vector")
    picked = rag.retrieve("u", 1, "q")
    assert search_op.match_chunks.call_args.args[3] == rag.CANDIDATE_POOL
    search_op.match_chunks_hybrid.assert_not_called()
    assert len(picked) == rag.MAX_MATERIAL_CHUNKS + rag.MAX_TASK_CHUNKS


def test_hybrid_mode_passes_the_question_text(search_op, monkeypatch):
    monkeypatch.setattr(rag, "RETRIEVAL_MODE", "hybrid")
    rag.retrieve("u", 1, "What is WH-4012?")
    args = search_op.match_chunks_hybrid.call_args.args
    assert args[1] == "What is WH-4012?" and args[4] == rag.CANDIDATE_POOL
    search_op.match_chunks.assert_not_called()


def test_hybrid_falls_back_to_vector_search(search_op, monkeypatch):
    monkeypatch.setattr(rag, "RETRIEVAL_MODE", "hybrid")
    search_op.match_chunks_hybrid.side_effect = ValueError("function does not exist")
    assert rag.retrieve("u", 1, "q")
    search_op.match_chunks.assert_called_once()


def test_hybrid_results_are_ordered_by_fused_score():
    a = {"source_type": "md", "similarity": 0.30, "score": 0.032}   # keyword + vector hit
    b = {"source_type": "md", "similarity": 0.45, "score": 0.016}   # vector only
    assert rag.select_balanced([b, a], 4, 3) == [a, b]
