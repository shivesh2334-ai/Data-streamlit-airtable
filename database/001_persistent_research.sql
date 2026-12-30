-- Dedicated synthetic research project only. Run once, in a single migration.
-- Public tables have SELECT-only client grants; all writes use checked RPCs.
begin;
create schema emc_private;
revoke all on schema emc_private from public, anon, authenticated;
grant usage on schema emc_private to authenticated;

create table public.emc_accounts (
 user_id uuid primary key references auth.users(id) on delete restrict,
 display_name text not null check(length(display_name) between 1 and 100),
 enabled boolean not null default false,
 is_admin boolean not null default false,
 can_create_studies boolean not null default false,
 clinician_verified boolean not null default false,
 created_at timestamptz not null default now()
);
create table public.emc_studies (
 id uuid primary key default gen_random_uuid(),
 study_key text not null unique check(study_key ~ '^[a-z][a-z0-9_]{0,63}$'),
 title text not null check(length(title) between 1 and 150),
 description text not null default '' check(length(description)<=2000),
 created_by uuid not null references public.emc_accounts(user_id),
 created_at timestamptz not null default now(),
 synthetic_only boolean not null default true check(synthetic_only)
);
create table public.emc_study_members (
 study_id uuid not null references public.emc_studies(id),
 user_id uuid not null references public.emc_accounts(user_id),
 role text not null check(role in ('investigator','data_entry','reviewer')),
 assigned_by uuid not null references public.emc_accounts(user_id),
 assigned_at timestamptz not null default now(),
 primary key(study_id,user_id)
);
create index emc_members_user_idx on public.emc_study_members(user_id,study_id);
create table public.emc_schema_versions (
 study_id uuid not null references public.emc_studies(id),
 version integer not null check(version>0),
 fields jsonb not null check(jsonb_typeof(fields)='array'),
 created_by uuid not null references public.emc_accounts(user_id),
 created_at timestamptz not null default now(),
 primary key(study_id,version)
);
create table public.emc_records (
 id uuid primary key default gen_random_uuid(),
 study_id uuid not null references public.emc_studies(id),
 subject_code text not null check(subject_code ~ '^SYN-[A-Z0-9][A-Z0-9_-]{0,43}$'),
 visit_code text not null check(visit_code ~ '^[A-Z0-9][A-Z0-9_-]{0,47}$'),
 schema_version integer not null,
 values_json jsonb not null check(jsonb_typeof(values_json)='object'),
 status text not null default 'draft' check(status in ('draft','submitted','reviewed','returned')),
 revision integer not null default 1 check(revision>0),
 created_by uuid not null references public.emc_accounts(user_id),
 updated_by uuid not null references public.emc_accounts(user_id),
 data_edited_by uuid not null references public.emc_accounts(user_id),
 created_at timestamptz not null default now(),
 updated_at timestamptz not null default now(),
 foreign key(study_id,schema_version) references public.emc_schema_versions(study_id,version),
 unique(study_id,subject_code,visit_code),
 unique(study_id,id)
);
create index emc_records_study_status_idx on public.emc_records(study_id,status,id);
create table public.emc_record_versions (
 study_id uuid not null,
 record_id uuid not null,
 revision integer not null,
 schema_version integer not null,
 subject_code text not null,
 visit_code text not null,
 status text not null,
 values_json jsonb not null,
 action text not null check(action in ('create','edit','submit','approve','return','reopen')),
 actor_id uuid not null references public.emc_accounts(user_id),
 recorded_at timestamptz not null default now(),
 primary key(record_id,revision),
 foreign key(study_id,record_id) references public.emc_records(study_id,id),
 foreign key(study_id,schema_version) references public.emc_schema_versions(study_id,version)
);
create index emc_versions_study_idx on public.emc_record_versions(study_id,record_id,revision);
create table public.emc_reviews (
 id uuid primary key default gen_random_uuid(),
 study_id uuid not null,
 record_id uuid not null,
 revision integer not null,
 reviewer_id uuid not null references public.emc_accounts(user_id),
 decision text not null check(decision in ('approve','return')),
 note text not null default '' check(length(note)<=1000),
 reviewed_at timestamptz not null default now(),
 unique(record_id,revision),
 foreign key(study_id,record_id) references public.emc_records(study_id,id),
 foreign key(record_id,revision) references public.emc_record_versions(record_id,revision)
);
create index emc_reviews_study_idx on public.emc_reviews(study_id,record_id);
create table public.emc_dataset_versions (
 id uuid primary key default gen_random_uuid(),
 study_id uuid not null references public.emc_studies(id),
 version integer not null check(version>0),
 label text not null check(length(label) between 1 and 100),
 record_count integer not null check(record_count>0),
 manifest jsonb not null,
 content_sha256 text not null check(content_sha256 ~ '^[0-9a-f]{64}$'),
 created_by uuid not null references public.emc_accounts(user_id),
 created_at timestamptz not null default now(),
 unique(study_id,version)
);
create table public.emc_audit (
 id uuid primary key default gen_random_uuid(),
 study_id uuid references public.emc_studies(id),
 actor_id uuid,
 action text not null,
 object_id uuid,
 revision integer,
 details jsonb not null default '{}'::jsonb,
 event_at timestamptz not null default now()
);
create index emc_audit_study_at_idx on public.emc_audit(study_id,event_at desc,id);
create index emc_audit_actor_idx on public.emc_audit(actor_id,event_at desc);

