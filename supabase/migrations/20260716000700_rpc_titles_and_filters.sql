-- Phase 5: Return document_title directly from vector/hybrid RPCs (eliminating extra DB round-trip)
-- and add filter_document_ids support directly inside match_chunks (fixing post-limit fallback filtering).

drop function if exists public.match_chunks(vector(384), float, int, uuid);
drop function if exists public.match_chunks(vector(384), float, int, uuid, uuid[]);

create function public.match_chunks (
  query_embedding vector(384),
  match_threshold float,
  match_count int,
  filter_workspace_id uuid,
  filter_document_ids uuid[] default null
)
returns table (
  id uuid,
  document_id uuid,
  document_title text,
  content text,
  source_page int,
  source_label text,
  similarity float
)
language plpgsql
security definer
set search_path = public
as $$
begin
  if filter_workspace_id is null then
    raise exception 'filter_workspace_id is required';
  end if;

  if coalesce(auth.role(), '') <> 'service_role'
     and not public.is_workspace_member(filter_workspace_id) then
    raise exception 'permission denied for workspace';
  end if;

  return query
  select
    dc.id,
    dc.document_id,
    coalesce(d.title, 'Unknown Document') as document_title,
    dc.content,
    dc.source_page,
    dc.source_label,
    (1 - (dc.embedding <=> query_embedding))::float as similarity
  from public.document_chunks dc
  left join public.documents d
    on d.id = dc.document_id and d.workspace_id = filter_workspace_id
  where dc.workspace_id = filter_workspace_id
    and (filter_document_ids is null or dc.document_id = any(filter_document_ids))
    and dc.embedding is not null
    and 1 - (dc.embedding <=> query_embedding) > match_threshold
  order by dc.embedding <=> query_embedding
  limit least(greatest(match_count, 1), 50);
end;
$$;

drop function if exists public.match_chunks_hybrid(text, vector(384), float, int, uuid, uuid[], float, float, int);

create function public.match_chunks_hybrid (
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
  document_title text,
  content text,
  source_page int,
  source_label text,
  similarity float,
  fts_rank float,
  rrf_score float
)
language plpgsql
security definer
set search_path = public
as $$
declare
  safe_limit int := least(greatest(coalesce(match_count, 15), 1), 50);
begin
  if filter_workspace_id is null then
    raise exception 'filter_workspace_id is required';
  end if;

  if coalesce(auth.role(), '') <> 'service_role'
     and not public.is_workspace_member(filter_workspace_id) then
    raise exception 'permission denied for workspace';
  end if;

  return query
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
    limit greatest(safe_limit * 2, 20)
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
    limit greatest(safe_limit * 2, 20)
  ),
  fused as (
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
    limit safe_limit
  )
  select
    fu.id,
    fu.document_id,
    coalesce(d.title, 'Unknown Document') as document_title,
    fu.content,
    fu.source_page,
    fu.source_label,
    fu.similarity,
    fu.fts_rank,
    fu.rrf_score
  from fused fu
  left join public.documents d
    on d.id = fu.document_id and d.workspace_id = filter_workspace_id
  order by fu.rrf_score desc, fu.similarity desc;
end;
$$;

revoke all on function public.match_chunks(vector(384), float, int, uuid, uuid[]) from public, anon;
grant execute on function public.match_chunks(vector(384), float, int, uuid, uuid[]) to authenticated, service_role;

revoke all on function public.match_chunks_hybrid(text, vector(384), float, int, uuid, uuid[], float, float, int) from public, anon;
grant execute on function public.match_chunks_hybrid(text, vector(384), float, int, uuid, uuid[], float, float, int) to authenticated, service_role;
