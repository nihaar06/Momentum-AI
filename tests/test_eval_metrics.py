"""Metrics and dataset sanity for the retrieval evaluation (no database)."""
import json
from pathlib import Path

import pytest

from evals.metrics import first_hit_rank, mrr, recall_at, summarize
from src.services import materials
from src.services.rag import task_chunk_text

EVALS = Path(__file__).resolve().parent.parent / "evals"


def test_first_hit_rank():
    chunks = [{"content": "a"}, {"content": "WH-4012 quota"}, {"content": "WH-4012 again"}]
    assert first_hit_rank(chunks, "WH-4012") == 2
    assert first_hit_rank(chunks, "missing") is None


def test_recall_and_mrr():
    ranks = [1, 3, None, 2]
    assert recall_at(ranks, 1) == 0.25
    assert recall_at(ranks, 3) == 0.75
    assert mrr(ranks) == pytest.approx((1 + 1 / 3 + 0 + 1 / 2) / 4)
    s = summarize(ranks, [True, True, False, True])
    assert s["n"] == 4 and s["in_context"] == 0.75


def _offline_chunks(data):
    """The chunks the production code would store, built without a database."""
    out = [task_chunk_text({"week_number": t["week"], "day_number": t["day"], "weekly_goal": t["goal"],
                            "task_text": t["text"], "category": t["category"], "effort": t["effort"]})
           for t in data["tasks"]]
    for m in data["materials"]:
        text = (EVALS / "materials" / m["file"]).read_text(encoding="utf-8")
        chunks = materials.chunk_markdown(text) if m["source_type"] == "md" else materials.chunk_pages([(None, text)])
        out += [c["content"] for c in chunks]
    return out


def test_every_expected_phrase_exists_and_is_specific():
    data = json.loads((EVALS / "dataset.json").read_text(encoding="utf-8"))
    chunks = _offline_chunks(data)
    for q in data["questions"]:
        hits = [c for c in chunks if q["expect"] in c]
        # Overlapping text chunks may repeat a phrase; anything more is ambiguous.
        assert 1 <= len(hits) <= 2, (q["q"], q["expect"], len(hits))
    assert {q["kind"] for q in data["questions"]} == {"exact", "paraphrase", "task"}
