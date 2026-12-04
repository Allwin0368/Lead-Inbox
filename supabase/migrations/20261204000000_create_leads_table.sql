-- Phase 1: Leads table & Row Level Security for Lead Inbox
-- Run via `supabase db push` or in the Supabase SQL Editor.

create extension if not exists pgcrypto;

create table if not exists public.leads (
  id uuid primary key default gen_random_uuid(),
  name text not null check (char_length(btrim(name)) > 0 and char_length(name) <= 120),
  phone text not null check (char_length(btrim(phone)) > 0 and char_length(phone) <= 32),
  email text not null check (char_length(btrim(email)) > 0 and char_length(email) <= 254),
  company text not null check (char_length(btrim(company)) > 0 and char_length(company) <= 150),
  industry text not null check (char_length(btrim(industry)) > 0),
  monthly_revenue text not null check (char_length(btrim(monthly_revenue)) > 0),
  goals text not null check (char_length(btrim(goals)) > 0 and char_length(goals) <= 2000),
  status text not null default 'New' check (status in ('New', 'Contacted', 'Qualified', 'Archived')),
  ai_category text null,
  ai_explanation text null,
  notification_status text not null default 'pending' check (notification_status in ('pending', 'sent', 'failed')),
  notification_error text null,
  notified_at timestamptz null,
  created_at timestamptz not null default timezone('utc', now())
);

create index if not exists leads_created_at_desc_idx
  on public.leads (created_at desc);

alter table public.leads enable row level security;

-- Lock down table privileges: public visitors (anon) can only insert new leads.
-- Reads, updates, and deletes are blocked for anon and authenticated clients;
-- server-side endpoints access leads using SUPABASE_SECRET_KEY (service role).
revoke all on table public.leads from public;
revoke all on table public.leads from anon, authenticated;
grant insert on table public.leads to anon;
grant all on table public.leads to service_role;

drop policy if exists "Allow public lead insert" on public.leads;
create policy "Allow public lead insert"
  on public.leads
  for insert
  to anon
  with check (
    status = 'New'
    and ai_category is null
    and ai_explanation is null
    and notification_status = 'pending'
    and notification_error is null
    and notified_at is null
  );
