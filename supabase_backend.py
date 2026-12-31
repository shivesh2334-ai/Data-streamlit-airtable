"""Supabase Auth/Data API adapter. Never uses service/secret keys or global sessions."""
from __future__ import annotations
from dataclasses import dataclass, field
import json
import re
import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

TABLES = {"emc_accounts", "emc_studies", "emc_study_members", "emc_schema_versions",
          "emc_records", "emc_record_versions", "emc_reviews", "emc_dataset_versions", "emc_audit"}
RPCS = {"emc_set_account", "emc_create_study", "emc_set_member", "emc_save_record",
        "emc_submit_record", "emc_review_record", "emc_reopen_record",
        "emc_publish_dataset", "emc_dataset_export"}

class CloudError(RuntimeError):
    pass

def http(method, url, headers, data, timeout):
    body = json.dumps(data, allow_nan=False).encode() if data is not None else None
    try:
        with urlopen(Request(url, data=body, headers=headers, method=method), timeout=timeout) as response:
            raw = response.read()
            return response.status, json.loads(raw) if raw else None, dict(response.headers)
    except HTTPError as exc:
        try:
            payload = json.loads(exc.read())
        except (ValueError, OSError):
            payload = {}
        return exc.code, payload, {}
    except (URLError, TimeoutError, OSError, ValueError):
        raise CloudError("Network error or uncertain response. Refresh records before retrying a write.") from None

@dataclass(repr=False)
class Session:
    user_id: str
    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    expires_at: float
    last_activity: float

    def __repr__(self):
        return "Session(<redacted>)"

class Supabase:
    def __init__(self, url, publishable_key, send=http, clock=time.time):
        self.url = str(url).rstrip("/")
        if not re.fullmatch(r"https://[a-z0-9]{20}\.supabase\.co", self.url):
            raise CloudError("Configure the official HTTPS Supabase project URL.")
        if not re.fullmatch(r"sb_publishable_[A-Za-z0-9_-]+", str(publishable_key)):
            raise CloudError("Configure a modern Supabase publishable key; secret/service-role keys are prohibited.")
        self.key = str(publishable_key)
        self.send = send
        self.clock = clock

    def _call(self, method, path, payload=None, token=None, query=None, extra=None):
        headers = {"apikey": self.key, "Content-Type": "application/json", "Accept": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        if extra:
            headers.update(extra)
        address = self.url + path + ("?" + urlencode(query) if query else "")
        status, value, response_headers = self.send(method, address, headers, payload, 20)
        if 200 <= status < 300:
            return value, response_headers
        code = value.get("code") if isinstance(value, dict) else None
        messages = {
            "42501": "Permission denied or account/session no longer approved.",
            "22023": "Invalid study data, role or workflow state. Check the form.",
            "23505": "A record with this identifier or a study with this key already exists.",
            "23514": "Value violates database validation. Check the synthetic identifier and field constraints.",
            "23502": "A required value is missing.",
            "40001": "Another device changed this revision. Refresh before retrying.",
            "PGRST116": "Record was unavailable.",
        }
        if code in messages:
            raise CloudError(messages[code])
        if status in (401, 403):
            raise CloudError("Authentication or authorization failed. Sign in again or contact the administrator.")
        if status == 429:
            raise CloudError("Service rate limited. Wait before retrying.")
        raise CloudError(f"Request rejected ({status}). Check inputs and configuration.")

    def _parse_session(self, body, user_id=None):
        try:
            uid = str(body["user"]["id"]) if body.get("user") else str(user_id)
            if user_id and uid != user_id:
                raise ValueError()
            if not re.fullmatch(r"[0-9a-fA-F-]{36}", uid):
                raise ValueError()
            ttl = float(body["expires_in"])
            if ttl <= 0:
                raise ValueError()
            return Session(uid, str(body["access_token"]), str(body["refresh_token"]),
                           self.clock() + ttl, self.clock())
        except (KeyError, TypeError, ValueError):
            raise CloudError("Invalid Auth session response. Sign in again.") from None

    def login(self, email, password):
        body, _ = self._call("POST", "/auth/v1/token", {"email": email.strip(), "password": password},
                             query={"grant_type": "password"})
        return self._parse_session(body)

    def ensure_session(self, session):
        now = self.clock()
        if now - session.last_activity > 15 * 60:
            raise CloudError("Session inactive. Sign out and sign in again.")
        if now >= session.expires_at - 60:
            body, _ = self._call("POST", "/auth/v1/token", {"refresh_token": session.refresh_token},
                                 query={"grant_type": "refresh_token"})
            new = self._parse_session(body, session.user_id)
            session.access_token, session.refresh_token, session.expires_at = new.access_token, new.refresh_token, new.expires_at
        session.last_activity = now
        return session.access_token

    def logout(self, session):
        token = self.ensure_session(session)
        self._call("POST", "/auth/v1/logout", token=token, query={"scope": "local"})

    def list_rows(self, session, table, *, filters=None, order="id.asc", primary_key=("id",), max_rows=10000):
        if table not in TABLES:
            raise CloudError("Unsupported research table.")
        if not re.fullmatch(r"[a-z_]+\.(?:asc|desc)(?:,[a-z_]+\.(?:asc|desc))*", order):
            raise CloudError("Invalid sort.")
        query = {"select": "*", "order": order}
        if filters:
            for k, v in filters.items():
                if not re.fullmatch(r"[a-z_]+", k):
                    raise CloudError("Invalid filter.")
                query[k] = "eq." + str(v)
        page_size = 100
        rows, seen = [], set()
        expected = None
        while True:
            token = self.ensure_session(session)
            result, hdr = self._call("GET", "/rest/v1/" + table, token=token,
                query={**query, "limit": page_size, "offset": len(rows)}, extra={"Prefer": "count=exact"})
            if not isinstance(result,list):
                raise CloudError("Invalid database response.")
            content_range = next((v for k, v in hdr.items() if k.lower() == "content-range"), "")
            count = re.search(r"/(\d+)$", content_range)
            if count:
                total = int(count.group(1))
                if total > max_rows:
                    raise CloudError("Study exceeds this view limit. Use narrower filters or dataset publishing.")
                if expected is not None and total != expected:
                    raise CloudError("Records changed while loading. Refresh the view.")
                expected = total
            for item in result:
                if not isinstance(item,dict):
                    raise CloudError("Invalid row response.")
                identity = tuple(item.get(k) for k in primary_key)
                if None in identity or identity in seen:
                    raise CloudError("Duplicate or incomplete page. Refresh the view.")
                seen.add(identity)
                rows.append(item)
            if len(rows) > max_rows:
                raise CloudError("View limit exceeded; partial data will not be displayed.")
            if expected is not None and len(rows) == expected:
                return rows
            if not result or (len(result) < page_size and expected is None):
                if expected is not None and len(rows) != expected:
                    raise CloudError("Incomplete database response. Refresh the view.")
                return rows

    def rpc(self, session, function, params):
        if function not in RPCS:
            raise CloudError("Unsupported research action.")
        token = self.ensure_session(session)
        value, _ = self._call("POST", "/rest/v1/rpc/" + function, params, token=token)
        # Writes are deliberately never automatically retried.
        return value
