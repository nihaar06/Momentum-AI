# Momentum AI: backend

FastAPI backend for **Momentum AI**, an app that turns a learning goal into a
week-by-week, day-by-day roadmap, tracks progress, and answers questions with a
**retrieval-augmented (RAG) assistant** grounded in the user's roadmap and the
learning materials they upload (PDFs, Markdown, text files and web pages).

- **Live app:** https://momentum-ai-frontend.vercel.app (frontend repo: `momentum-ai-frontend`)
- **API:** https://momentum-ai-fb1g.onrender.com (interactive docs at `/docs`)

Render deploys `main` automatically once the GitHub CI checks pass.

---

## Features

| | |
|---|---|
| **Roadmap generation** | An LLM plans the weeks, daily tasks, effort and category from a goal, a duration, a level and daily hours. If any insert fails, the roadmap is rolled back. |
| **Progress tracking** | Tasks are ticked off with completion times; the frontend builds streaks and a contribution heatmap from them. |
| **Authentication** | Every endpoint except `/health` requires a Supabase Auth access token, verified with the project's public keys (JWKS, ES256). Users only ever see their own data. |
| **RAG assistant** | Knows the user's current day (first unfinished task), retrieves the most relevant tasks and material passages, and answers with inline citations `[n]`. |
| **Learning materials** | Upload PDF, Markdown or text files (≤ 10 MB) or add a web link. Text is extracted, chunked, embedded and searchable within seconds. |
| **Hybrid search** | Vector similarity plus Postgres full-text search, fused with reciprocal rank fusion. Chosen by a measured evaluation (see [evals/](evals/README.md)). |

---

## Architecture

```
Next.js frontend (Vercel) ── Supabase Auth (login, access tokens)
        │  Authorization: Bearer <token>
        ▼
FastAPI backend (Render)
        │ verifies token via JWKS → user_id
        ├── Supabase Postgres + pgvector   roadmaps, tasks, documents, chunks
        ├── Supabase Storage               original uploaded files (private bucket)
        └── OpenRouter                     chat model (gpt-4o-mini) and embeddings
                                           (text-embedding-3-small, 1536 dims)
```

### How a question is answered

1. **Focus:** the assistant works out the user's current day from their progress (or uses a week/day given in the request).
2. **Retrieve:** the question is embedded once and `match_chunks_hybrid` ranks the user's chunks for this roadmap by vector similarity *and* keyword match, fusing both ranks. Up to 4 material passages and 3 roadmap tasks are kept, so a roadmap's ~60 tasks can't crowd out uploads.
3. **Generate:** today's tasks and the retrieved passages are numbered and sent to the model, which must cite what it uses, prefer the user's materials, say "no information" instead of guessing, and treat uploaded text as data, never as instructions.
4. **Respond:** the answer, every source with a `cited` flag, the focus and whether retrieval was available. If embeddings fail, it still answers from the roadmap alone.

### How a material is ingested

Validate (type by content, size, per-roadmap limit, public URL only) → store the original in Storage → create a `processing` document and return → **background task:** extract (PDF per page, Markdown per section, HTML main text) → chunk (≈1,200 characters, 200 overlap) → embed → `ready` (or `failed` with a readable reason).

### Security

- Ownership is checked on every request; another user's roadmap or document returns **404**, not 403.
- Composite foreign keys stop a chunk or document from claiming a different owner than its roadmap.
- The search functions can only be executed by the service role.
- **SSRF protection** for links: only public IP addresses, re-checked on every redirect, with size and time limits.
- Row-level security is enabled on all tables, so the public anon key can't read other users' data.

---

## API

All endpoints except `/health` need `Authorization: Bearer <Supabase access token>`.
The user is taken from the token; a `user_id` in a request body is ignored.

| Method | Endpoint | Purpose |
|---|---|---|
| `POST` | `/generate_roadmap` | Generate and save a roadmap (`goal`, `duration_weeks`, `daily_hours`, `level`); task indexing runs in the background |
| `GET` | `/roadmaps` | The user's roadmaps |
| `GET` | `/roadmap/{id}` | All tasks of a roadmap |
| `DELETE` | `/roadmap/{id}` | Delete a roadmap with its tasks, materials and stored files |
| `GET` | `/roadmap/{id}/weeks` | Weekly summaries with progress |
| `GET` | `/roadmap/{id}/week/{n}` | One week's tasks grouped by day |
| `POST` | `/task/update` | Tick or untick a task (`task_id`, `completed`) |
| `POST` | `/ask-assistant` | Ask the RAG assistant (`roadmap_id`, `input_data`; optional `week_number`, `day_number`) |
| `GET` | `/roadmap/{id}/documents` | List learning materials and their status |
| `POST` | `/roadmap/{id}/documents` | Upload a file (multipart `file`): 413 if too large, 415 if unsupported, 409 at the 20-material limit |
| `POST` | `/roadmap/{id}/documents/url` | Add a web page or PDF link (`url`); private addresses are rejected with 422 |
| `DELETE` | `/documents/{id}` | Remove a material and its file |
| `GET` | `/health` | Liveness check (no auth) |

