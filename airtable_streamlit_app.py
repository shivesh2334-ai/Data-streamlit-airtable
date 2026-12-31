"""EMC Clinical Research Data Studio — Streamlit entry point."""
import hashlib
import hmac
import json
import os
import re
import time
from datetime import date

import pandas as pd
import streamlit as st

from research_core import (AMR, META, UNKNOWN, FIELD_TYPES, Field, Study, Store,
    ValidationError, binary_summary, csv_bytes, export_data, import_template,
    quality, seed, is_missing, validate)
from airtable_backend import Airtable, AirtableError, legacy_fields
from heart_failure_fixture import load_heart_failure_registry

st.set_page_config(page_title="EMC Clinical Research Data Studio",page_icon="🧬",layout="wide")
st.title("EMC Clinical Research Data Studio")
st.caption("Electronic case record forms · Data quality · Research analytics")
st.warning("Research prototype — synthetic data only. Do not enter patient identifiers, real clinical records or clinical decisions.")

def setting(key, default=""):
    # Deployment secrets are optional; no placeholder network requests.
    if key in os.environ: return os.environ[key]
    try: return st.secrets.get(key,default)
    except Exception: return default

def enabled(key): return str(setting(key)).lower() in ("1","true","yes")

def display(rows):
    if not rows: st.info("No records in this selection."); return
    st.dataframe(pd.DataFrame(rows),use_container_width=True,hide_index=True)

def report_error(exc):
    st.error(str(exc))

def make_widget(f,default=None,prefix="field"):
    key=f"{prefix}_{f.key}"
    label=f.label+(" *" if f.required else "")
    if f.kind=="binary":
        options=[0,1,*UNKNOWN]
        return st.selectbox(label,options,index=options.index(default) if default in options else None,
                            format_func=lambda x:{0:"0 — Negative / No",1:"1 — Positive / Yes"}.get(x,x),
                            placeholder="Select a result",key=key)
    if f.kind=="category":
        options=[*f.options,*UNKNOWN]
        return st.selectbox(label,options,index=options.index(default) if default in options else None,
                            placeholder="Select a result",key=key)
    if f.kind in ("number","integer"):
        # An explicit status distinguishes missing data from zero.
        states=["Enter value",*UNKNOWN]+(["Not provided"] if not f.required else [])
        selected=default if default in UNKNOWN else ("Not provided" if default is None and not f.required else "Enter value")
        state=st.radio("Data status · "+f.label,states,index=states.index(selected),horizontal=True,key=key+"_state")
        # Streamlit forms do not rerun when an inner input changes. Render both
        # controls; the chosen status takes precedence on submission.
        integer=f.kind=="integer"
        convert=int if integer else float
        initial=convert(default) if isinstance(default,(int,float)) else None
        val=st.number_input(label,min_value=convert(f.minimum) if f.minimum is not None else None,
                           max_value=convert(f.maximum) if f.maximum is not None else None,
                           value=initial,step=1 if integer else 0.1,key=key)
        return val if state=="Enter value" else None if state=="Not provided" else state
    if f.kind=="date":
        states=["Enter date",*UNKNOWN]+(["Not provided"] if not f.required else [])
        selected=default if default in UNKNOWN else ("Not provided" if default is None and not f.required else "Enter date")
        state=st.radio("Data status · "+f.label,states,index=states.index(selected),horizontal=True,key=key+"_state")
        initial=None
        if default is not None and default not in UNKNOWN:
            initial=date.fromisoformat(str(default))
        val=st.date_input(label,value=initial,key=key)
        return val.isoformat() if state=="Enter date" and val else None if state in ("Enter date","Not provided") else state
    return st.text_area(label,value="" if default is None else str(default),max_chars=1000,key=key,
                        help="Synthetic text only. Never include names, contact details or identifiers.")

def fields_form(study,prefix,record=None):
    values={}
    for group in dict.fromkeys(f.group for f in study.fields):
        st.markdown("#### "+group)
        fields=[f for f in study.fields if f.group==group]
        cols=st.columns(2)
        for i,f in enumerate(fields):
            with cols[i%2]: values[f.key]=make_widget(f,(record or {}).get(f.key),prefix)
    return values

