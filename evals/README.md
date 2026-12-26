# Retrieval evaluation

A small, repeatable benchmark for the assistant's retrieval step. It answers one
question with numbers instead of impressions: **does the right passage reach
the model?**

## What it does

`run_eval.py`:

1. Creates a throwaway roadmap for a given user with the 20 tasks in
   `dataset.json` and the 4 files in `materials/`, indexed by the production
   code (same chunking, same embeddings).
2. Checks that every question's expected phrase exists in a stored chunk, so a
   broken dataset can't produce a misleading score.
3. Embeds each question once and runs **vector** search (`match_chunks`) and
   **hybrid** search (`match_chunks_hybrid`) on the same embedding.
4. Reports the metrics below for all questions and per kind, plus a
   per-question table. It writes `results/latest.md` and `results/latest.json`.
5. Deletes the roadmap. Its tasks, documents and chunks go with it, even if the
   run fails.

```bash
python -m evals.run_eval --user-id <auth.users uuid>        # add --keep to inspect the data
```

It costs one embedding request per question and per indexing batch (cents) and
takes about a minute.

## The dataset

The materials contain **invented facts** (a fictional "Nimbus Analytics" style
guide, a warehouse runbook with made-up error codes, plus genuine notes on
window functions and indexing), so a hit can only come from the upload. There
are three question kinds:

| Kind | Example | Tests |
|---|---|---|
| exact (11) | "What does error WH-4012 mean?" | codes and identifiers, which embeddings tend to blur |
| paraphrase (12) | "Our team ran out of warehouse capacity for queries, what now?" | meaning without shared words |
| task (5) | "When do I start working on indexes?" | finding the right day in the plan |

There are also 3 **off-topic** controls ("sourdough bread recipe"), which should
retrieve nothing.

A question counts as a hit when a retrieved chunk contains its `expect`
phrase. `tests/test_eval_metrics.py` checks offline that every phrase exists
and points to one passage.

## Metrics

- **Recall@k:** the share of questions whose expected passage is in the top k.
- **MRR:** mean reciprocal rank (1 for rank 1, ½ for rank 2, 0 for a miss).
- **In context:** whether the passage survives the assistant's quotas (4
  materials and 3 tasks), meaning the model actually sees it.
- **Noise:** the number of passages sent to the model for off-topic questions.

## Results (2026-12-26)

| 28 questions | Recall@1 | Recall@3 | Recall@5 | MRR | In context |
|---|---|---|---|---|---|
| Vector | 89% | 96% | 96% | 0.93 | 100% |
| **Hybrid** | **93%** | **100%** | **100%** | **0.96** | 100% |

| By kind (MRR) | Vector | Hybrid |
|---|---|---|
| exact | 0.94 | **1.00** |
| paraphrase | 0.93 | **0.96** |
| task | 0.90 | 0.90 |

Both methods sent **0** passages to the model for off-topic questions.

Where hybrid helped:
- **"What happens at 02:30 UTC?"** moved from rank 3 to 1. The exact token
  matches, but its embedding is close to other time and scheduling text.
- **"How can I see how long each step of a query really takes?"** moved from
  rank 9 to 2. The answer is one paragraph inside a long, multi-topic notes
  chunk, which dilutes its embedding; the keywords still match.

Hybrid search is therefore the default (`RETRIEVAL_MODE=hybrid`). It is
reversible with `RETRIEVAL_MODE=vector`, and it falls back automatically if
the SQL function is missing.

## Limitations (be honest about these)

- **Small:** 28 questions, so one question is about 3.6 percentage points.
  The direction is clear, but the exact percentages are not precise.
- **Near the ceiling:** vector search is already strong on clean,
  well-sectioned notes, so this set mainly shows hybrid search helping on
  exact tokens and long chunks. Messier real uploads would separate the
  methods more.
- **Retrieval only:** it measures whether the right passage is found, not
  whether the final answer is correct. Answer quality was checked separately
  with planted-fact browser tests (cited, correct, forgotten after removal,
  injection ignored).
- **One author:** the questions were written by the person who wrote the
  materials. Questions from real users would be a better test.

## Next steps

- Grow the set with real (anonymised) user questions.
- Add answer-level checks: an LLM judge for "is the claim supported by the
  cited passage?".
- Tune `rrf_k`, the keyword similarity floor and the quotas against this set,
  and add HNSW with a per-user filter strategy once data volumes need it.
