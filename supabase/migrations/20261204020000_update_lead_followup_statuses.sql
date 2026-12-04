-- Phase 4: Align sales follow-up status constraint with admin desk options
-- Run via `supabase db push` or in the Supabase SQL Editor.

alter table public.leads
  drop constraint if exists leads_status_check;

update public.leads
set status = 'New'
where status not in ('New', 'Contacted', 'Meeting Scheduled', 'Not Relevant');

alter table public.leads
  add constraint leads_status_check
  check (status in ('New', 'Contacted', 'Meeting Scheduled', 'Not Relevant'));
