"""
Retrieval-augmented generation over a roadmap's content.

Phase 1 indexes the roadmap's own tasks: one chunk per task, embedded and
stored in document_chunks under a single 'roadmap_task' document per roadmap.
Phase 2 will add uploaded materials as further documents in the same tables,
so retrieval below already searches every 'ready' document of the roadmap.
"""
import logging
import os
from datetime import datetime, timedelta, timezone

from src.dao.db import ops
from src.services import embeddings

log = logging.getLogger(__name__)
op = ops()

TASK_INDEX_TITLE = "Roadmap tasks"
# A 'processing' index older than this is assumed to have crashed mid-build.
STALE_AFTER = timedelta(minutes=5)
# Retrieval keeps separate slots for the user's materials and for roadmap
# tasks. A roadmap has ~60 task chunks; with one shared top-k, tasks crowded
# uploaded materials out of mixed questions.
MAX_MATERIAL_CHUNKS = 4
MAX_TASK_CHUNKS = 3
CANDIDATE_POOL = 30
# Keyword-only hits must still be at least this similar (see schema.sql).
KEYWORD_MIN_SIMILARITY = 0.15
# "hybrid" (vector + keyword, rank fusion) or "vector". Chosen by the
# evaluation in evals/ (see evals/README.md); overridable for experiments.
RETRIEVAL_MODE = os.getenv("RETRIEVAL_MODE", "hybrid").lower()
# Below this cosine similarity a chunk is almost never relevant for
# text-embedding-3-small; it keeps unrelated tasks out of the prompt.
MIN_SIMILARITY = 0.25


def task_chunk_text(task: dict) -> str:
    """The text embedded for one task. Week/day and the weekly goal are part of
    it, so questions like "when do I learn joins?" can match on either."""
    parts = [f"Week {task['week_number']}, Day {task['day_number']}"]
    if task.get("weekly_goal"):
        parts.append(f"Weekly goal: {task['weekly_goal']}")
    parts.append(f"Task: {task['task_text']}")
    tags = [t for t in (task.get("category"), task.get("effort")) if t]
    if tags:
        parts.append(f"Type: {', '.join(tags)}")
    return "\n".join(parts)


def index_roadmap_tasks(user_id: str, roadmap_id: int) -> int:
    """(Re)builds the task index of a roadmap. Returns the number of chunks."""
    existing = op.get_task_index_document(roadmap_id)
    if existing:
        op.delete_document(existing["document_id"])  # cascades to its chunks

    document = op.create_document({
        "user_id": user_id,
        "roadmap_id": roadmap_id,
        "title": TASK_INDEX_TITLE,
        "source_type": "roadmap_task",
        "status": "processing",
    })
    if not document:
        raise ValueError("Could not create the task index document")

    try:
        tasks = op.get_roadmap_tasks(roadmap_id)
        texts = [task_chunk_text(t) for t in tasks]
        vectors = embeddings.embed_texts(texts)

        rows = [
            {
                "document_id": document["document_id"],
                "user_id": user_id,
                "roadmap_id": roadmap_id,
                "task_id": task["id"],
                "chunk_index": i,
                "content": text,
                "metadata": {
                    "week_number": task["week_number"],
                    "day_number": task["day_number"],
                },
                "embedding": vector,
            }
            for i, (task, text, vector) in enumerate(zip(tasks, texts, vectors))
        ]
        op.add_document_chunks(rows)
        op.update_document(document["document_id"], {"status": "ready", "chunk_count": len(rows)})
        return len(rows)
    except Exception as e:
        op.update_document(document["document_id"], {"status": "failed", "error": str(e)[:500]})
        raise


def _is_stale(document: dict) -> bool:
    created = datetime.fromisoformat(document["created_at"])
    if created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - created > STALE_AFTER


def ensure_task_index(user_id: str, roadmap_id: int) -> None:
    """Builds the task index if it is missing, failed or stuck.
    Lets roadmaps created before RAG existed index themselves on first use."""
    document = op.get_task_index_document(roadmap_id)
    if document and document["status"] == "ready":
        return
    if document and document["status"] == "processing" and not _is_stale(document):
        return  # another request is building it right now
    index_roadmap_tasks(user_id, roadmap_id)


def index_roadmap_tasks_safely(user_id: str, roadmap_id: int) -> None:
    """For background tasks: indexing failures are logged, never raised.
    The assistant retries via ensure_task_index on the next question."""
    try:
        count = index_roadmap_tasks(user_id, roadmap_id)
        log.info("Indexed %d tasks for roadmap %s", count, roadmap_id)
    except Exception:
        log.exception("Indexing tasks for roadmap %s failed", roadmap_id)


def retrieve(user_id: str, roadmap_id: int, question: str,
             max_materials: int = MAX_MATERIAL_CHUNKS, max_tasks: int = MAX_TASK_CHUNKS) -> list[dict]:
    """The chunks of this user's roadmap most similar to the question: up to
    max_materials from uploaded materials and up to max_tasks roadmap tasks,
    ordered by similarity. Raises embeddings.EmbeddingError when embeddings
    are unavailable."""
    query_vector = embeddings.embed_query(question)
    candidates = search(query_vector, question, user_id, roadmap_id, RETRIEVAL_MODE)
    return select_balanced(candidates, max_materials, max_tasks)


def search(query_vector, question: str, user_id: str, roadmap_id: int, mode: str = "hybrid") -> list[dict]:
    """Ranked candidates for a question. Hybrid falls back to vector search
    if the database function is unavailable (e.g. migration not applied)."""
    if mode == "hybrid":
        try:
            return op.match_chunks_hybrid(query_vector, question, user_id, roadmap_id,
                                          CANDIDATE_POOL, MIN_SIMILARITY, KEYWORD_MIN_SIMILARITY)
        except Exception:
            log.exception("Hybrid search failed; falling back to vector search")
    return op.match_chunks(query_vector, user_id, roadmap_id, CANDIDATE_POOL, MIN_SIMILARITY)


def _rank_key(chunk: dict) -> float:
    # Hybrid results carry a fused "score"; vector results only "similarity".
    return chunk.get("score", chunk.get("similarity", 0.0))


def select_balanced(candidates: list[dict], max_materials: int, max_tasks: int) -> list[dict]:
    """Best materials and best tasks, each within its own quota, best first."""
    ranked = sorted(candidates, key=_rank_key, reverse=True)
    tasks = [c for c in ranked if c.get("source_type") == "roadmap_task"][:max_tasks]
    materials = [c for c in ranked if c.get("source_type") != "roadmap_task"][:max_materials]
    return sorted(tasks + materials, key=_rank_key, reverse=True)
