"""Authenticated Streamlit research workspace (synthetic staging only)."""
from __future__ import annotations

from dataclasses import asdict
import json
from uuid import UUID
import pandas as pd
import streamlit as st
from research_core import (TEMPLATES, Field, Study, ValidationError, validate, quality,
                           binary_summary, csv_bytes)
from supabase_backend import Supabase, CloudError

ROLE_LABELS = {"investigator":"Investigator","data_entry":"Data-entry operator","reviewer":"Clinician reviewer"}
EDIT_ROLES = ("investigator","data_entry")

def study_from_row(row, fields):
    return Study(row["study_key"],row["title"],row["description"],
                 tuple(Field(**{**f,"options":tuple(f.get("options") or [])}) for f in fields))

def render(setting, fields_form, display):
    st.subheader("Secure central research workspace")
    st.warning("Dedicated synthetic test database. Do not enter real patient information. Use fictional SYN- subject codes.")
    try:
        client = Supabase(setting("SUPABASE_URL"),setting("SUPABASE_PUBLISHABLE_KEY"))
    except CloudError as exc:
        st.error(str(exc)); return

    def reset():
        st.session_state.pop("cloud_session",None)
        st.session_state.pop("cloud_export",None)

    def flash(message):
        st.session_state.cloud_notice=message
        st.session_state.pop("cloud_export",None)
        st.rerun()

    if "cloud_notice" in st.session_state:
        st.success(st.session_state.pop("cloud_notice"))

    session=st.session_state.get("cloud_session")
    if session is None:
        with st.form("cloud_login",clear_on_submit=True):
            email=st.text_input("Approved researcher email")
            password=st.text_input("Password",type="password")
            login=st.form_submit_button("Sign in",type="primary")
        if login:
            try:
                st.session_state.cloud_session=client.login(email,password)
                st.rerun()
            except CloudError as exc:
                st.error(str(exc))
        st.caption("Invitation-only research access: administrator must approve an authenticated user and assign a study role.")
        return
    if st.sidebar.button("Sign out of Supabase"):
        try: client.logout(session)
        except CloudError: pass
        reset(); st.rerun()

    def list_rows(table, **kwargs):
        return client.list_rows(session,table,**kwargs)

    def rpc(name, **kwargs):
        return client.rpc(session,name,kwargs)

    # Re-read permissions on each rerun; do not cache account or memberships.
    try:
        accounts=list_rows("emc_accounts",filters={"user_id":session.user_id},order="user_id.asc",primary_key=("user_id",))
        if not accounts:
            reset()
            st.warning("Account not yet approved, disabled, or session revoked. Contact the administrator.")
            return
        account=accounts[0]
        is_admin=account["is_admin"]
        studies=list_rows("emc_studies",order="study_key.asc")
        memberships=list_rows("emc_study_members",filters={"user_id":session.user_id},
                              order="study_id.asc,user_id.asc",primary_key=("study_id","user_id"))
    except CloudError as exc:
        reset(); st.error(str(exc)); return

    st.sidebar.caption(account["display_name"]+(" · Administrator" if is_admin else ""))
    study_by_id={row["id"]:row for row in studies}
    roles={m["study_id"]:m["role"] for m in memberships}
    pages=["Study overview"]
    if account["can_create_studies"] or is_admin: pages.append("Create study")
    if roles: pages += ["Data collection","Records & review","Research analytics","Released datasets","Audit history"]
    if is_admin: pages.append("Administration")
    page=st.sidebar.radio("Central workspace",pages,key="cloud_page")
    st.sidebar.caption("Synced from Supabase on each interaction. Refresh for updates from other devices.")
    if st.sidebar.button("Refresh central data"): st.rerun()

    # Control-plane access is not automatically clinical access.
    clinical=[r for r in studies if r["id"] in roles]
    if page=="Study overview":
        cols=st.columns(2)
        cols[0].metric("Assigned studies",len(clinical))
        cols[1].metric("Visible studies",len(studies))
        display([{"Study":r["title"],"Key":r["study_key"],"Role":ROLE_LABELS.get(roles.get(r["id"]),"Administration only")} for r in studies])
        if not studies: st.info("Ask the administrator for study access, or create a study if authorized.")
        return

    if page=="Create study":
        st.markdown("### Create study and variable dictionary")
        template=st.selectbox("Protocol template",[*TEMPLATES,"custom"],format_func=lambda k:TEMPLATES[k].title if k in TEMPLATES else "Custom JSON variable dictionary")
        selected=TEMPLATES.get(template)
        with st.form("cloud_create"):
            key=st.text_input("Unique study key",value=template if selected else "")
            title=st.text_input("Study title",value=selected.title if selected else "")
            desc=st.text_area("Study description",value=selected.description if selected else "")
            if selected:
                fields_json=json.dumps([asdict(f) for f in selected.fields],indent=2)
                st.caption("Built-in template fields are immutable for this release.")
            else:
                fields_json=st.text_area("Variable dictionary JSON array",value=json.dumps([{"key":"Age","label":"Age (years)","kind":"integer","required":True,"minimum":18,"maximum":90,"options":[],"group":"Demographics"}],indent=2))
            agree=st.checkbox("This study contains only synthetic research data.")
            submit=st.form_submit_button("Create central study")
        if submit:
            try:
                if not agree: raise ValidationError("Confirm the synthetic-only study.")
                raw=json.loads(fields_json)
                schema=Study(key.strip().lower(),title.strip(),desc,tuple(Field(**{**f,"options":tuple(f.get("options",[]))}) for f in raw))
                rpc("emc_create_study",p_key=schema.key,p_title=schema.title,p_description=schema.description,p_fields=[asdict(f) for f in schema.fields])
                flash("Study created; you are assigned as investigator.")
            except (CloudError,ValidationError,ValueError,TypeError,KeyError,AttributeError) as exc:
                st.error(str(exc) if isinstance(exc,(CloudError,ValidationError)) else "Invalid variable dictionary.")
        return

    if page=="Administration":
        st.markdown("### Approved accounts")
        st.caption("Create or invite accounts in Supabase Auth first. Administrators then approve confirmed Auth user IDs; no passwords are entered here.")
        try:
            directory=list_rows("emc_accounts",order="user_id.asc",primary_key=("user_id",))
        except CloudError as exc:
            st.error(str(exc)); return
        display([{k:a[k] for k in ("user_id","display_name","enabled","is_admin","can_create_studies","clinician_verified")} for a in directory])
        with st.form("cloud_account"):
            uid=st.text_input("Confirmed Auth user UUID")
            name=st.text_input("Account display name")
            active=st.checkbox("Account enabled",value=True)
            admin=st.checkbox("Administrator")
            create=st.checkbox("Investigator: may create studies")
            clinician=st.checkbox("Clinician credential verified by administrator")
            submit=st.form_submit_button("Approve or update account")
        if submit:
            try:
                rpc("emc_set_account",p_user=str(UUID(uid)),p_name=name,p_enabled=active,
                    p_admin=admin,p_create=create,p_clinician=clinician)
                flash("Account authorization updated.")
            except (CloudError,ValueError) as exc: st.error(str(exc))
        if studies and directory:
            st.markdown("### Assign study access")
            sid=st.selectbox("Study",list(study_by_id),format_func=lambda k:study_by_id[k]["title"])
            members=list_rows("emc_study_members",filters={"study_id":sid},order="user_id.asc",primary_key=("study_id","user_id"))
            names={a["user_id"]:a["display_name"] for a in directory}
            display([{**m,"display_name":names.get(m["user_id"],"")} for m in members])
            users=[a["user_id"] for a in directory if a["user_id"]!=session.user_id]
            if users:
                with st.form("cloud_membership"):
                    person=st.selectbox("Approved user",users,format_func=lambda k:names.get(k,k))
                    role=st.selectbox("Study role",["investigator","data_entry","reviewer","revoke"],format_func=lambda k:ROLE_LABELS.get(k,"Revoke access"))
                    submit=st.form_submit_button("Save study permission")
                if submit:
                    try:
                        rpc("emc_set_member",p_study=sid,p_user=person,p_role=None if role=="revoke" else role)
                        flash("Study access updated.")
                    except CloudError as exc: st.error(str(exc))
        return

    if not clinical:
        st.info("No assigned clinical studies."); return
    sid=st.sidebar.selectbox("Study",list(r["id"] for r in clinical),format_func=lambda k:study_by_id[k]["title"],key="cloud_study")
    role=roles[sid]
    st.caption(f"{study_by_id[sid]['title']} · {ROLE_LABELS[role]}")
    try:
        schema_rows=list_rows("emc_schema_versions",filters={"study_id":sid},order="version.desc",primary_key=("study_id","version"))
        schemas={row["version"]:study_from_row(study_by_id[sid],row["fields"]) for row in schema_rows}
        latest=schemas[max(schemas)]
        records=list_rows("emc_records",filters={"study_id":sid},order="id.asc")
    except (CloudError,ValidationError,ValueError,KeyError,TypeError) as exc:
        st.error(str(exc)); return

    if page=="Data collection":
        if role not in EDIT_ROLES:
            st.info("Your reviewer role is read-only for record data."); return
        st.markdown("### New electronic case record")
        with st.form("cloud_new_"+sid):
            c=st.columns(2)
            subject=c[0].text_input("Synthetic subject code",placeholder="SYN-0001")
            visit=c[1].text_input("Visit code",placeholder="V1")
            values=fields_form(latest,"cloud_new_"+sid)
            confirm=st.checkbox("I confirm these are synthetic non-identifying data.")
            save=st.form_submit_button("Save central draft",type="primary")
        if save:
            try:
                if not confirm: raise ValidationError("Confirm synthetic data.")
                clean=validate(latest,values)
                rpc("emc_save_record",p_study=sid,p_record=None,p_expected=None,p_subject=subject.strip(),p_visit=visit.strip(),p_values=clean)
                flash("Central draft saved.")
            except (CloudError,ValidationError) as exc: st.error(str(exc))
        return

    if page=="Records & review":
        c=st.columns(2)
        status=c[0].selectbox("Status",["All","draft","submitted","reviewed","returned"])
        search=c[1].text_input("Subject/visit filter").strip().upper()
        selected=[r for r in records if (status=="All" or r["status"]==status) and (not search or search in r["subject_code"] or search in r["visit_code"])]
        st.caption(f"{len(selected)} of {len(records)} records")
        display([{**{k:r[k] for k in ("subject_code","visit_code","status","revision","updated_at")},**{k:v for k,v in r["values_json"].items() if k.lower()!="notes"}} for r in selected])
        if not selected: return
        by_id={r["id"]:r for r in selected}
        rid=st.selectbox("Record",list(by_id),format_func=lambda k:by_id[k]["subject_code"]+" · "+by_id[k]["visit_code"])
        r=by_id[rid]
        schema=schemas[r["schema_version"]]
        st.json(r["values_json"],expanded=False)
        key=rid+"_"+str(r["revision"])
        if r["status"] in ("draft","returned") and role in EDIT_ROLES:
            with st.expander("Edit draft"):
                with st.form("cloud_edit_"+key):
                    values=fields_form(schema,"cloud_edit_"+key,r["values_json"])
                    save=st.form_submit_button("Save revision")
                if save:
                    try:
                        rpc("emc_save_record",p_study=sid,p_record=rid,p_expected=r["revision"],p_subject=r["subject_code"],p_visit=r["visit_code"],p_values=validate(schema,values))
                        flash("New revision saved.")
                    except (CloudError,ValidationError) as exc: st.error(str(exc))
            if st.button("Submit for independent clinician review",key="submit_"+key):
                try:
                    rpc("emc_submit_record",p_study=sid,p_record=rid,p_expected=r["revision"])
                    flash("Submitted for clinician review.")
                except CloudError as exc: st.error(str(exc))
        if r["status"]=="submitted" and role=="reviewer" and account["clinician_verified"]:
            if session.user_id in (r["created_by"],r["data_edited_by"],r["updated_by"]):
                st.info("Independent reviewer required; you cannot review this record.")
            else:
                with st.form("cloud_review_"+key):
                    decision=st.radio("Decision",["approve","return"],format_func=lambda k:"Approve record" if k=="approve" else "Return for correction")
                    note=st.text_area("Review note (required for return)",max_chars=1000)
                    attested=st.checkbox("I independently checked this synthetic record and attest to the selected decision.")
                    review=st.form_submit_button("Record clinician decision")
                if review:
                    try:
                        if not attested: raise ValidationError("Confirm clinician review.")
                        rpc("emc_review_record",p_study=sid,p_record=rid,p_expected=r["revision"],p_decision=decision,p_note=note)
                        flash("Clinician decision stored with your authenticated user identity.")
                    except (CloudError,ValidationError) as exc: st.error(str(exc))
        if r["status"]=="reviewed" and role=="investigator":
            with st.form("cloud_reopen_"+key):
                why=st.text_area("Correction reason",max_chars=500)
                reopen=st.form_submit_button("Reopen as a new revision")
            if reopen:
                try:
                    rpc("emc_reopen_record",p_study=sid,p_record=rid,p_expected=r["revision"],p_reason=why)
                    flash("Record reopened; published versions remain unchanged.")
                except CloudError as exc: st.error(str(exc))
        if role in ("investigator","reviewer"):
            with st.expander("Immutable record history"):
                try:
                    history=list_rows("emc_record_versions",filters={"study_id":sid,"record_id":rid},order="revision.desc",primary_key=("record_id","revision"))
                    display([{k:h[k] for k in ("revision","action","status","actor_id","recorded_at")} for h in history])
                    if history: st.json(history,expanded=False)
                except CloudError as exc: st.error(str(exc))
        try:
            reviews=list_rows("emc_reviews",filters={"study_id":sid,"record_id":rid},order="revision.desc")
            if reviews: st.markdown("#### Review decisions"); display(reviews)
        except CloudError as exc: st.error(str(exc))
        return

    if page=="Research analytics":
        st.markdown("### Current central study quality")
        selected=[r["values_json"] for r in records]
        c=st.columns(3)
        c[0].metric("Records",len(records))
        c[1].metric("Submitted",sum(r["status"]=="submitted" for r in records))
        c[2].metric("Clinician-reviewed",sum(r["status"]=="reviewed" for r in records))
        display(quality(latest,selected))
        summary=binary_summary(latest,selected)
        if summary: display(summary)
        st.caption("This view is current operational data, not a frozen research release.")
        return

    if page=="Released datasets":
        if role not in ("investigator","reviewer"):
            st.info("Only assigned investigators and reviewers may access dataset releases."); return
        st.markdown("### Version-controlled dataset releases")
        if role=="investigator":
            with st.form("cloud_release_"+sid):
                label=st.text_input("Release label",placeholder="Synthetic study v1")
                confirm=st.checkbox("Publish current clinician-reviewed synthetic records only.")
                publish=st.form_submit_button("Publish immutable version")
            if publish:
                try:
                    if not confirm: raise ValidationError("Confirm publication.")
                    rpc("emc_publish_dataset",p_study=sid,p_label=label)
                    flash("Immutable release published.")
                except (CloudError,ValidationError) as exc: st.error(str(exc))
        try:
            releases=list_rows("emc_dataset_versions",filters={"study_id":sid},order="version.desc")
        except CloudError as exc:
            st.error(str(exc)); return
        display([{k:d[k] for k in ("version","label","record_count","created_at","content_sha256")} for d in releases])
        if not releases: return
        by_id={d["id"]:d for d in releases}
        did=st.selectbox("Release",list(by_id),format_func=lambda k:f"v{by_id[k]['version']} · {by_id[k]['label']}")
        export_key=(session.user_id,sid,did)
        cached=st.session_state.get("cloud_export")
        if cached and cached["key"]!=export_key:
            st.session_state.pop("cloud_export",None)
        if st.button("Prepare verified export"):
            try:
                result=rpc("emc_dataset_export",p_study=sid,p_dataset=did)
                if not isinstance(result,dict) or len(result.get("records",[]))!=result.get("record_count"):
                    raise CloudError("Incomplete export.")
                st.session_state.cloud_export={"key":export_key,"data":result}
            except CloudError as exc:
                st.session_state.pop("cloud_export",None); st.error(str(exc))
        cached=st.session_state.get("cloud_export")
        if cached and cached["key"]==export_key:
            data=cached["data"]
            fields=list(dict.fromkeys(f["key"] for r in data["records"] for f in r["fields"]))
            flattened=[{**r["values"],**{k:r[k] for k in ("record_id","revision","subject_code","visit_code","schema_version")}} for r in data["records"]]
            cols=["record_id","revision","subject_code","visit_code","schema_version",*fields]
            st.download_button("Download frozen JSON",json.dumps(data,indent=2,ensure_ascii=False),f"research-v{data['version']}.json","application/json")
            st.download_button("Download frozen CSV",csv_bytes(flattened,cols),f"research-v{data['version']}.csv","text/csv")
            st.caption("The server verified the release checksum and recorded export preparation in the audit trail.")
        return

    if page=="Audit history":
        if role not in ("investigator","reviewer"):
            st.info("Audit history is restricted to investigators and reviewers."); return
        try:
            audit=list_rows("emc_audit",filters={"study_id":sid},order="event_at.desc,id.desc")
            display(audit)
        except CloudError as exc: st.error(str(exc))
