-- Add dedicated follow_up_status column to public.leads
-- Run via `supabase db push` or in the Supabase SQL Editor.

alter table public.leads
  add column if not exists follow_up_status text not null default 'New'
    check (follow_up_status in ('New', 'Contacted', 'Meeting Scheduled', 'Not Relevant'));

update public.leads
set follow_up_status = case
  when status in ('New', 'Contacted', 'Meeting Scheduled', 'Not Relevant') then status
  else 'New'
end
where follow_up_status = 'New'
  and status is not null;
