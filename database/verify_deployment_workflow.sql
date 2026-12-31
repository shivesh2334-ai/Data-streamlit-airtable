-- Dedicated synthetic staging load test. All temporary users, records and releases roll back.
begin;
insert into auth.users(id,email,email_confirmed_at,raw_app_meta_data,raw_user_meta_data,created_at,updated_at)
select ('90300000-0000-4000-8000-'||lpad(i::text,12,'0'))::uuid,
 'emc-deployment-test-'||i||'@example.invalid',now(),'{}','{}',now(),now() from generate_series(1,4) i;
insert into auth.sessions(id,user_id,created_at,updated_at)
select ('90400000-0000-4000-8000-'||lpad(i::text,12,'0'))::uuid,
 ('90300000-0000-4000-8000-'||lpad(i::text,12,'0'))::uuid,now(),now() from generate_series(1,4) i;
insert into public.emc_accounts(user_id,display_name,enabled,is_admin,can_create_studies,clinician_verified)
values ('90300000-0000-4000-8000-000000000001','Synthetic deployment admin',true,true,true,false);
set local role authenticated;
do $$
declare
 admin uuid:='90300000-0000-4000-8000-000000000001';
 investigator uuid:='90300000-0000-4000-8000-000000000002';
 operator uuid:='90300000-0000-4000-8000-000000000003';
 reviewer uuid:='90300000-0000-4000-8000-000000000004';
 sid uuid; rid uuid; ids uuid[]:='{}'; d1 uuid; d2 uuid; first jsonb; second jsonb;
 fields jsonb:='[{"key":"Age","label":"Age (years)","kind":"integer","required":true,"options":[],"minimum":18,"maximum":90},{"key":"CR","label":"Resistance","kind":"binary","required":true,"options":[]},{"key":"Species","label":"Organism","kind":"category","required":true,"options":["E. coli","Klebsiella spp."]}]';
begin
 perform set_config('request.jwt.claims',jsonb_build_object('sub',admin,'role','authenticated','session_id','90400000-0000-4000-8000-000000000001','is_anonymous',false)::text,true);
 perform public.emc_set_account(investigator,'Synthetic investigator',true,false,true,false);
 perform public.emc_set_account(operator,'Synthetic operator',true,false,false,false);
 perform public.emc_set_account(reviewer,'Synthetic verified reviewer',true,false,false,true);
 perform set_config('request.jwt.claims',jsonb_build_object('sub',investigator,'role','authenticated','session_id','90400000-0000-4000-8000-000000000002','is_anonymous',false)::text,true);
 sid:=public.emc_create_study('deployment_test_125','Synthetic deployment test cohort','No real patient data.',fields);
 perform set_config('request.jwt.claims',jsonb_build_object('sub',admin,'role','authenticated','session_id','90400000-0000-4000-8000-000000000001','is_anonymous',false)::text,true);
 perform public.emc_set_member(sid,operator,'data_entry');
 perform public.emc_set_member(sid,reviewer,'reviewer');
 perform set_config('request.jwt.claims',jsonb_build_object('sub',operator,'role','authenticated','session_id','90400000-0000-4000-8000-000000000003','is_anonymous',false)::text,true);
 for i in 1..125 loop
  rid:=public.emc_save_record(sid,null,null,'SYN-'||lpad(i::text,4,'0'),'V1',jsonb_build_object('Age',18+i%73,'CR',i%2,'Species',case when i%2=0 then 'E. coli' else 'Klebsiella spp.' end));
  ids:=array_append(ids,rid);
  if i<=110 then perform public.emc_submit_record(sid,rid,1); end if;
 end loop;
 if (select count(*) from public.emc_records where study_id=sid)<>125 then raise exception 'FAIL: 125-record cohort'; end if;
 perform set_config('request.jwt.claims',jsonb_build_object('sub',reviewer,'role','authenticated','session_id','90400000-0000-4000-8000-000000000004','is_anonymous',false)::text,true);
 for i in 1..110 loop
  perform public.emc_review_record(sid,ids[i],2,case when i<=100 then 'approve' else 'return' end,case when i<=100 then 'Synthetic approval' else 'Synthetic correction required' end);
 end loop;
 if (select count(*) from public.emc_records where study_id=sid and status='reviewed')<>100 or (select count(*) from public.emc_records where study_id=sid and status='returned')<>10 or (select count(*) from public.emc_records where study_id=sid and status='draft')<>15 then raise exception 'FAIL: review state totals'; end if;
 perform set_config('request.jwt.claims',jsonb_build_object('sub',investigator,'role','authenticated','session_id','90400000-0000-4000-8000-000000000002','is_anonymous',false)::text,true);
 d1:=public.emc_publish_dataset(sid,'Synthetic release v1'); first:=public.emc_dataset_export(sid,d1);
 if (first->>'record_count')::int<>100 then raise exception 'FAIL: drafts/returns excluded from release 1'; end if;
 perform set_config('request.jwt.claims',jsonb_build_object('sub',operator,'role','authenticated','session_id','90400000-0000-4000-8000-000000000003','is_anonymous',false)::text,true);
 for i in 101..110 loop
  perform public.emc_save_record(sid,ids[i],3,'SYN-'||lpad(i::text,4,'0'),'V1',jsonb_build_object('Age',19+i%72,'CR',i%2,'Species','E. coli'));
  perform public.emc_submit_record(sid,ids[i],4);
 end loop;
 perform set_config('request.jwt.claims',jsonb_build_object('sub',reviewer,'role','authenticated','session_id','90400000-0000-4000-8000-000000000004','is_anonymous',false)::text,true);
 for i in 101..110 loop perform public.emc_review_record(sid,ids[i],5,'approve','Synthetic correction reviewed'); end loop;
 perform set_config('request.jwt.claims',jsonb_build_object('sub',investigator,'role','authenticated','session_id','90400000-0000-4000-8000-000000000002','is_anonymous',false)::text,true);
 d2:=public.emc_publish_dataset(sid,'Synthetic release v2'); second:=public.emc_dataset_export(sid,d2);
 if (second->>'record_count')::int<>110 or first<>public.emc_dataset_export(sid,d1) or first->>'content_sha256'=second->>'content_sha256' then raise exception 'FAIL: versioning and integrity'; end if;
 if (select count(*) from public.emc_record_versions where study_id=sid)<>375 then raise exception 'FAIL: revision history count'; end if;
 if (select count(*) from public.emc_reviews where study_id=sid)<>120 then raise exception 'FAIL: review-event count'; end if;
 if not exists(select 1 from public.emc_audit where study_id=sid and action='dataset_export_prepared') then raise exception 'FAIL: export audit'; end if;
end $$;
reset role;
rollback;
select 'PASS: 125 synthetic records; 100 approved, 10 returned, 15 draft; 10 corrected and reapproved; release v1 100, v2 110; 375 immutable revisions; 120 review decisions; audit verified; all fixtures rolled back' as verification;
