-- Execute only in dedicated synthetic test project. All fixtures roll back.
begin;
-- Real Auth schema, but no persistent test users; no passwords are set.
insert into auth.users(id,email,email_confirmed_at,raw_app_meta_data,raw_user_meta_data,created_at,updated_at)
select ('90100000-0000-4000-8000-'||lpad(i::text,12,'0'))::uuid,
 'emc-db-test-'||i||'@example.invalid',now(),'{}','{}',now(),now() from generate_series(1,6) i;
insert into auth.sessions(id,user_id,created_at,updated_at)
select ('90200000-0000-4000-8000-'||lpad(i::text,12,'0'))::uuid,
 ('90100000-0000-4000-8000-'||lpad(i::text,12,'0'))::uuid,now(),now() from generate_series(1,6) i;
insert into public.emc_accounts(user_id,display_name,enabled,is_admin,can_create_studies,clinician_verified)
values ('90100000-0000-4000-8000-000000000001','Synthetic admin',true,true,true,false);

set local role anon;
do $$ begin
 begin perform 1 from public.emc_studies; raise exception 'FAIL: anonymous table read allowed'; exception when insufficient_privilege then null; end;
 begin perform public.emc_create_study('denied','Denied','', '[]'); raise exception 'FAIL: anonymous RPC allowed'; exception when insufficient_privilege then null; end;
end $$;
reset role;
set local role authenticated;

do $$
declare
 admin uuid:='90100000-0000-4000-8000-000000000001';
 investigator uuid:='90100000-0000-4000-8000-000000000002';
 operator uuid:='90100000-0000-4000-8000-000000000003';
 reviewer uuid:='90100000-0000-4000-8000-000000000004';
 outsider uuid:='90100000-0000-4000-8000-000000000005';
 pending uuid:='90100000-0000-4000-8000-000000000006';
 sid uuid; other_study uuid; rid uuid; dataset1 uuid; dataset2 uuid;
 fields jsonb:='[{"key":"Age","label":"Age","kind":"integer","required":true,"options":[],"minimum":18,"maximum":90},{"key":"CR","label":"Resistance","kind":"binary","required":true,"options":[]}]';
 data jsonb:='{"Age":65,"CR":1}'; first jsonb; final jsonb;
