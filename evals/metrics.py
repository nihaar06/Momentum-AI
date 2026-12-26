"""Retrieval metrics for the evaluation in evals/run_eval.py. Pure functions,
so they are unit-tested without a database (tests/test_eval_metrics.py)."""


def first_hit_rank(chunks: list[dict], expect: str) -> int | None:
    """1-based rank of the first chunk whose content contains `expect`."""
    for i, chunk in enumerate(chunks, start=1):
        if expect in (chunk.get("content") or ""):
            return i
    return None


def recall_at(ranks: list[int | None], k: int) -> float:
    """Share of questions whose expected passage is in the top k."""
    return sum(1 for r in ranks if r is not None and r <= k) / len(ranks) if ranks else 0.0


def mrr(ranks: list[int | None]) -> float:
    """Mean reciprocal rank: 1 for rank 1, 1/2 for rank 2, 0 when missed."""
    return sum(1 / r for r in ranks if r) / len(ranks) if ranks else 0.0


def summarize(ranks: list[int | None], in_context: list[bool], ks=(1, 3, 5)) -> dict:
    out = {f"recall@{k}": recall_at(ranks, k) for k in ks}
    out["mrr"] = mrr(ranks)
    out["in_context"] = sum(in_context) / len(in_context) if in_context else 0.0
    out["n"] = len(ranks)
    return out