-- Approved permanent accounts and valid active Auth sessions only. JWT role
-- metadata is never authoritative. Revocation is checked at the database.
create function emc_private.actor() returns uuid
language sql stable security definer set search_path=''
as $$
 select a.user_id
 from public.emc_accounts a join auth.users u on u.id=a.user_id
 join auth.sessions s on s.user_id=a.user_id
 where a.user_id=(select auth.uid()) and a.enabled
 and u.email_confirmed_at is not null and not u.is_anonymous
 and u.deleted_at is null and (u.banned_until is null or u.banned_until<=now())
 and s.id::text=(select auth.jwt()->>'session_id')
 and (s.not_after is null or s.not_after>now())
 and coalesce((select auth.jwt()->>'is_anonymous'),'false')='false'
 limit 1
$$;
create function emc_private.require_actor() returns uuid
language plpgsql stable security definer set search_path=''
as $$ declare a uuid:=emc_private.actor(); begin
 if a is null then raise exception 'Approved account and active session required' using errcode='42501'; end if;
 return a;
end $$;
create function emc_private.is_admin() returns boolean
language sql stable security definer set search_path=''
as $$ select coalesce((select is_admin from public.emc_accounts where user_id=emc_private.actor()),false) $$;
create function emc_private.member_role(p_study uuid) returns text
language sql stable security definer set search_path=''
as $$ select role from public.emc_study_members where study_id=p_study and user_id=emc_private.actor() $$;
create function emc_private.require_role(p_study uuid,p_roles text[]) returns uuid
language plpgsql stable security definer set search_path=''
as $$ declare a uuid:=emc_private.require_actor(); begin
 if not coalesce(emc_private.member_role(p_study)=any(p_roles),false) then
 raise exception 'Study permission denied' using errcode='42501'; end if;
 return a;
end $$;

-- All tables exposed by the Data API: explicit RLS and limited grants.
do $$
declare t text;
begin
 foreach t in array array['emc_accounts','emc_studies','emc_study_members','emc_schema_versions','emc_records','emc_record_versions','emc_reviews','emc_dataset_versions','emc_audit'] loop
 execute format('alter table public.%I enable row level security',t);
 execute format('revoke all on public.%I from public, anon, authenticated',t);
 execute format('grant select on public.%I to authenticated',t);
 end loop;
end $$;
create policy emc_accounts_read on public.emc_accounts for select to authenticated
 using (user_id=(select emc_private.actor()) or (select emc_private.is_admin()));
create policy emc_studies_read on public.emc_studies for select to authenticated
 using ((select emc_private.is_admin()) or emc_private.member_role(id) is not null);
create policy emc_members_read on public.emc_study_members for select to authenticated
 using ((select emc_private.is_admin()) or user_id=(select emc_private.actor()) or emc_private.member_role(study_id)='investigator');