def toast(message):
    st.session_state.notice=message
    st.rerun()

if "store" not in st.session_state:
    initial_store=Store()
    seed(initial_store,"amr",125)
    load_heart_failure_registry(initial_store)
    st.session_state.store=initial_store
store=st.session_state.store
if "notice" in st.session_state: st.success(st.session_state.pop("notice"))

mode_choices=["Synthetic research workspace"]
if enabled("ENABLE_AIRTABLE_STAGING"): mode_choices.append("Airtable staging")
if enabled("ENABLE_SUPABASE_WORKSPACE"): mode_choices.append("Supabase research workspace")
mode=st.sidebar.radio("Workspace",mode_choices)

if mode=="Supabase research workspace":
    from cloud_workspace import render
    from supabase_backend import CloudError
    try:
        render(setting, fields_form, display)
    except CloudError as exc:
        st.error(str(exc))
    st.stop()

if mode=="Airtable staging":
    st.subheader("Airtable · AMR staging")
    st.info("Only connect a dedicated synthetic/test base. Existing AMR field names are retained; no production migration is performed.")
    passphrase=str(setting("STAGING_ACCESS_PASSWORD"))
    if len(passphrase)<16:
        st.error("Staging is locked. Configure a strong STAGING_ACCESS_PASSWORD (at least 16 characters) in deployment secrets.")
        st.stop()
    if not st.session_state.get("staging_ok",False):
        with st.form("unlock_staging"):
            password=st.text_input("Staging access password",type="password")
            consent=st.checkbox("This is a dedicated synthetic Airtable test base.")
            unlock=st.form_submit_button("Unlock staging")
        if unlock:
            if time.monotonic()<st.session_state.get("next_staging_attempt",0):
                st.error("Wait before trying again.")
            elif consent and hmac.compare_digest(password,passphrase):
                st.session_state.staging_ok=True
                st.rerun()
            else:
                st.session_state.next_staging_attempt=time.monotonic()+3
                st.error("Access denied.")
        st.stop()
    if st.sidebar.button("Lock staging"):
        for key in ("staging_ok","staging_rows","staging_submitted"):
            st.session_state.pop(key,None)
        st.rerun()
    try:
        client=Airtable(str(setting("AIRTABLE_BASE_ID")),str(setting("AIRTABLE_TABLE_NAME","Patient_Records")),str(setting("AIRTABLE_PAT") or setting("AIRTABLE_API_KEY")))
    except AirtableError as exc:
        report_error(exc); st.stop()
    if st.button("Test connection / Refresh records"):
        try:
            st.session_state.staging_rows=client.list_records()
            st.success(f"Connected · {len(st.session_state.staging_rows)} records retrieved across all pages.")
        except AirtableError as exc:
            st.session_state.pop("staging_rows",None)
            report_error(exc)
    rows=st.session_state.get("staging_rows")
    if rows is None:
        st.info("Connect successfully before viewing or exporting data.")
    else:
        st.metric("Retrieved records",len(rows))
        # Allowlist original study fields; ignore any extra database columns.
        columns=["airtable_id","Created_At",*(f.key for f in AMR.fields if f.kind!="text")]
        projected=[{k:r.get(k) for k in columns} for r in rows]
        display(projected)
        st.download_button("Download staging CSV",csv_bytes(projected,columns),"amr_staging.csv","text/csv")
        st.dataframe(pd.DataFrame(binary_summary(AMR,rows)),hide_index=True,use_container_width=True)
    if enabled("ENABLE_AIRTABLE_STAGING_WRITES") and rows is not None:
        with st.expander("Add synthetic AMR record to staging"):
            with st.form("staging_add",clear_on_submit=False):
                values=fields_form(AMR,"staging")
                confirm=st.checkbox("Confirm synthetic record; no patient data.")
                submit=st.form_submit_button("Save to staging")
            if submit:
                try:
                    if not confirm: raise ValidationError("Confirm synthetic data before submitting.")
                    fields=legacy_fields(AMR,values)
                    fingerprint=hashlib.sha256(json.dumps(fields,sort_keys=True).encode()).hexdigest()
                    previous=st.session_state.setdefault("staging_submitted",set())
                    if fingerprint in previous: raise ValidationError("Identical submission already attempted in this session. Check staging records first.")
                    # Retain attempt even if outcome uncertain; never retry automatically.
                    previous.add(fingerprint)
                    st.session_state.pop("staging_rows",None)
                    record_id=client.create(fields)
                    st.success("Saved test record. Refresh to confirm it appears.")
                except (ValidationError,AirtableError) as exc: report_error(exc)
    else:
        st.caption("Staging writes are opt-in and require a successful connection.")
    st.caption("The staging entry gate is not production identity management. Use private deployment access controls; staging only.")
    st.stop()

