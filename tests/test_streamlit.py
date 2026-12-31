"""Browserless Streamlit AppTest smoke tests; skipped only if Streamlit is absent."""
import unittest
from unittest.mock import patch
from pathlib import Path
try:
    from streamlit.testing.v1 import AppTest
except ImportError:
    AppTest=None

ENTRY=str(Path(__file__).resolve().parents[1]/"airtable_streamlit_app.py")

@unittest.skipIf(AppTest is None,"Streamlit is not installed in this environment")
class StreamlitSmoke(unittest.TestCase):
    def app(self):
        at=AppTest.from_file(ENTRY,default_timeout=30).run()
        self.assertFalse(at.exception)
        return at
    def test_default_overview(self):
        at=self.app()
        self.assertEqual(at.sidebar.selectbox[0].value,"heart_failure")
        self.assertEqual([x.value for x in at.metric],["200","200","0","200"])
        self.assertEqual(len(at.session_state["store"].studies["heart_failure"].fields),28)
        at.sidebar.selectbox[0].set_value("amr").run()
        self.assertFalse(at.exception)
        self.assertIn("125",[x.value for x in at.metric])
        self.assertIn("100",[x.value for x in at.metric])
    def test_all_pages(self):
        at=self.app()
        for page in ("Study builder","Data collection","Dataset manager","Quality & review","Analytics","ML laboratory","Export centre"):
            at.sidebar.radio[1].set_value(page).run()
            self.assertFalse(at.exception, page)
    def test_no_untouched_submission(self):
        at=self.app()
        at.sidebar.selectbox[0].set_value("amr").run()
        at.sidebar.radio[1].set_value("Data collection").run()
        confirmed=next(x for x in at.checkbox if "confirm these data" in x.label)
        confirmed.check()
        next(x for x in at.button if x.label=="Save draft").click().run()
        self.assertFalse(at.exception)
        self.assertTrue(at.error)
        self.assertEqual(len(at.session_state["store"].records["amr"]),125)
    def test_export_page_survives_rerun(self):
        at=self.app()
        at.sidebar.selectbox[0].set_value("amr").run()
        at.sidebar.radio[1].set_value("Export centre").run()
        self.assertFalse(at.exception)
        at.run()
        self.assertFalse(at.exception)
        self.assertIn("100",[x.value for x in at.metric])

    def test_heart_failure_snapshot_export(self):
        at=self.app()
        at.sidebar.radio[1].set_value("Export centre").run()
        self.assertFalse(at.exception)
        self.assertIn("0",[x.value for x in at.metric])
        next(x for x in at.radio if x.label=="Export cohort").set_value("All records (includes drafts)").run()
        self.assertFalse(at.exception)
        self.assertIn("200",[x.value for x in at.metric])

    def test_cloud_configuration_fails_closed(self):
        with patch.dict("os.environ",{"ENABLE_SUPABASE_WORKSPACE":"true","SUPABASE_URL":"","SUPABASE_PUBLISHABLE_KEY":""}):
            at=self.app()
            at.sidebar.radio[0].set_value("Supabase research workspace").run()
            self.assertFalse(at.exception)
            self.assertTrue(at.error)
    def test_cloud_login_screen(self):
        with patch.dict("os.environ",{"ENABLE_SUPABASE_WORKSPACE":"true","SUPABASE_URL":"https://abcdefghijklmnopqrst.supabase.co","SUPABASE_PUBLISHABLE_KEY":"sb_publishable_test"}):
            at=self.app()
            at.sidebar.radio[0].set_value("Supabase research workspace").run()
            self.assertFalse(at.exception)
            self.assertTrue(any(x.label=="Sign in" for x in at.button))
            self.assertFalse(any(x.label=="Save central draft" for x in at.button))

if __name__=="__main__": unittest.main()
