-- Phase 2: Additive Hybrid Search Migration (Dense pgvector + Postgres Full-Text Search via RRF)
-- Safe, idempotent migration: requires zero downtime and preserves existing 384-dim embeddings.

-- 1. Add generated tsvector column for fast BM25-style English lexical search
alter table public.document_chunks
  add column if not exists fts tsvector
  generated always as (to_tsvector('english', coalesce(content, ''))) stored;

-- 2. Create GIN index on full-text search column
create index if not exists document_chunks_fts_gin_idx
  on public.document_chunks
  using gin (fts);

-- 3. Hybrid Search RPC with Reciprocal Rank Fusion (RRF) and optional document filtering
create or replace function public.match_chunks_hybrid (
  query_text text,
  query_embedding vector(384),
  match_threshold float default 0.15,
  match_count int default 15,
  filter_workspace_id uuid default null,
  filter_document_ids uuid[] default null,
  full_text_weight float default 1.0,
  semantic_weight float default 1.0,
  rrf_k int default 60
)
returns table (
  id uuid,
  document_id uuid,
  content text,
  source_page int,
  source_label text,
  similarity float,
  fts_rank float,
  rrf_score float
)
language sql
security definer
set search_path = public
as $$
  with semantic as (
    select
      dc.id,
      dc.document_id,
      dc.content,
      dc.source_page,
      dc.source_label,
      (1 - (dc.embedding <=> query_embedding))::float as similarity,
      row_number() over (order by dc.embedding <=> query_embedding) as rank_ix
    from public.document_chunks dc
    where dc.workspace_id = filter_workspace_id
      and (filter_document_ids is null or dc.document_id = any(filter_document_ids))
      and dc.embedding is not null
      and 1 - (dc.embedding <=> query_embedding) > match_threshold
    order by dc.embedding <=> query_embedding
    limit greatest(match_count * 2, 20)
  ),
  full_text as (
    select
      dc.id,
      dc.document_id,
      dc.content,
      dc.source_page,
      dc.source_label,
      ts_rank_cd(dc.fts, websearch_to_tsquery('english', query_text))::float as fts_score,
      row_number() over (
        order by ts_rank_cd(dc.fts, websearch_to_tsquery('english', query_text)) desc
      ) as rank_ix
    from public.document_chunks dc
    where dc.workspace_id = filter_workspace_id
      and (filter_document_ids is null or dc.document_id = any(filter_document_ids))
      and length(trim(coalesce(query_text, ''))) > 0
      and dc.fts @@ websearch_to_tsquery('english', query_text)
    order by fts_score desc
    limit greatest(match_count * 2, 20)
  )
  select
    coalesce(s.id, f.id) as id,
    coalesce(s.document_id, f.document_id) as document_id,
    coalesce(s.content, f.content) as content,
    coalesce(s.source_page, f.source_page) as source_page,
    coalesce(s.source_label, f.source_label) as source_label,
    coalesce(s.similarity, 0.0)::float as similarity,
    coalesce(f.fts_score, 0.0)::float as fts_rank,
    (
      coalesce(semantic_weight / (rrf_k + s.rank_ix), 0.0) +
      coalesce(full_text_weight / (rrf_k + f.rank_ix), 0.0)
    )::float as rrf_score
  from semantic s
  full outer join full_text f on s.id = f.id
  order by rrf_score desc, similarity desc
  limit match_count;
$$;
