-- Replace the placeholder only after confirming the intended Auth user in the
-- Supabase Auth dashboard. Run as the project database owner, not the Data API.
-- Does not create an Auth user or alter an email/password.
-- NEVER make this a public RPC.
do $$
declare target uuid;
begin
 if exists(select 1 from public.emc_accounts where is_admin and enabled) then
  raise exception 'Active administrator already exists; use administration workflow';
 end if;
 select id into strict target from auth.users
  where lower(email)=lower('REPLACE_WITH_CONFIRMED_ADMIN_EMAIL')
  and email_confirmed_at is not null and not is_anonymous and deleted_at is null;
 insert into public.emc_accounts(user_id,display_name,enabled,is_admin,can_create_studies,clinician_verified)
 values(target,'Research administrator',true,true,true,false);
end $$;