create policy emc_schemas_read on public.emc_schema_versions for select to authenticated
 using ((select emc_private.is_admin()) or emc_private.member_role(study_id) is not null);
create policy emc_records_read on public.emc_records for select to authenticated
 using (emc_private.member_role(study_id) is not null);
create policy emc_versions_read on public.emc_record_versions for select to authenticated
 using (emc_private.member_role(study_id) in ('investigator','reviewer'));
create policy emc_reviews_read on public.emc_reviews for select to authenticated
 using (emc_private.member_role(study_id) is not null);
create policy emc_datasets_read on public.emc_dataset_versions for select to authenticated
 using (emc_private.member_role(study_id) in ('investigator','reviewer'));
create policy emc_audit_read on public.emc_audit for select to authenticated
 using ((select emc_private.is_admin()) or emc_private.member_role(study_id) in ('investigator','reviewer'));

-- Metadata only; no raw clinical values in the audit stream.
create function emc_private.log(p_study uuid,p_actor uuid,p_action text,p_id uuid,p_revision integer,p_details jsonb)
returns void language sql security definer set search_path=''
as $$ insert into public.emc_audit(study_id,actor_id,action,object_id,revision,details)
 values(p_study,p_actor,p_action,p_id,p_revision,coalesce(p_details,'{}'::jsonb)) $$;
create function emc_private.account_audit() returns trigger
language plpgsql security definer set search_path=''
as $$ begin
 perform emc_private.log(null,auth.uid(),case when tg_op='INSERT' then 'account_created' else 'account_updated' end,
 new.user_id,null,jsonb_build_object('enabled',new.enabled,'admin',new.is_admin,
 'investigator',new.can_create_studies,'clinician_verified',new.clinician_verified));
 return new;
end $$;
create trigger emc_account_audit after insert or update on public.emc_accounts
 for each row execute function emc_private.account_audit();

