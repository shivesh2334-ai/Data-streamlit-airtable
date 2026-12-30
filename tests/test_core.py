import csv, io, json, unittest
from unittest.mock import Mock
from urllib.parse import urlparse, parse_qs
from research_core import *
from airtable_backend import Airtable, AirtableError, legacy_fields
from ml_lab import run_baseline

class CoreTests(unittest.TestCase):
    def setUp(self): self.store=Store()
    def test_125_records(self):
        seed(self.store,"amr")
        records=self.store.records["amr"]
        self.assertEqual(len(records),125)
        self.assertEqual(sum(r["status"]=="Reviewed" for r in records),100)
        csv_data,json_data,manifest=export_data(AMR,records)
        self.assertEqual(len(list(csv.DictReader(io.StringIO(csv_data.decode())))),125)
        self.assertEqual(len(json.loads(json_data)["records"]),125)
        self.assertEqual(manifest["record_count"],125)
        self.assertTrue(manifest["synthetic_only"])

    def test_missing_defaults_rejected(self):
        with self.assertRaises(ValidationError): self.store.add("amr","SYN-1","V1",{})
    def test_unknown_not_negative(self):
        v=synthetic_values(AMR,1); v["CR"]="Not tested"
        self.store.add("amr","SYN-1","V1",v)
        result=next(x for x in binary_summary(AMR,self.store.records["amr"]) if x["Variable"]=="CR")
        self.assertEqual(result["Unknown / missing / invalid"],1)
        self.assertEqual(result["Negative"],0)
        self.assertIsNone(result["Positive (%) of known"])
    def test_numeric_and_string_binary(self):
        rows=[{"CR":0},{"CR":1},{"CR":"1"},{"CR":"0"},{"CR":"Unknown"},{"CR":"invalid"}]
        result=next(x for x in binary_summary(AMR,rows) if x["Variable"]=="CR")
        self.assertEqual((result["Positive"],result["Negative"],result["Unknown / missing / invalid"]),(2,2,2))
        self.assertEqual(result["Positive (%) of known"],50)
    def test_duplicate_case_insensitive(self):
        v=synthetic_values(AMR,1)
        self.store.add("amr","SYN-1","V1",v)
        with self.assertRaises(ValidationError): self.store.add("amr","syn-1","v1",v)
    def test_same_subject_multiple_visits(self):
        for k in ("V1","V2"): self.store.add("amr","SYN-1",k,synthetic_values(AMR,1))
        self.assertEqual(len(self.store.records["amr"]),2)
    def test_review_and_revision(self):
        v=synthetic_values(AMR,1); r=self.store.add("amr","SYN-1","V1",v)
        reviewed=self.store.review("amr",r["record_id"],1)
        self.assertEqual((reviewed["status"],reviewed["revision"]),("Reviewed",2))
        revised=self.store.update("amr",r["record_id"],2,v)
        self.assertEqual((revised["status"],revised["revision"]),("Draft",3))
        self.assertIsNone(revised["reviewed_at"])
        self.assertEqual(len(self.store.audit),3)
        with self.assertRaises(ValidationError): self.store.update("amr",r["record_id"],1,v)
    def test_custom_study(self):
        s=Study("fluid","Fluid study","Synthetic", (Field("fluid_ml","Fluid (mL)","number",minimum=0,maximum=1000),))
        self.store.add_study(s)
        r=self.store.add("fluid","SYN-1","V1",{"fluid_ml":"100.5"})
        self.assertEqual(r["fluid_ml"],100.5)
        self.assertEqual(self.store.records["amr"],[])
    def test_invalid_ranges(self):
        v=synthetic_values(AMR,1); v["Age"]=91
        with self.assertRaises(ValidationError): validate(AMR,v)
        v["Age"]=float("nan")
        with self.assertRaises(ValidationError): validate(AMR,v)
    def test_bp_consistency(self):
        v=synthetic_values(HTN,1);v["Office_SBP"]=80;v["Office_DBP"]=90
        with self.assertRaises(ValidationError): validate(HTN,v)
    def test_import_atomic(self):
        v=synthetic_values(AMR,1)
        cols=["subject_code","visit_code",*(f.key for f in AMR.fields)]
        data=csv_bytes([{"subject_code":"SYN-1","visit_code":"V1",**v},{"subject_code":"SYN-1","visit_code":"V1",**v}],cols)
        with self.assertRaises(ValidationError): self.store.bulk_import("amr",data.decode())
        self.assertFalse(self.store.records["amr"])
        self.assertFalse(self.store.audit)
    def test_valid_import(self):
        v=synthetic_values(AMR,1)
        cols=["subject_code","visit_code",*(f.key for f in AMR.fields)]
        data=csv_bytes([{"subject_code":"SYN-1","visit_code":"V1",**v}],cols)
        self.assertEqual(self.store.bulk_import("amr",data.decode()),1)
        self.assertEqual(self.store.records["amr"][0]["CR"],v["CR"])
    def test_reject_identifiers(self):
        with self.assertRaises(ValidationError): Field("patient_name","Name","text")
        with self.assertRaises(ValidationError): self.store.bulk_import("amr","subject_code,visit_code,phone\nSYN-1,V1,000")
    def test_export_safety(self):
        v=synthetic_values(AMR,1);v["Notes"]=" =1+1"
        self.store.add("amr","SYN-1","V1",v)
        csv_data,_,_=export_data(AMR,self.store.records["amr"],True)
        self.assertEqual(next(csv.DictReader(io.StringIO(csv_data.decode())))["Notes"],"'=1+1")
        csv_data,_,_=export_data(AMR,self.store.records["amr"])
        self.assertNotIn("Notes",csv_data.decode().splitlines()[0])
    def test_quality(self):
        v=synthetic_values(AMR,1);v["CR"]="Unknown"
        self.store.add("amr","SYN-1","V1",v)
        row=next(x for x in quality(AMR,self.store.records["amr"]) if x["Variable"]=="CR")
        self.assertEqual(row["Completeness (%)"],0)
    def test_ml_grouped_split(self):
        seed(self.store,"amr",125)
        result=run_baseline(AMR,self.store.records["amr"],"CR",["Age","Species"])
        self.assertEqual(result["overlapping_subjects"],0)
        self.assertEqual(result["train_rows"]+result["test_rows"],100)
        self.assertTrue(0<=result["balanced_accuracy"]<=1)
        with self.assertRaises(ValidationError): run_baseline(AMR,self.store.records["amr"],"CR",["CR"])

