-- Phase 4: Optional Persistent Evaluation History Table
-- Stores RAG Triad benchmark reports in Supabase so results survive container redeploys.

create table if not exists public.eval_runs (
  id uuid primary key default gen_random_uuid(),
  triggered_by uuid,
  mode text not null default 'e2e',
  sample_count int not null default 0,
  passed boolean not null default false,
  composite_score float not null default 0.0,
  metrics jsonb not null default '{}'::jsonb,
  report jsonb not null default '{}'::jsonb,
  created_at timestamptz default now()
);

create index if not exists eval_runs_created_at_idx on public.eval_runs(created_at desc);

alter table public.eval_runs enable row level security;

create policy "Allow authenticated users to read eval runs"
  on public.eval_runs for select
  using (auth.uid() is not null);