# Session-local demo navigation.
study_key=st.sidebar.selectbox("Study",list(store.studies),index=list(store.studies).index("heart_failure"),format_func=lambda k:store.studies[k].title)
study=store.studies[study_key]
records=store.records[study_key]
page=st.sidebar.radio("Research workspace",["Overview","Study builder","Data collection","Dataset manager","Quality & review","Analytics","ML laboratory","Export centre"])
st.sidebar.caption("Demo workspace · data resets when the session ends.")
st.subheader(study.title)
st.caption(study.description)
if not records and page=="Overview":
    if st.button("Generate 125 synthetic records"):
        seed(store,study_key,125); toast("125 synthetic records generated.")
if page=="Overview":
    c=st.columns(4)
    c[0].metric("Records",len(records))
    c[1].metric("Subjects",len({r["subject_code"] for r in records}))
    c[2].metric("Reviewed (demo)",sum(r["status"]=="Reviewed" for r in records))
    c[3].metric("Drafts",sum(r["status"]=="Draft" for r in records))
    st.markdown("### Registry preview" if study_key=="heart_failure" else "### Recent records")
    if study_key=="heart_failure":
        display([{k:r.get(k) for k in ("subject_code","Age","Sex","HF_Phenotype","LVEF","NYHA","NT_proBNP","eGFR","status")} for r in records[:12]])
        st.caption("Open Dataset manager to view all records and variables, or Export centre to download the synthetic cohort.")
    else:
        display([{k:r[k] for k in ("subject_code","visit_code","status","revision","updated_at")} for r in records[-10:][::-1]])
    st.markdown("### Study variables")
    display([{"Variable":f.key,"Label":f.label,"Type":f.kind,"Required":f.required,"Group":f.group} for f in study.fields])

elif page=="Study builder":
    st.markdown("### Create a synthetic study")
    st.caption("Define variables before creating the study. Existing study schemas remain unchanged.")
    if "builder_fields" not in st.session_state: st.session_state.builder_fields=[]
    with st.form("study_variable"):
        key=st.text_input("Variable key",placeholder="e.g. systolic_bp")
        label=st.text_input("Display label")
        kind=st.selectbox("Field type",FIELD_TYPES,index=1)
        group=st.text_input("Section",value="Study variables")
        required=st.checkbox("Required",value=True)
        options=st.text_input("Category options (comma separated; only for category)")
        col1,col2=st.columns(2)
        minimum=col1.number_input("Minimum (numeric fields)",value=None)
        maximum=col2.number_input("Maximum (numeric fields)",value=None)
        add=st.form_submit_button("Add variable")
    if add:
        try:
            if kind=="integer" and any(x is not None and not x.is_integer() for x in (minimum,maximum)):
                raise ValidationError("Integer bounds must be whole numbers.")
            field=Field(key.strip(),label.strip(),kind,required,tuple(x.strip() for x in options.split(",") if x.strip()) if kind=="category" else (),
                        minimum if kind in ("integer","number") else None,maximum if kind in ("integer","number") else None,group.strip() or "Study variables")
            if any(x.key.lower()==field.key.lower() for x in st.session_state.builder_fields):
                raise ValidationError("Variable key already exists.")
            st.session_state.builder_fields.append(field)
        except ValidationError as exc: report_error(exc)
    pending=st.session_state.builder_fields
    if pending:
        display([{"Variable":f.key,"Label":f.label,"Type":f.kind,"Required":f.required,"Options":", ".join(f.options)} for f in pending])
        if st.button("Remove last variable"): pending.pop(); st.rerun()
    with st.form("new_study"):
        title=st.text_input("Study title")
        slug=st.text_input("Study key",placeholder="e.g. icu_fluid")
        description=st.text_area("Study description")
        create=st.form_submit_button("Create study")
    if create:
        try:
            store.add_study(Study(slug.strip(),title.strip(),description.strip(),tuple(pending)))
            st.session_state.builder_fields=[]
            toast("Study created. Select it in the sidebar.")
        except ValidationError as exc: report_error(exc)

