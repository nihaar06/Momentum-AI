-- Phase 3: hybrid retrieval (vector + keyword) with reciprocal rank fusion.
--
-- Vector search finds passages with the same meaning; keyword search finds
-- exact tokens that embeddings blur, such as error codes (WH-4012), release
-- codes or identifiers (nmb_calendar). Each method ranks candidates
-- separately and the ranks are fused: score = 1/(k + vector rank) +
-- 1/(k + keyword rank). RRF needs no score normalisation, which matters
-- because cosine similarity and ts_rank_cd live on different scales.
--
-- The keyword query ORs the question's terms (plainto_tsquery would AND
-- them, and natural questions rarely share every word with a passage);
-- ts_rank_cd then favours passages that cover more of them.
-- Keyword hits must still clear a lower similarity floor, so a passage that
-- merely shares a common word with an off-topic question stays out.

create or replace function match_chunks_hybrid (
  query_embedding         extensions.vector(1536),
  query_text              text,
  p_user_id               uuid,
  p_roadmap_id            bigint,
  match_count             int   default 30,
  min_similarity          float default 0.25,
  keyword_min_similarity  float default 0.15,
  rrf_k                   int   default 60
)
returns table (
  chunk_id      bigint,
  document_id   bigint,
  title         text,
  source_type   text,
  content       text,
  metadata      jsonb,
  similarity    float,
  keyword_rank  float,
  score         float
)
language sql stable
set search_path = public, extensions
as $$
  with scoped as (
    select c.chunk_id, c.document_id, c.content, c.metadata, c.content_tsv,
           1 - (c.embedding <=> query_embedding) as similarity
    from document_chunks c
    join documents d on d.document_id = c.document_id
    where c.user_id = p_user_id
      and c.roadmap_id = p_roadmap_id
      and d.status = 'ready'
  ),
  q as (
    select case
             when plainto_tsquery('english', query_text)::text = '' then null
             else to_tsquery('english',
                    replace(plainto_tsquery('english', query_text)::text, ' & ', ' | '))
           end as tsq
  ),
  vec as (
    select s.chunk_id, row_number() over (order by s.similarity desc) as r
    from scoped s
    where s.similarity >= min_similarity
    order by s.similarity desc
    limit match_count
  ),
  kw as (
    select s.chunk_id,
           ts_rank_cd(s.content_tsv, q.tsq) as kr,
           row_number() over (order by ts_rank_cd(s.content_tsv, q.tsq) desc) as r
    from scoped s, q
    where q.tsq is not null
      and s.content_tsv @@ q.tsq
      and s.similarity >= keyword_min_similarity
    order by kr desc
    limit match_count
  ),
  fused as (
    select coalesce(v.chunk_id, k.chunk_id) as chunk_id,
           coalesce(1.0 / (rrf_k + v.r), 0) + coalesce(1.0 / (rrf_k + k.r), 0) as score,
           coalesce(k.kr, 0) as kr
    from vec v
    full outer join kw k on k.chunk_id = v.chunk_id
  )
  select s.chunk_id, s.document_id, d.title, d.source_type, s.content, s.metadata,
         s.similarity, f.kr::float, f.score::float
  from fused f
  join scoped s on s.chunk_id = f.chunk_id
  join documents d on d.document_id = s.document_id
  order by f.score desc, s.similarity desc
  limit match_count;
$$;

-- Like match_chunks: only the backend (service role) may call it, because
-- the caller chooses p_user_id.
revoke execute on function match_chunks_hybrid (extensions.vector, text, uuid, bigint, int, float, float, int)
  from public, anon, authenticated;
grant execute on function match_chunks_hybrid (extensions.vector, text, uuid, bigint, int, float, float, int)
  to service_role;
