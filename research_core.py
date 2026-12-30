"""Research-only data model, validation and export helpers (no external I/O)."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import re
from copy import deepcopy
from dataclasses import dataclass, asdict
from datetime import datetime, timezone, date
from typing import Any
from uuid import uuid4

UNKNOWN = ("Unknown", "Not tested")
FIELD_TYPES = ("integer", "number", "category", "binary", "date", "text")
META = ("record_id", "subject_code", "visit_code", "status", "revision",
        "created_at", "updated_at", "reviewed_at")
KEY = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")
CODE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,47}$")
IDENTIFIER = re.compile(r"(^|_)(name|phone|mobile|email|address|aadhaar|abha|mrn|uhid|dob|passport)(_|$)", re.I)

class ValidationError(ValueError):
    pass

@dataclass(frozen=True)
class Field:
    key: str
    label: str
    kind: str
    required: bool = True
    options: tuple[str, ...] = ()
    minimum: float | None = None
    maximum: float | None = None
    group: str = "Study variables"

    def __post_init__(self):
        if not KEY.fullmatch(self.key) or self.key.lower() in {x.lower() for x in META} or IDENTIFIER.search(self.key):
            raise ValidationError("Use a non-identifying variable key, e.g. systolic_bp.")
        if not self.label.strip() or len(self.label) > 100 or self.kind not in FIELD_TYPES:
            raise ValidationError("Invalid field label or type.")
        if self.kind == "category" and (not self.options or len(self.options) != len(set(self.options))
                or any(not x.strip() or x in UNKNOWN for x in self.options)):
            raise ValidationError("Supply unique, non-empty category options; unknown states are reserved.")
        if self.kind in ("integer", "number"):
            if any(x is not None and not math.isfinite(x) for x in (self.minimum, self.maximum)):
                raise ValidationError("Numeric limits must be finite.")
            if self.minimum is not None and self.maximum is not None and self.minimum > self.maximum:
                raise ValidationError("Minimum cannot exceed maximum.")

@dataclass(frozen=True)
class Study:
    key: str
    title: str
    description: str
    fields: tuple[Field, ...]

    def __post_init__(self):
        if not KEY.fullmatch(self.key) or not self.title.strip() or not self.fields:
            raise ValidationError("Study needs a valid key, title and at least one variable.")
        if len({f.key.lower() for f in self.fields}) != len(self.fields):
            raise ValidationError("Variable keys must be unique.")

def F(key, label, kind, required=True, options=(), minimum=None, maximum=None, group="Study variables"):
    return Field(key, label, kind, required, tuple(options), minimum, maximum, group)

AMR = Study("amr", "Antimicrobial resistance", "Bloodstream infection and resistance registry.", (
    F("Age","Age (years)","integer", minimum=18, maximum=90, group="Demographics"),
    F("Gender","Gender","category", options=("Male","Female"), group="Demographics"),
    F("Species","Organism","category", options=("E. coli","Klebsiella spp.","Proteus spp.","Pseudomonas spp.","Acinetobacter spp."), group="Microbiology"),
    F("Rectal_CPE_Pos","Rectal CPE positive","binary",group="Microbiology"),
    F("Setting","Care setting","category",options=("ICU","Internal Medicine"),group="Clinical context"),
    F("Acquisition","Acquisition","category",options=("Community","Hospital"),group="Clinical context"),
    F("BSI_Source","BSI source","category",options=("Primary","Lung","Abdomen","UTI"),group="Clinical context"),
    *(F(k,k,"binary",group="Comorbidities") for k in ("CHF","CKD","Tumor","Diabetes","Immunosuppressed")),
    *(F(k,l,"binary",group="Resistance outcomes") for k,l in (
        ("CR","Carbapenem resistance"),("BLBLI_R","BL/BLI resistance"),("FQR","Fluoroquinolone resistance"),("GC3_R","Third-generation cephalosporin resistance"))),
    F("Notes","Non-identifying synthetic notes","text",False,group="Notes"),
))
HF = Study("heart_failure", "Heart failure registry", "Illustrative template; adapt to an approved study protocol.", (
    F("Age","Age (years)","integer",minimum=18,maximum=110,group="Demographics"),
    F("Sex","Sex","category",options=("Female","Male","Other"),group="Demographics"),
    F("LVEF","LVEF (%)","number",minimum=0,maximum=100,group="Measurements"),
    F("NYHA","NYHA functional class","category",options=("I","II","III","IV"),group="Clinical context"),
    F("Diabetes","Diabetes","binary",group="Comorbidities"),
    F("HF_admission","HF admission during observation","binary",group="Outcomes"),
))
HTN = Study("hypertension", "Hypertension registry", "Illustrative template; adapt to an approved study protocol.", (
    F("Age","Age (years)","integer",minimum=18,maximum=110,group="Demographics"),
    F("Office_SBP","Office systolic BP (mmHg)","integer",minimum=40,maximum=300,group="Measurements"),
    F("Office_DBP","Office diastolic BP (mmHg)","integer",minimum=20,maximum=200,group="Measurements"),
    F("HBPM_SBP","Home systolic BP (mmHg)","number",False,minimum=40,maximum=300,group="Measurements"),
    F("HBPM_DBP","Home diastolic BP (mmHg)","number",False,minimum=20,maximum=200,group="Measurements"),
    F("Treated","On antihypertensive treatment","binary",group="Clinical context"),
))
TEMPLATES = {s.key:s for s in (AMR, HF, HTN)}

def utcnow():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

def normalize(field: Field, value: Any):
    if value is None or (isinstance(value,str) and not value.strip()):
        if field.required:
            raise ValidationError(f"{field.label}: enter a value or explicit unknown status.")
        return None
    if isinstance(value,str):
        value = value.strip()
        if value in UNKNOWN:
            return value
    if field.kind == "binary":
        if value is True or value == 1 or value == "1":
            return 1
        if value is False or value == 0 or value == "0":
            return 0
        raise ValidationError(f"{field.label}: use 0, 1, Unknown or Not tested.")
    if field.kind == "category":
        if value not in field.options:
            raise ValidationError(f"{field.label}: invalid category.")
        return value
    if field.kind in ("number","integer"):
        try:
            if isinstance(value,bool): raise ValueError()
            n = float(value)
            if not math.isfinite(n) or (field.kind=="integer" and not n.is_integer()): raise ValueError()
        except (ValueError, TypeError, OverflowError):
            raise ValidationError(f"{field.label}: invalid numeric value.") from None
        if (field.minimum is not None and n < field.minimum) or (field.maximum is not None and n > field.maximum):
            raise ValidationError(f"{field.label}: outside configured bounds.")
        return int(n) if field.kind=="integer" else n
    if field.kind == "date":
        try:
            return date.fromisoformat(str(value)).isoformat()
        except ValueError:
            raise ValidationError(f"{field.label}: use YYYY-MM-DD.") from None
    if not isinstance(value,str) or len(value)>1000:
        raise ValidationError(f"{field.label}: enter no more than 1,000 characters.")
    return value

def validate(study: Study, values: dict):
    extra = set(values) - {f.key for f in study.fields}
    if extra:
        raise ValidationError("Unrecognized variables: " + ", ".join(sorted(extra)))
    clean = {}
    errors = []
    for f in study.fields:
        try: clean[f.key] = normalize(f, values.get(f.key))
        except ValidationError as e: errors.append(str(e))
    if study.key=="hypertension":
        for a,b in (("Office_SBP","Office_DBP"),("HBPM_SBP","HBPM_DBP")):
            if isinstance(clean.get(a),(int,float)) and isinstance(clean.get(b),(int,float)) and clean[a] <= clean[b]:
                errors.append("Systolic BP must exceed diastolic BP; verify the values.")
    if errors: raise ValidationError("\n".join(errors))
    return clean

def check_code(value, label):
    if not isinstance(value,str) or not CODE.fullmatch(value.strip()):
        raise ValidationError(f"{label}: use 1–48 letters, numbers, hyphens or underscores.")
    return value.strip().upper()

def is_missing(value):
    return value is None or (isinstance(value,str) and (not value.strip() or value in UNKNOWN))

class Store:
    """Session-local synthetic store; no shared state, no real patient records."""
    def __init__(self):
        self.studies = dict(TEMPLATES)
        self.records = {k: [] for k in self.studies}
        self.audit = []

    def add_study(self, study):
        if study.key in self.studies:
            raise ValidationError("Study key already exists.")
        self.studies[study.key]=study
        self.records[study.key]=[]
        self.log(study.key,"study_created","")

    def log(self, key, action, record_id, revision=None):
        self.audit.append({"timestamp":utcnow(),"study":key,"action":action,"record_id":record_id,"revision":revision,"actor":"demo-session"})

    def add(self, key, subject, visit, values):
        subject=check_code(subject,"Subject code")
        visit=check_code(visit,"Visit code")
        values=validate(self.studies[key],values)
        if any(r["subject_code"]==subject and r["visit_code"]==visit for r in self.records[key]):
            raise ValidationError("A record with this subject and visit already exists. Edit the existing record.")
        now=utcnow()
        r={**values,"record_id":str(uuid4()),"subject_code":subject,"visit_code":visit,
           "status":"Draft","revision":1,"created_at":now,"updated_at":now,"reviewed_at":None}
        self.records[key].append(r)
        self.log(key,"created",r["record_id"],1)
        return deepcopy(r)

    def _find(self,key,rid):
        return next((r for r in self.records[key] if r["record_id"]==rid),None)

    def update(self,key,rid,expected_revision,values):
        r=self._find(key,rid)
        if not r or r["revision"]!=expected_revision:
            raise ValidationError("Record changed or was not found. Refresh before editing.")
        clean=validate(self.studies[key],values)
        r.update(clean)
        r.update(status="Draft",revision=r["revision"]+1,updated_at=utcnow(),reviewed_at=None)
        self.log(key,"updated",rid,r["revision"])
        return deepcopy(r)

    def review(self,key,rid,expected_revision):
        r=self._find(key,rid)
        if not r or r["revision"]!=expected_revision:
            raise ValidationError("Record changed or was not found. Refresh before reviewing.")
        validate(self.studies[key],{f.key:r.get(f.key) for f in self.studies[key].fields})
        if r["status"] == "Reviewed":
            raise ValidationError("Record is already reviewed.")
        r.update(status="Reviewed",revision=r["revision"]+1,updated_at=utcnow(),reviewed_at=utcnow())
        self.log(key,"reviewed_demo",rid,r["revision"])
        return deepcopy(r)

    def bulk_import(self,key,raw):
        """All-or-nothing import; no unknown, identifier or metadata columns."""
        if len(raw.encode("utf-8"))>2_000_000:
            raise ValidationError("Import limit is 2 MB.")
        reader=csv.DictReader(io.StringIO(raw.lstrip("\ufeff")))
        expected={"subject_code","visit_code",*(f.key for f in self.studies[key].fields)}
        headers=reader.fieldnames or []
        if len(headers)!=len(set(headers)) or not {"subject_code","visit_code"}<=set(headers) or set(headers)-expected:
            raise ValidationError("Invalid CSV header: use the study import template.")
        snapshot=deepcopy(self.records[key]); audit_len=len(self.audit)
        count=0
        try:
            for line,row in enumerate(reader,2):
                if line>2001: raise ValidationError("Maximum 2,000 rows per import.")
                if None in row or any(v is None for v in row.values()):
                    raise ValidationError(f"Row {line}: wrong number of columns.")
                try:
                    self.add(key,row.pop("subject_code"),row.pop("visit_code"),row)
                except ValidationError as e:
                    raise ValidationError(f"Row {line}: {e}") from None
                count+=1
        except Exception:
            self.records[key]=snapshot
            del self.audit[audit_len:]
            raise
        if not count: raise ValidationError("CSV contains no data rows.")
        return count

def synthetic_values(study,i):
    values={}
    for j,f in enumerate(study.fields):
        if f.kind=="binary": values[f.key]=(i//(j%4+1)+j)%2
        elif f.kind=="category": values[f.key]=f.options[(i+j)%len(f.options)]
        elif f.kind in ("integer","number"):
            low=f.minimum if f.minimum is not None else 1
            high=f.maximum if f.maximum is not None else low+100
            n=low+(high-low)*((i*7+j*3)%101)/100
            values[f.key]=round(n) if f.kind=="integer" else round(n,1)
        elif f.kind=="date": values[f.key]="2026-01-01"
        else: values[f.key]=None
    if study.key=="hypertension":
        values.update(Office_SBP=110+i%61,Office_DBP=65+i%26,HBPM_SBP=105+i%51,HBPM_DBP=60+i%26)
    return values

def seed(store,key,n=125):
    if store.records[key]: raise ValidationError("Seed is available only for an empty study.")
    for i in range(n):
        r=store.add(key,f"SYN-{i+1:04}","V1",synthetic_values(store.studies[key],i))
        if i%5: store.review(key,r["record_id"],r["revision"])
    return n

def quality(study,records):
    n=len(records)
    out=[]
    for f in study.fields:
        missing=sum(is_missing(r.get(f.key)) for r in records)
        invalid=0
        for r in records:
            v=r.get(f.key)
            if is_missing(v): continue
            try: normalize(f,v)
            except ValidationError: invalid+=1
        out.append({"Variable":f.key,"Present":n-missing,"Missing / unknown":missing,
                    "Invalid":invalid,"Completeness (%)":round(100*(n-missing)/n,1) if n else 0})
    return out

def binary_summary(study,records):
    out=[]
    for f in study.fields:
        if f.kind!="binary": continue
        counts={0:0,1:0}
        for r in records:
            try: v=normalize(f,r.get(f.key))
            except ValidationError: continue
            if v in counts: counts[v]+=1
        known=counts[0]+counts[1]
        out.append({"Variable":f.key,"Positive":counts[1],"Negative":counts[0],
                    "Unknown / missing / invalid":len(records)-known,
                    "Positive (%) of known":round(100*counts[1]/known,1) if known else None})
    return out

def safe_cell(value):
    if isinstance(value,str) and value.lstrip().startswith(("=","+","-","@","\t","\r")):
        return "'"+value
    if isinstance(value,str) and value.startswith(("\t","\r","\n")): return "'"+value
    return value

def csv_bytes(rows,cols):
    out=io.StringIO(newline="")
    w=csv.DictWriter(out,fieldnames=cols,extrasaction="ignore")
    w.writeheader()
    for row in rows: w.writerow({k:safe_cell(row.get(k)) for k in cols})
    return out.getvalue().encode("utf-8")

def export_data(study,records,include_text=False):
    cols=[*META,*(f.key for f in study.fields if include_text or f.kind!="text")]
    rows=[{k:r.get(k) for k in cols} for r in records]
    canonical=json.dumps(rows,sort_keys=True,ensure_ascii=False,allow_nan=False).encode()
    manifest={"study":study.key,"schema_version":1,"record_count":len(rows),
              "reviewed_count":sum(r["status"]=="Reviewed" for r in rows),"exported_at":utcnow(),
              "data_sha256":hashlib.sha256(canonical).hexdigest(),"synthetic_only":True,
              "variables":[asdict(f) for f in study.fields if f.key in cols]}
    return csv_bytes(rows,cols),json.dumps({"manifest":manifest,"records":rows},ensure_ascii=False,indent=2,allow_nan=False).encode(),manifest

def import_template(study):
    return csv_bytes([],["subject_code","visit_code",*(f.key for f in study.fields)])