-- Strict server-side schema validation. The original Python validation also
-- runs in the UI, but the database is the authoritative boundary.
create function emc_private.validate_schema(p_fields jsonb) returns void
language plpgsql immutable set search_path=''
as $$
declare f jsonb; k text; typ text; seen text[]:='{}'; opts jsonb; nmin numeric; nmax numeric;
begin
 if jsonb_typeof(p_fields) is distinct from 'array' or jsonb_array_length(p_fields) not between 1 and 100 then
 raise exception 'Invalid study variable list' using errcode='22023'; end if;
 for f in select value from jsonb_array_elements(p_fields) loop
 k:=f->>'key'; typ:=f->>'kind'; opts:=f->'options';
 if jsonb_typeof(f) is distinct from 'object' or k is null or k !~ '^[A-Za-z][A-Za-z0-9_]{0,63}$'
 or lower(k)=any(seen) or lower(k) in ('record_id','subject_code','visit_code','status','revision','created_at','updated_at','reviewed_at','study_id','schema_version','created_by','updated_by','data_edited_by','id','values_json')
 or k ~* '(^|_)(name|phone|mobile|email|address|aadhaar|abha|mrn|uhid|dob|passport)(_|$)'
 or typ is null or typ not in ('integer','number','category','binary','date','text')
 or jsonb_typeof(f->'required') is distinct from 'boolean'
 or length(trim(coalesce(f->>'label',''))) not between 1 and 100
 or length(coalesce(f->>'group','')) >100 then raise exception 'Invalid or duplicate study variable' using errcode='22023'; end if;
 seen:=array_append(seen,lower(k));
 if typ='category' then
  if jsonb_typeof(opts) is distinct from 'array' or jsonb_array_length(opts) not between 1 and 100
  or exists(select 1 from jsonb_array_elements(opts) e where jsonb_typeof(e) <> 'string' or length(trim(e#>>'{}')) not between 1 and 100 or (e#>>'{}') in ('Unknown','Not tested'))
  or (select count(distinct e) from jsonb_array_elements(opts) e)<>jsonb_array_length(opts)
  then raise exception 'Invalid category choices' using errcode='22023'; end if;
 end if;
 if typ in ('integer','number') then
  if coalesce(jsonb_typeof(f->'minimum'),'null') not in ('null','number') or coalesce(jsonb_typeof(f->'maximum'),'null') not in ('null','number') then raise exception 'Invalid numeric bounds' using errcode='22023'; end if;
  nmin:=(f->>'minimum')::numeric; nmax:=(f->>'maximum')::numeric;
  if (nmin is not null and nmax is not null and nmin>nmax)
   or (typ='integer' and ((nmin is not null and trunc(nmin)<>nmin) or (nmax is not null and trunc(nmax)<>nmax)))
  then raise exception 'Invalid numeric bounds' using errcode='22023'; end if;
 end if;
 end loop;
end $$;

create function emc_private.validate_values(p_fields jsonb,p_values jsonb) returns void
language plpgsql immutable set search_path=''
as $$
declare f jsonb; k text; typ text; v jsonb; txt text; n numeric;
begin
 if jsonb_typeof(p_values) is distinct from 'object' or octet_length(p_values::text)>65536 then raise exception 'Invalid record data' using errcode='22023'; end if;
 if exists(select 1 from jsonb_object_keys(p_values) x where not exists(select 1 from jsonb_array_elements(p_fields) q where q->>'key'=x)) then raise exception 'Unrecognized study variable' using errcode='22023'; end if;
 for f in select value from jsonb_array_elements(p_fields) loop
  k:=f->>'key'; typ:=f->>'kind'; v:=p_values->k; txt:=v#>>'{}';
  if v is null or v='null'::jsonb or (jsonb_typeof(v)='string' and trim(txt)='') then
   if (f->>'required')::boolean then raise exception 'Required study variable missing' using errcode='22023'; end if;
   continue;
  end if;
  if jsonb_typeof(v)='string' and txt in ('Unknown','Not tested') then continue; end if;
  if typ='binary' then
   if v not in ('0'::jsonb,'1'::jsonb) then raise exception 'Invalid binary value' using errcode='22023'; end if;
  elsif typ='category' then
   if not (f->'options' @> jsonb_build_array(v)) then raise exception 'Invalid category' using errcode='22023'; end if;
  elsif typ in ('integer','number') then
   if jsonb_typeof(v)<>'number' then raise exception 'Invalid numeric value' using errcode='22023'; end if;
   n:=txt::numeric;
   if (typ='integer' and trunc(n)<>n) or (f->>'minimum' is not null and n<(f->>'minimum')::numeric) or (f->>'maximum' is not null and n>(f->>'maximum')::numeric) then raise exception 'Numeric value outside study bounds' using errcode='22023'; end if;
  elsif typ='date' then
   if jsonb_typeof(v)<>'string' or txt !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$' then raise exception 'Invalid date' using errcode='22023'; end if;
   perform txt::date;
  elsif typ='text' then
   if jsonb_typeof(v)<>'string' or length(txt)>1000 then raise exception 'Invalid text' using errcode='22023'; end if;
  end if;
 end loop;
end $$;

create function emc_private.set_account(p_user uuid,p_name text,p_enabled boolean,p_admin boolean,p_create boolean,p_clinician boolean) returns void
language plpgsql security definer set search_path=''
as $$ declare a uuid:=emc_private.require_actor(); begin
 if not emc_private.is_admin() or p_user=a then raise exception 'Independent administrator required' using errcode='42501'; end if;
 if not exists(select 1 from auth.users where id=p_user and email_confirmed_at is not null and not is_anonymous and deleted_at is null) then raise exception 'Confirmed Auth account required' using errcode='22023'; end if;
 insert into public.emc_accounts(user_id,display_name,enabled,is_admin,can_create_studies,clinician_verified)
 values(p_user,trim(p_name),p_enabled,p_admin,p_create,p_clinician)
 on conflict(user_id) do update set display_name=excluded.display_name,enabled=excluded.enabled,
 is_admin=excluded.is_admin,can_create_studies=excluded.can_create_studies,clinician_verified=excluded.clinician_verified;
end $$;

create function emc_private.create_study(p_key text,p_title text,p_description text,p_fields jsonb) returns uuid
language plpgsql security definer set search_path=''
as $$ declare a uuid:=emc_private.require_actor(); sid uuid; begin
 if not exists(select 1 from public.emc_accounts where user_id=a and (is_admin or can_create_studies)) then raise exception 'Study creation denied' using errcode='42501'; end if;
 perform emc_private.validate_schema(p_fields);
 insert into public.emc_studies(study_key,title,description,created_by) values(lower(trim(p_key)),trim(p_title),coalesce(p_description,''),a) returning id into sid;
 insert into public.emc_schema_versions(study_id,version,fields,created_by) values(sid,1,p_fields,a);
 insert into public.emc_study_members(study_id,user_id,role,assigned_by) values(sid,a,'investigator',a);
 perform emc_private.log(sid,a,'study_created',sid,1,'{}'::jsonb);
 return sid;
end $$;

create function emc_private.set_member(p_study uuid,p_user uuid,p_role text) returns void
language plpgsql security definer set search_path=''
as $$ declare a uuid:=emc_private.require_actor(); old_role text; begin
 if not emc_private.is_admin() or p_user=a then raise exception 'Independent administrator required' using errcode='42501'; end if;
 perform 1 from public.emc_studies where id=p_study for update;
 if not found then raise exception 'Study not found' using errcode='22023'; end if;
 select role into old_role from public.emc_study_members where study_id=p_study and user_id=p_user;
 if p_role is null then delete from public.emc_study_members where study_id=p_study and user_id=p_user;
 else
  if p_role not in ('investigator','data_entry','reviewer') then raise exception 'Invalid study role' using errcode='22023'; end if;
  if not exists(select 1 from public.emc_accounts where user_id=p_user and enabled and (p_role<>'reviewer' or clinician_verified)) then raise exception 'Approved account and clinician verification required for reviewer' using errcode='22023'; end if;
  insert into public.emc_study_members(study_id,user_id,role,assigned_by) values(p_study,p_user,p_role,a)
  on conflict(study_id,user_id) do update set role=excluded.role,assigned_by=a,assigned_at=now();
 end if;
 perform emc_private.log(p_study,a,'membership_changed',p_user,null,jsonb_build_object('previous_role',old_role,'role',p_role));
end $$;

create function emc_private.capture_version(p_record public.emc_records,p_action text,p_actor uuid) returns void
language plpgsql security definer set search_path=''
as $$ begin
 insert into public.emc_record_versions(study_id,record_id,revision,schema_version,subject_code,visit_code,status,values_json,action,actor_id)
 values(p_record.study_id,p_record.id,p_record.revision,p_record.schema_version,p_record.subject_code,p_record.visit_code,p_record.status,p_record.values_json,p_action,p_actor);
 perform emc_private.log(p_record.study_id,p_actor,'record_'||p_action,p_record.id,p_record.revision,jsonb_build_object('status',p_record.status));
end $$;

create function emc_private.save_record(p_study uuid,p_record uuid,p_expected integer,p_subject text,p_visit text,p_values jsonb) returns uuid
language plpgsql security definer set search_path=''
as $$ declare a uuid; r public.emc_records; ver integer; fields jsonb; begin
 -- Lock study before record. Membership changes and release publication use
 -- the same lock, so an authorized write cannot interleave with revocation.
 perform 1 from public.emc_studies where id=p_study for share;
 a:=emc_private.require_role(p_study,array['investigator','data_entry']);
 if p_record is null then
  if p_expected is not null then raise exception 'New record must not have expected revision' using errcode='22023'; end if;
  select s.version,s.fields into ver,fields from public.emc_schema_versions s where study_id=p_study order by version desc limit 1;
  perform emc_private.validate_values(fields,p_values);
  insert into public.emc_records(study_id,subject_code,visit_code,schema_version,values_json,created_by,updated_by,data_edited_by)
  values(p_study,upper(trim(p_subject)),upper(trim(p_visit)),ver,p_values,a,a,a) returning * into r;
  perform emc_private.capture_version(r,'create',a);
 else
  select * into r from public.emc_records where id=p_record and study_id=p_study for update;
  if not found then raise exception 'Record does not exist in study' using errcode='42501'; end if;
  if p_expected is distinct from r.revision then raise exception 'Revision conflict; refresh the record' using errcode='40001'; end if;
  if r.status not in ('draft','returned') then raise exception 'Only draft or returned records can be edited; request revision first' using errcode='22023'; end if;
  if upper(trim(p_subject)) is distinct from r.subject_code or upper(trim(p_visit)) is distinct from r.visit_code then raise exception 'Record identity cannot change' using errcode='22023'; end if;
  select s.fields into fields from public.emc_schema_versions s where study_id=p_study and version=r.schema_version;
  perform emc_private.validate_values(fields,p_values);
  update public.emc_records set values_json=p_values,status='draft',revision=revision+1,updated_by=a,data_edited_by=a,updated_at=now() where id=r.id returning * into r;
  perform emc_private.capture_version(r,'edit',a);
 end if;
 return r.id;
end $$;

create function emc_private.submit_record(p_study uuid,p_record uuid,p_expected integer) returns void
language plpgsql security definer set search_path=''
as $$ declare a uuid; r public.emc_records; begin
 perform 1 from public.emc_studies where id=p_study for share;
 a:=emc_private.require_role(p_study,array['investigator','data_entry']);
 select * into r from public.emc_records where study_id=p_study and id=p_record for update;
 if not found then raise exception 'Record not found' using errcode='42501'; end if;
 if p_expected is distinct from r.revision then raise exception 'Revision conflict; refresh the record' using errcode='40001'; end if;
 if r.status not in ('draft','returned') then raise exception 'Record is not editable' using errcode='22023'; end if;
 update public.emc_records set status='submitted',revision=revision+1,updated_by=a,updated_at=now() where id=r.id returning * into r;
 perform emc_private.capture_version(r,'submit',a);
end $$;

create function emc_private.review_record(p_study uuid,p_record uuid,p_expected integer,p_decision text,p_note text) returns void
language plpgsql security definer set search_path=''
as $$ declare a uuid; r public.emc_records; begin
 perform 1 from public.emc_studies where id=p_study for share;
 a:=emc_private.require_role(p_study,array['reviewer']);
 if not exists(select 1 from public.emc_accounts where user_id=a and clinician_verified) then raise exception 'Verified clinician required' using errcode='42501'; end if;
 select * into r from public.emc_records where study_id=p_study and id=p_record for update;
 if not found then raise exception 'Record not found' using errcode='42501'; end if;
 if p_expected is distinct from r.revision then raise exception 'Revision conflict; refresh the record' using errcode='40001'; end if;
 if r.status<>'submitted' then raise exception 'Only submitted records can be reviewed' using errcode='22023'; end if;
 if a in (r.created_by,r.data_edited_by,r.updated_by) then raise exception 'Independent clinician review required' using errcode='42501'; end if;
 if p_decision is null or p_decision not in ('approve','return') or length(coalesce(p_note,''))>1000 or (p_decision='return' and length(trim(coalesce(p_note,'')))=0) then raise exception 'Invalid review decision or note' using errcode='22023'; end if;
 update public.emc_records set status=case when p_decision='approve' then 'reviewed' else 'returned' end,
 revision=revision+1,updated_by=a,updated_at=now() where id=r.id returning * into r;
 perform emc_private.capture_version(r,p_decision,a);
 insert into public.emc_reviews(study_id,record_id,revision,reviewer_id,decision,note) values(p_study,r.id,r.revision,a,p_decision,coalesce(p_note,''));
end $$;

-- A reviewed record may be reopened by the investigator with a reason;
-- previously released dataset versions remain frozen.
create function emc_private.reopen_record(p_study uuid,p_record uuid,p_expected integer,p_reason text) returns void
language plpgsql security definer set search_path=''
as $$ declare a uuid; r public.emc_records; begin
 perform 1 from public.emc_studies where id=p_study for share;
 a:=emc_private.require_role(p_study,array['investigator']);
 select * into r from public.emc_records where study_id=p_study and id=p_record for update;
 if not found then raise exception 'Record not found' using errcode='42501'; end if;
 if p_expected is distinct from r.revision then raise exception 'Revision conflict; refresh the record' using errcode='40001'; end if;
 if r.status<>'reviewed' or length(trim(coalesce(p_reason,''))) not between 1 and 500 then raise exception 'Reviewed record and correction reason required' using errcode='22023'; end if;
 update public.emc_records set status='returned',revision=revision+1,updated_by=a,updated_at=now() where id=r.id returning * into r;
 perform emc_private.capture_version(r,'reopen',a);
 perform emc_private.log(p_study,a,'correction_requested',r.id,r.revision,jsonb_build_object('reason',trim(p_reason)));
end $$;

-- Approved data is frozen by immutable revision references. Serializes with
-- record writes; no live record is silently substituted into an old release.
create function emc_private.publish_dataset(p_study uuid,p_label text) returns uuid
language plpgsql security definer set search_path=''
as $$ declare a uuid; v integer; n integer; manifest jsonb; checksum text; did uuid; begin
 perform 1 from public.emc_studies where id=p_study for update;
 a:=emc_private.require_role(p_study,array['investigator']);
 select coalesce(max(version),0)+1 into v from public.emc_dataset_versions where study_id=p_study;
 select count(*),jsonb_agg(jsonb_build_object('record_id',r.id,'revision',r.revision,'schema_version',r.schema_version) order by r.id)
 into n,manifest from public.emc_records r where r.study_id=p_study and r.status='reviewed';
 if n=0 then raise exception 'No clinician-reviewed records to publish' using errcode='22023'; end if;
 if n>10000 then raise exception 'Release exceeds prototype limit of 10000 rows' using errcode='22023'; end if;
 -- Hash includes each frozen value, identity, study and schema definition.
 select encode(sha256(convert_to(jsonb_build_object('study_id',p_study,
 'records',jsonb_agg(jsonb_build_object('record_id',rv.record_id,'revision',rv.revision,'subject_code',rv.subject_code,'visit_code',rv.visit_code,'schema_version',rv.schema_version,'values',rv.values_json,'fields',sv.fields) order by rv.record_id))::text,'UTF8')),'hex')
 into checksum from public.emc_record_versions rv
 join public.emc_records r on r.id=rv.record_id and r.revision=rv.revision and r.status='reviewed'
 join public.emc_schema_versions sv on sv.study_id=rv.study_id and sv.version=rv.schema_version where rv.study_id=p_study;
 insert into public.emc_dataset_versions(study_id,version,label,record_count,manifest,content_sha256,created_by)
 values(p_study,v,trim(p_label),n,jsonb_build_object('synthetic_only',true,'study_id',p_study,'version',v,'records',manifest),checksum,a) returning id into did;
 perform emc_private.log(p_study,a,'dataset_published',did,v,jsonb_build_object('record_count',n,'sha256',checksum));
 return did;
end $$;

create function emc_private.dataset_export(p_study uuid,p_dataset uuid) returns jsonb
language plpgsql security definer set search_path=''
as $$ declare a uuid:=emc_private.require_role(p_study,array['investigator','reviewer']); d public.emc_dataset_versions; result jsonb; begin
 select * into d from public.emc_dataset_versions where study_id=p_study and id=p_dataset;
 if not found then raise exception 'Dataset not found' using errcode='42501'; end if;
 select jsonb_build_object('study_id',d.study_id,'dataset_id',d.id,'version',d.version,'label',d.label,'record_count',d.record_count,
 'content_sha256',d.content_sha256,'synthetic_only',true,'records',jsonb_agg(jsonb_build_object('record_id',rv.record_id,'revision',rv.revision,'subject_code',rv.subject_code,'visit_code',rv.visit_code,'schema_version',rv.schema_version,'values',rv.values_json,'fields',sv.fields) order by rv.record_id))
 into result from jsonb_array_elements(d.manifest->'records') m
 join public.emc_record_versions rv on rv.record_id=(m->>'record_id')::uuid and rv.revision=(m->>'revision')::int and rv.study_id=p_study
 join public.emc_schema_versions sv on sv.study_id=rv.study_id and sv.version=rv.schema_version;
 if jsonb_array_length(result->'records') is distinct from d.record_count then raise exception 'Incomplete immutable dataset' using errcode='22023'; end if;
 if encode(sha256(convert_to(jsonb_build_object('study_id',d.study_id,'records',result->'records')::text,'UTF8')),'hex')<>d.content_sha256 then raise exception 'Dataset checksum mismatch' using errcode='22023'; end if;
 perform emc_private.log(p_study,a,'dataset_export_prepared',d.id,d.version,jsonb_build_object('record_count',d.record_count));
 return result;
end $$;

-- Client RPCs are SECURITY INVOKER; only private, audited function bodies
-- have definer privileges. They are independently authorization-checked.
create function public.emc_set_account(p_user uuid,p_name text,p_enabled boolean,p_admin boolean,p_create boolean,p_clinician boolean) returns void language sql security invoker set search_path='' as $$ select emc_private.set_account(p_user,p_name,p_enabled,p_admin,p_create,p_clinician) $$;
create function public.emc_create_study(p_key text,p_title text,p_description text,p_fields jsonb) returns uuid language sql security invoker set search_path='' as $$ select emc_private.create_study(p_key,p_title,p_description,p_fields) $$;
create function public.emc_set_member(p_study uuid,p_user uuid,p_role text) returns void language sql security invoker set search_path='' as $$ select emc_private.set_member(p_study,p_user,p_role) $$;
create function public.emc_save_record(p_study uuid,p_record uuid,p_expected integer,p_subject text,p_visit text,p_values jsonb) returns uuid language sql security invoker set search_path='' as $$ select emc_private.save_record(p_study,p_record,p_expected,p_subject,p_visit,p_values) $$;
create function public.emc_submit_record(p_study uuid,p_record uuid,p_expected integer) returns void language sql security invoker set search_path='' as $$ select emc_private.submit_record(p_study,p_record,p_expected) $$;
create function public.emc_review_record(p_study uuid,p_record uuid,p_expected integer,p_decision text,p_note text) returns void language sql security invoker set search_path='' as $$ select emc_private.review_record(p_study,p_record,p_expected,p_decision,p_note) $$;
create function public.emc_reopen_record(p_study uuid,p_record uuid,p_expected integer,p_reason text) returns void language sql security invoker set search_path='' as $$ select emc_private.reopen_record(p_study,p_record,p_expected,p_reason) $$;
create function public.emc_publish_dataset(p_study uuid,p_label text) returns uuid language sql security invoker set search_path='' as $$ select emc_private.publish_dataset(p_study,p_label) $$;
create function public.emc_dataset_export(p_study uuid,p_dataset uuid) returns jsonb language sql security invoker set search_path='' as $$ select emc_private.dataset_export(p_study,p_dataset) $$;

-- Remove the default PUBLIC execute grant from every private helper and each
-- public API; carefully grant only the authorization helpers and checked RPCs.
revoke all on all functions in schema emc_private from public, anon, authenticated;
grant execute on function emc_private.actor(), emc_private.is_admin(), emc_private.member_role(uuid) to authenticated;
grant execute on function emc_private.set_account(uuid,text,boolean,boolean,boolean,boolean),emc_private.create_study(text,text,text,jsonb),emc_private.set_member(uuid,uuid,text),emc_private.save_record(uuid,uuid,integer,text,text,jsonb),emc_private.submit_record(uuid,uuid,integer),emc_private.review_record(uuid,uuid,integer,text,text),emc_private.reopen_record(uuid,uuid,integer,text),emc_private.publish_dataset(uuid,text),emc_private.dataset_export(uuid,uuid) to authenticated;
do $$ declare f regprocedure; begin
 for f in select p.oid::regprocedure from pg_proc p join pg_namespace n on n.oid=p.pronamespace where n.nspname='public' and p.proname like 'emc\_%' escape '\' loop
 execute format('revoke all on function %s from public, anon, authenticated',f);
 execute format('grant execute on function %s to authenticated',f);
 end loop;
end $$;
commit;
