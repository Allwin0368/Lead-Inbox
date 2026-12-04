-- Phase 3: Add AI scoring status, error, and timestamp columns to public.leads
-- Run via `supabase db push` or in the Supabase SQL Editor.

alter table public.leads
  add column if not exists ai_status text not null default 'pending'
    check (ai_status in ('pending', 'scored', 'failed')),
  add column if not exists ai_error text null,
  add column if not exists ai_scored_at timestamptz null;

-- Backfill any existing scored rows if present
update public.leads
set ai_status = 'scored'
where ai_category is not null
  and ai_status = 'pending';
