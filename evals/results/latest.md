# Retrieval evaluation

Run: 2026-12-26 04:38 UTC · 28 questions (exact: 11, paraphrase: 12, task: 5) · 3 off-topic · pool 30, context quotas 4 materials + 3 tasks, min similarity 0.25

| Questions | Method | Recall@1 | Recall@3 | Recall@5 | MRR | In context |
|---|---|---|---|---|---|---|
| all (28) | vector | 89% | 96% | 96% | 0.93 | 100% |
| all (28) | hybrid | 93% | 100% | 100% | 0.96 | 100% |
| exact (11) | vector | 91% | 100% | 100% | 0.94 | 100% |
| exact (11) | hybrid | 100% | 100% | 100% | 1.00 | 100% |
| paraphrase (12) | vector | 92% | 92% | 92% | 0.93 | 100% |
| paraphrase (12) | hybrid | 92% | 100% | 100% | 0.96 | 100% |
| task (5) | vector | 80% | 100% | 100% | 0.90 | 100% |
| task (5) | hybrid | 80% | 100% | 100% | 0.90 | 100% |

Off-topic questions, passages sent to the model (lower is better): vector 0.0 avg, hybrid 0.0 avg

## Per question (rank of the expected passage; ✗ = not in the top 30)

| Kind | Question | Vector | Hybrid |
|---|---|---|---|
| exact | What does error WH-4012 mean? | 1 | 1 |
| exact | How do I fix WH-5003? | 1 | 1 |
| exact | Which style guide version is ORCHID-12? | 1 | 1 |
| exact | What should I do about error 23505? | 1 | 1 |
| exact | What does the Heron linter reject? | 1 | 1 |
| exact | When should I use nmb_calendar? | 1 | 1 |
| exact | What does release_slots do? | 1 | 1 |
| exact | What does INCLUDE do in an index? | 1 | 1 |
| exact | When is DENSE_RANK better than RANK? | 1 | 1 |
| exact | What happens at 02:30 UTC? | 3 | 1 |
| exact | What is pg_stat_user_indexes useful for? | 1 | 1 |
| paraphrase | Can I fetch all columns with a star in production? | 1 | 1 |
| paraphrase | Who has to look at a really long query before it is merged? | 1 | 1 |
| paraphrase | How do I number the rows inside each group? | 1 | 1 |
| paraphrase | How can I compare a row with the one before it? | 1 | 1 |
| paraphrase | How do I compute a cumulative sum? | 1 | 1 |
| paraphrase | What should I do if the replica falls behind? | 1 | 1 |
| paraphrase | Which index type suits JSON documents and text search? | 1 | 1 |
| paraphrase | How can I see how long each step of a query really takes? | 9 | 2 |
| paraphrase | How should date columns be named? | 1 | 1 |
| paraphrase | Our team ran out of warehouse capacity for queries, what now? | 1 | 1 |
| paraphrase | How do I stop a retried import from inserting the same order twice? | 1 | 1 |
| paraphrase | When is an index that only covers some rows a good idea? | 1 | 1 |
| task | When do I learn about joining two tables? | 1 | 1 |
| task | Which day covers grouping rows and filtering groups? | 1 | 1 |
| task | When will I practise subqueries? | 1 | 1 |
| task | When do I start working on indexes? | 2 | 2 |
| task | When do I deal with NULL values? | 1 | 1 |
