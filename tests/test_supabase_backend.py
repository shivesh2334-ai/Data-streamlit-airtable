import unittest
import time
from urllib.parse import urlparse,parse_qs
from unittest.mock import Mock
from supabase_backend import Supabase, Session, CloudError

URL="https://abcdefghijklmnopqrst.supabase.co"
KEY="sb_publishable_test"
UID="90100000-0000-4000-8000-000000000001"

def response(token="access",refresh="refresh"):
    return {"access_token":token,"refresh_token":refresh,"expires_in":3600,"user":{"id":UID}}

class SupabaseBackendTests(unittest.TestCase):
    def setUp(self):
        self.clock=Mock(return_value=1000)
        self.send=Mock(return_value=(200,response(),{}))
        self.api=Supabase(URL,KEY,send=self.send,clock=self.clock)
        self.session=self.api.login("synthetic@example.invalid","synthetic-test")
        self.send.reset_mock()
    def test_reject_service_role_and_nonofficial_url(self):
        for url,key in [(URL,"sb_secret_example"),("http://abcdefghijklmnopqrst.supabase.co",KEY),("https://evil.example.com",KEY)]:
            with self.assertRaises(CloudError): Supabase(url,key)
    def test_login_session_representation_redacted(self):
        self.assertEqual(self.session.user_id,UID)
        self.assertNotIn("refresh",repr(self.session))
    def test_rpc_auth_and_no_retry(self):
        self.send.return_value=(503,{}, {})
        with self.assertRaises(CloudError): self.api.rpc(self.session,"emc_save_record",{})
        self.assertEqual(self.send.call_count,1)
        args=self.send.call_args.args
        self.assertEqual(args[2]["Authorization"],"Bearer access")
        self.assertEqual(args[2]["apikey"],KEY)
        self.assertEqual(args[4],20)
    def test_stale_conflict(self):
        self.send.return_value=(409,{"code":"40001","message":"raw internal details"}, {})
        with self.assertRaisesRegex(CloudError,"Another device"): self.api.rpc(self.session,"emc_save_record",{})
    def test_pagination_125(self):
        def send(method,url,headers,data,timeout):
            off=int(parse_qs(urlparse(url).query)["offset"][0])
            out=[{"id":i} for i in range(off,min(off+100,125))]
            return 200,out,{"Content-Range":f"{off}-{off+len(out)-1}/125"}
        self.api.send=send
        self.assertEqual(len(self.api.list_rows(self.session,"emc_records")),125)
    def test_partial_data_rejected(self):
        self.send.side_effect=[(200,[{"id":i} for i in range(100)],{"Content-Range":"0-99/125"}),(403,{}, {})]
        with self.assertRaises(CloudError): self.api.list_rows(self.session,"emc_records")
    def test_inconsistent_pagination_rejected(self):
        self.send.side_effect=[(200,[{"id":i} for i in range(100)],{"Content-Range":"0-99/125"}),(200,[{"id":i} for i in range(100,126)],{"Content-Range":"100-125/126"})]
        with self.assertRaisesRegex(CloudError,"changed"): self.api.list_rows(self.session,"emc_records")
    def test_token_refresh_in_original_session(self):
        self.session.expires_at=1020
        self.send.side_effect=[(200,response("new_access","new_refresh"),{}),(200,[],{"Content-Range":"*/0"})]
        self.assertEqual(self.api.list_rows(self.session,"emc_records"),[])
        self.assertEqual(self.session.access_token,"new_access")
        self.assertEqual(self.send.call_args.args[2]["Authorization"],"Bearer new_access")
    def test_inactivity_expires(self):
        self.clock.return_value=2000
        with self.assertRaisesRegex(CloudError,"inactive"): self.api.list_rows(self.session,"emc_records")
        self.assertEqual(self.send.call_count,0)
    def test_unknown_endpoints_blocked(self):
        with self.assertRaises(CloudError): self.api.list_rows(self.session,"auth.users")
        with self.assertRaises(CloudError): self.api.rpc(self.session,"arbitrary_function",{})
        self.assertEqual(self.send.call_count,0)

if __name__=="__main__":unittest.main()
