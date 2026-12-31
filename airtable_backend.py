"""Airtable staging adapter; all network activity is explicit and injectable."""
from __future__ import annotations
import json
import time
from urllib.request import Request, urlopen
from urllib.parse import quote, urlencode
from urllib.error import HTTPError, URLError
from datetime import date

class AirtableError(RuntimeError):
    pass

def transport(method,url,headers,payload,timeout):
    body=json.dumps(payload).encode() if payload is not None else None
    try:
        with urlopen(Request(url,data=body,headers=headers,method=method),timeout=timeout) as response:
            return response.status,json.loads(response.read())
    except HTTPError as exc:
        return exc.code,{}
    except (URLError,TimeoutError,OSError,ValueError) as exc:
        raise AirtableError("Network failure or invalid response. Check connectivity.") from None

class Airtable:
    def __init__(self,base,table,token,send=transport,sleep=time.sleep):
        if not base.startswith("app") or not table.strip() or not token.startswith("pat") or len(token)<10:
            raise AirtableError("Configure a staging base, table and personal access token.")
        self.url="https://api.airtable.com/v0/"+quote(base,safe="")+"/"+quote(table,safe="")
        self.headers={"Authorization":"Bearer "+token,"Content-Type":"application/json"}
        self.send=send; self.sleep=sleep

    def _call(self,method,path="",params=None,payload=None):
        url=self.url+path+("?" + urlencode(params) if params else "")
        # GET retries are safe. Never retry a POST/PATCH/DELETE automatically.
        attempts=3 if method=="GET" else 1
        for i in range(attempts):
            status,body=self.send(method,url,self.headers,payload,15)
            if 200<=status<300:
                if not isinstance(body,dict): raise AirtableError("Unexpected Airtable response.")
                return body
            if method=="GET" and status in (429,500,502,503,504) and i<attempts-1:
                self.sleep(1 if status!=429 else 30)
                continue
            messages={401:"Authentication failed. Check the token.",403:"Access denied. Check staging-base permissions.",
                      404:"Staging base or table was not found.",422:"Schema or field validation failed.",
                      429:"Rate limited. Wait before retrying; the result is not an empty database."}
            raise AirtableError(messages.get(status,f"Airtable request failed ({status})."))

    def list_records(self):
        output=[]; offset=None; seen_offsets=set()
        while True:
            body=self._call("GET", params={"offset":offset} if offset else None)
            rows=body.get("records")
            if not isinstance(rows,list): raise AirtableError("Unexpected list response.")
            for record in rows:
                if not isinstance(record,dict) or not isinstance(record.get("fields"),dict) or not record.get("id"):
                    raise AirtableError("Malformed record in Airtable response.")
                output.append({**record["fields"],"airtable_id":record["id"]})
            offset=body.get("offset")
            if not offset: return output
            if offset in seen_offsets or len(seen_offsets)>=1000: raise AirtableError("Pagination did not complete; export blocked.")
            seen_offsets.add(offset)

    def create(self,fields):
        body=self._call("POST",payload={"records":[{"fields":fields}]})
        try: return body["records"][0]["id"]
        except (KeyError,IndexError,TypeError):
            raise AirtableError("Write outcome uncertain. Refresh staging records before attempting again.") from None

    def update(self,record_id,fields):
        return self._call("PATCH",payload={"records":[{"id":record_id,"fields":fields}]})

    def delete(self,record_id):
        return self._call("DELETE","/"+quote(record_id,safe=""))

def legacy_fields(study,values):
    """Encode only the original AMR schema; unknown binaries remain absent."""
    from research_core import validate, is_missing
    if study.key!="amr": raise AirtableError("The legacy staging table supports AMR only.")
    clean=validate(study,values)
    fields={}
    for f in study.fields:
        v=clean[f.key]
        if is_missing(v): continue
        fields[f.key]=str(v) if f.kind=="binary" else v
    fields["Created_At"]=date.today().isoformat()
    return fields
