"""Browserless Streamlit AppTest smoke tests; skipped only if Streamlit is absent."""
import unittest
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
        self.assertIn("125",[x.value for x in at.metric])
        self.assertIn("100",[x.value for x in at.metric])
    def test_all_pages(self):
        at=self.app()
        for page in ("Study builder","Data collection","Dataset manager","Quality & review","Analytics","ML laboratory","Export centre"):
            at.sidebar.radio[1].set_value(page).run()
            self.assertFalse(at.exception, page)
    def test_no_untouched_submission(self):
        at=self.app()
        at.sidebar.radio[1].set_value("Data collection").run()
        confirmed=next(x for x in at.checkbox if "confirm these data" in x.label)
        confirmed.check()
        next(x for x in at.button if x.label=="Save draft").click().run()
        self.assertFalse(at.exception)
        self.assertTrue(at.error)
        self.assertEqual(len(at.session_state["store"].records["amr"]),125)
    def test_export_page_survives_rerun(self):
        at=self.app()
        at.sidebar.radio[1].set_value("Export centre").run()
        self.assertFalse(at.exception)
        at.run()
        self.assertFalse(at.exception)
        self.assertIn("100",[x.value for x in at.metric])

if __name__=="__main__": unittest.main()