class AirtableTests(unittest.TestCase):
    def client(self,send): return Airtable("appSynthetic","Test Table","pat_synthetic_only",send=send,sleep=lambda _:None)
    def test_pagination_125(self):
        calls=[]
        def send(method,url,headers,payload,timeout):
            calls.append((method,url,timeout))
            off=parse_qs(urlparse(url).query).get("offset")
            start=100 if off else 0
            body={"records":[{"id":f"rec{i}","fields":{"CR":str(i%2)}} for i in range(start,min(start+100,125))]}
            if not off: body["offset"]="opaque/next"
            return 200,body
        records=self.client(send).list_records()
        self.assertEqual(len(records),125)
        self.assertEqual(len(calls),2)
        self.assertEqual(calls[0][2],15)
        self.assertIn("opaque%2Fnext",calls[1][1])
    def test_401(self):
        with self.assertRaisesRegex(AirtableError,"Authentication failed"):
            self.client(lambda *a:(401,{})).list_records()
    def test_429(self):
        send=Mock(return_value=(429,{}))
        with self.assertRaisesRegex(AirtableError,"Rate limited"): self.client(send).list_records()
        self.assertEqual(send.call_count,3)
    def test_partial_failure_no_export(self):
        send=Mock(side_effect=[(200,{"records":[{"id":"rec1","fields":{}}],"offset":"next"}),(403,{})])
        with self.assertRaisesRegex(AirtableError,"Access denied"): self.client(send).list_records()
    def test_empty_base(self):
        self.assertEqual(self.client(lambda *a:(200,{"records":[]})).list_records(),[])
    def test_repeated_offset(self):
        with self.assertRaisesRegex(AirtableError,"Pagination"):
            self.client(lambda *a:(200,{"records":[],"offset":"same"})).list_records()
    def test_no_write_retry(self):
        send=Mock(return_value=(503,{}))
        with self.assertRaises(AirtableError): self.client(send).create({"Age":65})
        self.assertEqual(send.call_count,1)
        self.assertEqual(send.call_args.args[-1],15)
    def test_create_success_and_schema(self):
        values=synthetic_values(AMR,1);values["CR"]="Unknown"
        payload=legacy_fields(AMR,values)
        self.assertNotIn("CR",payload)
        self.assertIsInstance(payload["FQR"],str)
        self.assertIn("Created_At",payload)
        send=Mock(return_value=(200,{"records":[{"id":"recSynthetic"}]}))
        self.assertEqual(self.client(send).create(payload),"recSynthetic")
    def test_update_delete(self):
        send=Mock(return_value=(200,{})); client=self.client(send)
        client.update("rec1",{"Age":60}); client.delete("rec1")
        self.assertEqual([x.args[0] for x in send.call_args_list],["PATCH","DELETE"])
        self.assertTrue(all(x.args[-1]==15 for x in send.call_args_list))
    def test_placeholder_credentials(self):
        with self.assertRaises(AirtableError): Airtable("your_base","table","key_placeholder")

if __name__=="__main__": unittest.main()