begin
 -- Authenticated but unapproved user cannot see or create.
 perform set_config('request.jwt.claims',jsonb_build_object('sub',pending,'role','authenticated','session_id','90200000-0000-4000-8000-000000000006','is_anonymous',false)::text,true);
 if exists(select 1 from public.emc_accounts) then raise exception 'FAIL: pending account directory access'; end if;
 begin perform public.emc_create_study('denied','Denied','',fields); raise exception 'FAIL: pending account write'; exception when insufficient_privilege then null; end;

 perform set_config('request.jwt.claims',jsonb_build_object('sub',admin,'role','authenticated','session_id','90200000-0000-4000-8000-000000000001','is_anonymous',false)::text,true);
 perform public.emc_set_account(investigator,'Synthetic investigator',true,false,true,false);
 perform public.emc_set_account(operator,'Synthetic operator',true,false,false,false);
 perform public.emc_set_account(reviewer,'Synthetic verified reviewer',true,false,false,true);
 perform public.emc_set_account(outsider,'Synthetic unrelated user',true,false,false,false);
 begin perform public.emc_set_account(admin,'Self promotion',true,true,true,true); raise exception 'FAIL: self-account modification'; exception when insufficient_privilege then null; end;
 other_study:=public.emc_create_study('emc_test_other','Other confidential synthetic study','',fields);

 perform set_config('request.jwt.claims',jsonb_build_object('sub',investigator,'role','authenticated','session_id','90200000-0000-4000-8000-000000000002','is_anonymous',false)::text,true);
 begin perform public.emc_create_study('invalid','Invalid schema','','[{"key":"phone","label":"Phone","kind":"text","required":true}]'); raise exception 'FAIL: identifier variable accepted'; exception when invalid_parameter_value then null; end;
 sid:=public.emc_create_study('emc_test_amr','Synthetic security test','',fields);
 if exists(select 1 from public.emc_studies where id=other_study) then raise exception 'FAIL: cross-study metadata leak'; end if;
 begin perform public.emc_set_member(sid,outsider,'investigator'); raise exception 'FAIL: investigator granted membership'; exception when insufficient_privilege then null; end;

 perform set_config('request.jwt.claims',jsonb_build_object('sub',admin,'role','authenticated','session_id','90200000-0000-4000-8000-000000000001','is_anonymous',false)::text,true);
 perform public.emc_set_member(sid,operator,'data_entry');
 perform public.emc_set_member(sid,reviewer,'reviewer');
 begin perform public.emc_set_member(sid,outsider,'reviewer'); raise exception 'FAIL: unverified reviewer assignment'; exception when invalid_parameter_value then null; end;

 perform set_config('request.jwt.claims',jsonb_build_object('sub',operator,'role','authenticated','session_id','90200000-0000-4000-8000-000000000003','is_anonymous',false)::text,true);
 begin perform public.emc_save_record(other_study,null,null,'SYN-1','V1',data); raise exception 'FAIL: cross-study write'; exception when insufficient_privilege then null; end;
 begin perform public.emc_save_record(sid,null,null,'SYN-1','V1','{"Age":100,"CR":1}'); raise exception 'FAIL: numeric bounds bypass'; exception when invalid_parameter_value then null; end;
 begin perform public.emc_save_record(sid,null,null,'SYN-1','V1','{"Age":65,"CR":"1"}'); raise exception 'FAIL: invalid binary accepted'; exception when invalid_parameter_value then null; end;
 begin perform public.emc_save_record(sid,null,null,'SYN-1','V1','{"Age":65}'); raise exception 'FAIL: required field absent'; exception when invalid_parameter_value then null; end;
 begin perform public.emc_save_record(sid,null,null,'REAL-ID','V1',data); raise exception 'FAIL: non-synthetic code accepted'; exception when check_violation then null; end;
 rid:=public.emc_save_record(sid,null,null,'syn-1','v1',data);
 begin perform public.emc_save_record(sid,null,null,'SYN-1','V1',data); raise exception 'FAIL: duplicate accepted'; exception when unique_violation then null; end;
 begin update public.emc_records set status='reviewed' where id=rid; raise exception 'FAIL: direct record update allowed'; exception when insufficient_privilege then null; end;
 begin insert into public.emc_audit(actor_id,action) values(operator,'forged'); raise exception 'FAIL: audit forgery allowed'; exception when insufficient_privilege then null; end;
 begin perform public.emc_save_record(sid,rid,0,'SYN-1','V1',data); raise exception 'FAIL: stale revision accepted'; exception when serialization_failure then null; end;
 perform public.emc_submit_record(sid,rid,1);
 begin perform public.emc_review_record(sid,rid,2,'approve',''); raise exception 'FAIL: operator review allowed'; exception when insufficient_privilege then null; end;
 begin perform public.emc_publish_dataset(sid,'denied'); raise exception 'FAIL: operator export release allowed'; exception when insufficient_privilege then null; end;
 if exists(select 1 from public.emc_record_versions where record_id=rid) then raise exception 'FAIL: operator accessed protected history'; end if;

 perform set_config('request.jwt.claims',jsonb_build_object('sub',outsider,'role','authenticated','session_id','90200000-0000-4000-8000-000000000005','is_anonymous',false,'user_metadata',jsonb_build_object('role','administrator'))::text,true);
 if exists(select 1 from public.emc_records where id=rid) then raise exception 'FAIL: outsider record access'; end if;
 begin perform public.emc_review_record(sid,rid,2,'approve',''); raise exception 'FAIL: outsider approval'; exception when insufficient_privilege then null; end;

 -- Even after role promotion and clinician attestation, a record author
 -- cannot approve their own data.
 perform set_config('request.jwt.claims',jsonb_build_object('sub',admin,'role','authenticated','session_id','90200000-0000-4000-8000-000000000001','is_anonymous',false)::text,true);
 perform public.emc_set_account(operator,'Synthetic operator',true,false,false,true);
 perform public.emc_set_member(sid,operator,'reviewer');
 perform set_config('request.jwt.claims',jsonb_build_object('sub',operator,'role','authenticated','session_id','90200000-0000-4000-8000-000000000003','is_anonymous',false)::text,true);
 begin perform public.emc_review_record(sid,rid,2,'approve','Self review'); raise exception 'FAIL: creator self-review'; exception when insufficient_privilege then null; end;
 perform set_config('request.jwt.claims',jsonb_build_object('sub',admin,'role','authenticated','session_id','90200000-0000-4000-8000-000000000001','is_anonymous',false)::text,true);
 perform public.emc_set_member(sid,operator,'data_entry');
 perform public.emc_set_account(operator,'Synthetic operator',true,false,false,false);

 perform set_config('request.jwt.claims',jsonb_build_object('sub',reviewer,'role','authenticated','session_id','90200000-0000-4000-8000-000000000004','is_anonymous',false)::text,true);
 begin perform public.emc_save_record(sid,rid,2,'SYN-1','V1',data); raise exception 'FAIL: reviewer could edit data'; exception when insufficient_privilege then null; end;
 perform public.emc_review_record(sid,rid,2,'approve','Synthetic review');
 if not exists(select 1 from public.emc_reviews where record_id=rid and reviewer_id=reviewer and revision=3) then raise exception 'FAIL: reviewer attribution'; end if;

 perform set_config('request.jwt.claims',jsonb_build_object('sub',investigator,'role','authenticated','session_id','90200000-0000-4000-8000-000000000002','is_anonymous',false)::text,true);
 dataset1:=public.emc_publish_dataset(sid,'Release 1');
 first:=public.emc_dataset_export(sid,dataset1);
 if (first->>'record_count')::int<>1 or first->'records'->0->'values'->>'Age'<>'65' then raise exception 'FAIL: initial release content'; end if;
 perform public.emc_reopen_record(sid,rid,3,'Synthetic correction');
 perform public.emc_save_record(sid,rid,4,'SYN-1','V1','{"Age":66,"CR":0}');
 perform public.emc_submit_record(sid,rid,5);
 begin delete from public.emc_record_versions where record_id=rid; raise exception 'FAIL: history deletion'; exception when insufficient_privilege then null; end;
 begin update public.emc_dataset_versions set manifest='{}' where id=dataset1; raise exception 'FAIL: release mutation'; exception when insufficient_privilege then null; end;

 perform set_config('request.jwt.claims',jsonb_build_object('sub',reviewer,'role','authenticated','session_id','90200000-0000-4000-8000-000000000004','is_anonymous',false)::text,true);
 perform public.emc_review_record(sid,rid,6,'approve','Correction reviewed');

 perform set_config('request.jwt.claims',jsonb_build_object('sub',investigator,'role','authenticated','session_id','90200000-0000-4000-8000-000000000002','is_anonymous',false)::text,true);
 dataset2:=public.emc_publish_dataset(sid,'Release 2');
 final:=public.emc_dataset_export(sid,dataset2);
 if final->'records'->0->'values'->>'Age'<>'66' or final->>'content_sha256'=first->>'content_sha256' or first<>public.emc_dataset_export(sid,dataset1) then raise exception 'FAIL: immutable release or hash integrity'; end if;
 if (select count(*) from public.emc_record_versions where record_id=rid)<>7 then raise exception 'FAIL: revision history'; end if;
 if not exists(select 1 from public.emc_audit where study_id=sid and actor_id=reviewer and action='record_approve') then raise exception 'FAIL: review audit event'; end if;

 -- Admin may administer metadata but cannot see clinical records without membership.
 perform set_config('request.jwt.claims',jsonb_build_object('sub',admin,'role','authenticated','session_id','90200000-0000-4000-8000-000000000001','is_anonymous',false)::text,true);
 if exists(select 1 from public.emc_records where id=rid) then raise exception 'FAIL: admin implicit clinical access'; end if;
 perform public.emc_set_member(sid,operator,null);
 perform set_config('request.jwt.claims',jsonb_build_object('sub',operator,'role','authenticated','session_id','90200000-0000-4000-8000-000000000003','is_anonymous',false)::text,true);
 if exists(select 1 from public.emc_records where id=rid) then raise exception 'FAIL: revoked member still sees record'; end if;
 begin perform public.emc_save_record(sid,null,null,'SYN-2','V1',data); raise exception 'FAIL: revoked member still writes'; exception when insufficient_privilege then null; end;

 -- Active JWT without real session and anonymous login fail closed.
 perform set_config('request.jwt.claims',jsonb_build_object('sub',investigator,'role','authenticated','session_id','90200000-0000-4000-8000-999999999999','is_anonymous',false)::text,true);
 if exists(select 1 from public.emc_records where id=rid) then raise exception 'FAIL: missing session accepted'; end if;
 perform set_config('request.jwt.claims',jsonb_build_object('sub',investigator,'role','authenticated','session_id','90200000-0000-4000-8000-000000000002','is_anonymous',true)::text,true);
 if exists(select 1 from public.emc_records where id=rid) then raise exception 'FAIL: anonymous JWT accepted'; end if;
end $$;
reset role;
rollback;
select 'PASS: synthetic permission, review, version, export and audit assertions; fixtures rolled back' as verification;
