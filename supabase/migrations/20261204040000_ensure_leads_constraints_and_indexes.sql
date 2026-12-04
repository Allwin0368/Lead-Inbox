-- Ensure reproducible constraints, indexes, and timestamps on public.leads
-- Run via `supabase db push` or in the Supabase SQL Editor after 20261204000000-20261204030000.

alter table public.leads
  add column if not exists follow_up_status text not null default 'New',
  add column if not exists ai_category text null,
  add column if not exists ai_explanation text null,
  add column if not exists ai_status text not null default 'pending',
  add column if not exists ai_error text null,
  add column if not exists ai_scored_at timestamptz null,
  add column if not exists notification_status text not null default 'pending',
  add column if not exists notification_error text null,
  add column if not exists notified_at timestamptz null,
  add column if not exists created_at timestamptz not null default timezone('utc', now());

alter table public.leads
  drop constraint if exists leads_ai_category_check;

alter table public.leads
  add constraint leads_ai_category_check
  check (ai_category is null or ai_category in ('Hot', 'Warm', 'Cold'));

alter table public.leads
  drop constraint if exists leads_follow_up_status_check;

alter table public.leads
  add constraint leads_follow_up_status_check
  check (follow_up_status in ('New', 'Contacted', 'Meeting Scheduled', 'Not Relevant'));

create index if not exists leads_follow_up_status_idx
  on public.leads (follow_up_status);

create index if not exists leads_ai_category_idx
  on public.leads (ai_category);
