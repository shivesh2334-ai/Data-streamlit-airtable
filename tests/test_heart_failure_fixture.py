import unittest
from collections import Counter

from heart_failure_fixture import load_heart_failure_registry
from research_core import Store, quality


class HeartFailureFixtureTests(unittest.TestCase):
    def test_uploaded_snapshot(self):
        store = Store()
        self.assertEqual(load_heart_failure_registry(store),200)
        study = store.studies["heart_failure"]
        rows = store.records["heart_failure"]
        self.assertEqual(len(study.fields),28)
        self.assertEqual(len({r["subject_code"] for r in rows}),200)
        self.assertEqual(Counter(r["HF_Phenotype"] for r in rows),
                         {"HFrEF":100,"HFmrEF":40,"HFpEF":60})
        self.assertEqual(sum(r["HF_Readmission_90d"] for r in rows),37)
        self.assertEqual(sum(r["Mortality_90d"] for r in rows),13)
        self.assertTrue(all(r["status"]=="Draft" and r["revision"]==1 for r in rows))
        self.assertTrue(all(q["Invalid"]==q["Missing / unknown"]==0 for q in quality(study,rows)))
        self.assertEqual(load_heart_failure_registry(store),200)
        self.assertEqual(len(store.records["heart_failure"]),200)
        self.assertEqual(len(store.audit),200)