<details>
<summary>Example: ask the assistant</summary>

```http
POST /ask-assistant
Authorization: Bearer eyJ...
Content-Type: application/json

{"roadmap_id": 42, "input_data": "How should I join to the calendar table?"}
```

```json
{
  "response": "Always use a LEFT JOIN onto nmb_calendar so days without orders still appear [3].",
  "sources": [
    {"n": 1, "title": "Roadmap · Week 2, Day 1", "source_type": "roadmap_task", "in_focus": true, "cited": false, "...": "..."},
    {"n": 3, "title": "sql-style-guide.md · Joins", "source_type": "md", "in_focus": false, "cited": true,
     "content": "…", "page": null, "similarity": 0.62, "...": "..."}
  ],
  "focus": {"week_number": 2, "day_number": 1, "inferred": true},
  "retrieval": "ok"
}
```
</details>

---

## Evaluation

`evals/` holds a retrieval benchmark: invented materials, a 20-task roadmap, 28
questions with known answers (exact codes, paraphrases and plan questions) and
off-topic controls. It compares vector-only and hybrid search on recall@k, MRR,
how often the right passage reaches the model, and noise.

| 28 questions | Recall@1 | Recall@3 | MRR | Off-topic noise |
|---|---|---|---|---|
| Vector only | 89% | 96% | 0.93 | 0 passages |
| **Hybrid (in production)** | **93%** | **100%** | **0.96** | 0 passages |

See [evals/README.md](evals/README.md) for the method, limitations and how to run it.

---

## Environment variables

| Variable | Required | Description |
|---|---|---|
| `SUPABASE_URL` | yes | Project URL; also used to fetch the Auth public keys |
| `SUPABASE_SERVICE_ROLE_KEY` | yes | Service role key (server only; bypasses RLS, so the API checks ownership itself) |
| `OPENAI_API_KEY` | yes | OpenRouter key, for the chat model and (by default) embeddings |
| `EMBEDDINGS_PROVIDER` | no | `openrouter` (default) or `openai` (then set `OPENAI_EMBEDDINGS_API_KEY`) |
| `RETRIEVAL_MODE` | no | `hybrid` (default) or `vector`; hybrid falls back to vector if the SQL function is missing |
| `MATERIALS_USER_AGENT` | no | User-Agent for fetching links; some sites (e.g. Wikipedia) require contact details in it |

---

## Local development

```bash
python -m venv venv
venv\Scripts\activate            # macOS/Linux: source venv/bin/activate
pip install -r requirements.txt
# create .env with the variables above
uvicorn api:app --reload --port 10000
```

API docs: http://localhost:10000/docs

### Database

Run [src/dao/schema.sql](src/dao/schema.sql) once in the Supabase SQL editor. It creates the tables
(with RLS and composite ownership keys), the `vector` extension, the `match_chunks` and
`match_chunks_hybrid` functions and the private `roadmap-materials` storage bucket.
Changes made after the first release are also kept as files in
[src/dao/migrations/](src/dao/migrations/).

### Tests

```bash
python -m pytest            # offline: database, LLM and embeddings are mocked
python -m evals.run_eval --user-id <auth user uuid>   # live retrieval benchmark (uses the real database; cleans up)
```

CI runs the test suite on every push and pull request; Render deploys `main` only after it passes.

---

## Deployment (Render)

- **Start command:** `uvicorn api:app --host 0.0.0.0 --port $PORT`
- **Health check path:** `/health`
- **Environment:** the variables above.
- **Deploys:** automatic for `main`, after CI passes. Apply new files in `src/dao/migrations/` to
  Supabase **before** merging code that needs them (hybrid search falls back safely if you don't).

## Troubleshooting

- **CORS errors:** the allowed origins (localhost:3000 and the production frontend) are set in `api.py`; add a new frontend URL there.
- **401 on every request:** the frontend isn't sending a Supabase access token, or `SUPABASE_URL` points at a different project.
- **The assistant says retrieval is unavailable:** the embeddings key has no credits; answers still work from the roadmap.
- **A material fails with "blocks automated downloads":** the site refuses bots. Save the page as a PDF and upload it.
- **The first request is slow:** Render's free tier sleeps when idle; the first request can take up to a minute.

## License

Proprietary. Do not distribute without permission.