elif page=="Data collection":
    st.markdown("### New electronic case record")
    with st.form("record_"+study_key,clear_on_submit=False):
        col1,col2=st.columns(2)
        subject=col1.text_input("Synthetic subject code *",placeholder="SYN-0001",max_chars=48)
        visit=col2.text_input("Visit code *",placeholder="V1",max_chars=48)
        values=fields_form(study,"new_"+study_key)
        confirm=st.checkbox("I confirm these data are synthetic and contain no patient identifiers.")
        submitted=st.form_submit_button("Save draft",type="primary")
    if submitted:
        try:
            if not confirm: raise ValidationError("Confirm the data are synthetic.")
            store.add(study_key,subject,visit,values)
            toast("Draft saved. Review it in Dataset manager.")
        except ValidationError as exc: report_error(exc)
    st.markdown("### Import synthetic CSV")
    st.download_button("Download import template",import_template(study),study_key+"_template.csv","text/csv")
    with st.form("import_"+study_key):
        uploaded=st.file_uploader("Upload CSV",type=["csv"],key="upload_"+study_key)
        confirm_import=st.checkbox("File contains synthetic, non-identifying records only.")
        import_submit=st.form_submit_button("Validate and import")
    if import_submit:
        try:
            if not uploaded or not confirm_import: raise ValidationError("Select a synthetic CSV and confirm.")
            if uploaded.size>2_000_000: raise ValidationError("Import limit is 2 MB.")
            count=store.bulk_import(study_key,uploaded.getvalue().decode("utf-8-sig"))
            toast(f"Imported {count} records as drafts.")
        except (ValidationError,UnicodeDecodeError) as exc: report_error(exc)

elif page=="Dataset manager":
    st.markdown("### Search and manage records")
    search=st.text_input("Filter subject or visit code").strip().upper()
    status=st.selectbox("Review status",["All","Draft","Reviewed"])
    selected=[r for r in records if (not search or search in r["subject_code"] or search in r["visit_code"]) and (status=="All" or r["status"]==status)]
    st.caption(f"{len(selected)} of {len(records)} records")
    display([{k:r.get(k) for k in ("subject_code","visit_code","status","revision",*(f.key for f in study.fields if f.kind!="text"))} for r in selected])
    if selected:
        by_id={r["record_id"]:r for r in selected}
        rid=st.selectbox("Record to inspect",list(by_id),format_func=lambda k:by_id[k]["subject_code"]+" · "+by_id[k]["visit_code"])
        r=by_id[rid]
        with st.expander("Edit selected record",expanded=True):
            with st.form("edit_"+rid+"_"+str(r["revision"])):
                values=fields_form(study,"edit_"+rid+"_"+str(r["revision"]),r)
                submit=st.form_submit_button("Save revision")
            if submit:
                try:
                    store.update(study_key,rid,r["revision"],values)
                    toast("Revision saved; record returned to draft.")
                except ValidationError as exc: report_error(exc)
        if r["status"]=="Draft":
            review=st.checkbox("I reviewed the synthetic record against its study variables.",key="review_"+rid+"_"+str(r["revision"]))
            if st.button("Mark reviewed (demo)",disabled=not review):
                try:
                    store.review(study_key,rid,r["revision"])
                    toast("Marked reviewed in demo.")
                except ValidationError as exc: report_error(exc)

