"""
Retrieval evaluation: vector search vs. hybrid (vector + keyword) search.

Creates a throwaway roadmap for the given user with the tasks and materials
in evals/dataset.json, indexes them with the production code, asks every
question with both retrieval methods, and reports:

- recall@k   share of questions whose expected passage is in the top k
- MRR        mean reciprocal rank of the expected passage
- in context share of questions whose passage reaches the model, i.e. survives
             the per-type quotas (rag.select_balanced) the assistant applies
- noise      passages sent to the model for off-topic questions

The roadmap (and with it every task, document and chunk) is deleted at the
end, also when the run fails.

Usage:  python -m evals.run_eval --user-id <auth user uuid> [--keep]
Cost:   one embedding call per material/task batch and per question (cents).
"""
import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(".env")

from evals.metrics import first_hit_rank, summarize  # noqa: E402
from src.dao.db import ops, sb  # noqa: E402
from src.services import embeddings, materials, rag  # noqa: E402

HERE = Path(__file__).parent
METHODS = ("vector", "hybrid")
op = ops()


def setup(user_id: str, data: dict) -> int:
    r = data["roadmap"]
    roadmap = op.add_roadmap(user_id, r["description"], r["level"], r["daily_hours"], r["duration_weeks"])
    rid = roadmap["roadmap_id"]
    op.add_roadmap_tasks([
        {"roadmap_id": rid, "week_number": t["week"], "day_number": t["day"], "weekly_goal": t["goal"],
         "task_text": t["text"], "category": t["category"], "effort": t["effort"]}
        for t in data["tasks"]
    ])
    rag.index_roadmap_tasks(user_id, rid)
    for m in data["materials"]:
        doc = op.create_document({"user_id": user_id, "roadmap_id": rid, "title": m["file"],
                                  "source_type": m["source_type"], "status": "processing"})
        materials.ingest_file(doc, (HERE / "materials" / m["file"]).read_bytes())
    docs = sb.table("documents").select("title,status,chunk_count,error").eq("roadmap_id", rid).execute().data
    failed = [d for d in docs if d["status"] != "ready"]
    if failed:
        raise RuntimeError(f"Indexing failed: {failed}")
    return rid


def check_dataset(rid: int, data: dict) -> None:
    """Every expected phrase must exist in at least one stored chunk."""
    contents = [c["content"] for c in
                sb.table("document_chunks").select("content").eq("roadmap_id", rid).execute().data]
    missing = [q["expect"] for q in data["questions"] if not any(q["expect"] in c for c in contents)]
    if missing:
        raise RuntimeError(f"Expected phrases not found in any chunk: {missing}")


def search(method: str, vector, question: str, user_id: str, rid: int) -> list[dict]:
    if method == "hybrid":
        return op.match_chunks_hybrid(vector, question, user_id, rid, rag.CANDIDATE_POOL,
                                      rag.MIN_SIMILARITY, rag.KEYWORD_MIN_SIMILARITY)
    return op.match_chunks(vector, user_id, rid, rag.CANDIDATE_POOL, rag.MIN_SIMILARITY)


def evaluate(user_id: str, rid: int, data: dict) -> dict:
    rows, noise = [], {m: [] for m in METHODS}
    for item in data["questions"]:
        vector = embeddings.embed_query(item["q"])
        row = {"q": item["q"], "kind": item["kind"], "expect": item["expect"]}
        for m in METHODS:
            ranked = search(m, vector, item["q"], user_id, rid)
            context = rag.select_balanced(ranked, rag.MAX_MATERIAL_CHUNKS, rag.MAX_TASK_CHUNKS)
            row[m] = {"rank": first_hit_rank(ranked, item["expect"]),
                      "in_context": first_hit_rank(context, item["expect"]) is not None,
                      "top": (ranked[0]["content"].splitlines()[0][:70] if ranked else None)}
        rows.append(row)
    for q in data["off_topic"]:
        vector = embeddings.embed_query(q)
        for m in METHODS:
            context = rag.select_balanced(search(m, vector, q, user_id, rid),
                                          rag.MAX_MATERIAL_CHUNKS, rag.MAX_TASK_CHUNKS)
            noise[m].append(len(context))
    return {"rows": rows, "noise": noise}


def report(result: dict, data: dict) -> str:
    rows = result["rows"]
    groups = [("all", rows)] + [(k, [r for r in rows if r["kind"] == k]) for k in ("exact", "paraphrase", "task")]
    lines = [
        "# Retrieval evaluation",
        "",
        f"Run: {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC · {len(rows)} questions "
        f"({', '.join(f'{k}: {len(g)}' for k, g in groups[1:])}) · {len(data['off_topic'])} off-topic · "
        f"pool {rag.CANDIDATE_POOL}, context quotas {rag.MAX_MATERIAL_CHUNKS} materials + "
        f"{rag.MAX_TASK_CHUNKS} tasks, min similarity {rag.MIN_SIMILARITY}",
        "",
        "| Questions | Method | Recall@1 | Recall@3 | Recall@5 | MRR | In context |",
        "|---|---|---|---|---|---|---|",
    ]
    for name, group in groups:
        for m in METHODS:
            s = summarize([r[m]["rank"] for r in group], [r[m]["in_context"] for r in group])
            lines.append(f"| {name} ({s['n']}) | {m} | {s['recall@1']:.0%} | {s['recall@3']:.0%} | "
                         f"{s['recall@5']:.0%} | {s['mrr']:.2f} | {s['in_context']:.0%} |")
    lines += ["", "Off-topic questions, passages sent to the model (lower is better): " +
              ", ".join(f"{m} {sum(v) / len(v):.1f} avg" for m, v in result["noise"].items()), ""]
    lines += ["## Per question (rank of the expected passage; ✗ = not in the top 30)", "",
              "| Kind | Question | Vector | Hybrid |", "|---|---|---|---|"]
    for r in rows:
        cell = lambda m: (str(r[m]["rank"]) if r[m]["rank"] else "✗") + ("" if r[m]["in_context"] else " (not in context)")
        lines.append(f"| {r['kind']} | {r['q']} | {cell('vector')} | {cell('hybrid')} |")
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--user-id", required=True, help="auth.users id that owns the throwaway roadmap")
    parser.add_argument("--keep", action="store_true", help="keep the roadmap for inspection")
    parser.add_argument("--out", default=str(HERE / "results" / "latest.md"))
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")   # the report uses ✗ and ·; Windows consoles default to cp1252

    data = json.loads((HERE / "dataset.json").read_text(encoding="utf-8"))
    started = time.time()
    rid = None
    try:
        rid = setup(args.user_id, data)
        check_dataset(rid, data)
        result = evaluate(args.user_id, rid, data)
    finally:
        if rid and not args.keep:
            op.delete_roadmap(rid, args.user_id)
            print(f"Deleted evaluation roadmap {rid}", file=sys.stderr)
    text = report(result, data)
    Path(args.out).write_text(text, encoding="utf-8")
    (Path(args.out).with_suffix(".json")).write_text(json.dumps(result, indent=1), encoding="utf-8")
    print(text)
    print(f"Finished in {time.time() - started:.0f} s; written to {args.out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