elif page=="Quality & review":
    st.markdown("### Variable completeness")
    display(quality(study,records))
    st.markdown("### Review queue")
    display([{k:r[k] for k in ("subject_code","visit_code","revision","updated_at")} for r in records if r["status"]=="Draft"])
    st.markdown("### Session audit history")
    display([e for e in store.audit if e["study"]==study_key][::-1])

elif page=="Analytics":
    st.markdown("### Descriptive research analytics")
    cohort=st.selectbox("Cohort",["All synthetic records","Reviewed only"])
    selected=[r for r in records if cohort=="All synthetic records" or r["status"]=="Reviewed"]
    st.metric("Records in cohort",len(selected))
    summary=binary_summary(study,selected)
    if summary:
        st.markdown("#### Binary outcome summary")
        display(summary); st.bar_chart(pd.DataFrame(summary).set_index("Variable")[["Positive","Negative"]])
    categories=[f.key for f in study.fields if f.kind=="category"]
    if categories and selected:
        key=st.selectbox("Categorical variable",categories)
        counts=pd.Series([r.get(key) if not is_missing(r.get(key)) else "Unknown / missing" for r in selected]).value_counts()
        st.bar_chart(counts)
    nums=[f.key for f in study.fields if f.kind in ("integer","number")]
    if nums and selected:
        key=st.selectbox("Numeric variable",nums)
        vals=pd.to_numeric(pd.Series([r.get(key) for r in selected]),errors="coerce").dropna()
        if len(vals): st.dataframe(vals.describe().to_frame("Value"),use_container_width=True)
        else: st.info("No known numeric values.")

elif page=="ML laboratory":
    st.markdown("### Synthetic classification baseline")
    st.info("For research workflow testing only. Grouped subject-level holdout, preprocessing fitted on training data, no patient predictions.")
    targets=[f.key for f in study.fields if f.kind=="binary"]
    if not targets: st.info("Create a binary study variable to use the baseline.")
    else:
        target=st.selectbox("Target",targets)
        options=[f.key for f in study.fields if f.key!=target and f.kind in ("category","integer","number","binary")]
        features=st.multiselect("Predictor variables (exclude downstream outcomes and leakage)",options)
        confirm=st.checkbox("I checked the selected predictor variables for outcome leakage.")
        if st.button("Run grouped holdout",disabled=not features or not confirm):
            try:
                from ml_lab import run_baseline
                result=run_baseline(study,records,target,features)
                c=st.columns(3)
                c[0].metric("Holdout accuracy",f"{result['accuracy']:.1%}")
                c[1].metric("Balanced accuracy",f"{result['balanced_accuracy']:.1%}")
                c[2].metric("Majority baseline",f"{result['majority_accuracy']:.1%}")
                st.json(result)
                st.caption("Synthetic correlations are not evidence of clinical model performance.")
            except (ValidationError,ImportError) as exc: report_error(exc)

elif page=="Export centre":
    st.markdown("### Download a reproducible synthetic dataset")
    cohort=st.radio("Export cohort",["Reviewed only","All records (includes drafts)"])
    selected=[r for r in records if cohort!="Reviewed only" or r["status"]=="Reviewed"]
    include_text=st.checkbox("Include synthetic free-text fields (off by default)")
    csv_data,json_data,manifest=export_data(study,selected,include_text)
    st.metric("Records in export",len(selected))
    c=st.columns(3)
    c[0].download_button("Download CSV",csv_data,study_key+"_synthetic.csv","text/csv",disabled=not selected)
    c[1].download_button("Download JSON",json_data,study_key+"_synthetic.json","application/json",disabled=not selected)
    c[2].download_button("Download manifest",json.dumps(manifest,indent=2),study_key+"_manifest.json","application/json")
    st.caption("Manifest includes a content hash and variable definitions. CSV text is protected against formula execution.")
    st.json(manifest,expanded=False)
