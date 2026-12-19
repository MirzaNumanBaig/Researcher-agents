"""Find out what the server-side firewall in front of WordPress refuses (standard library only, changes nothing).
Sends harmless requests from this machine with different User-Agents and prints status, Server header and the page title of each answer.
The POST is a no-op: objectID 999999999 does not exist and hasRedirect is false."""
import base64
import json
import os
import re
import sys
import urllib.error
import urllib.request

URL = os.environ["WP_URL"].rstrip("/")
AUTH = "Basic " + base64.b64encode(f"{os.environ['WP_USER']}:{os.environ['WP_APP_PASSWORD']}".encode()).decode()
AGENTS = {"researcher-agents": "researcher-agents", "python-urllib": None,
          "browser": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"}


def probe(label, method, path, body, ua):
    headers = {"Authorization": AUTH, "Content-Type": "application/json"}
    if ua:
        headers["User-Agent"] = ua
    req = urllib.request.Request(f"{URL}/wp-json/{path}", method=method, data=json.dumps(body).encode() if body is not None else None, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            status, text, h = r.status, r.read().decode("utf-8", "replace"), r.headers
    except urllib.error.HTTPError as e:
        status, text, h = e.code, e.read().decode("utf-8", "replace"), e.headers
    title = re.search(r"<title>(.*?)</title>", text, re.S)
    print(f"{label:34} {method:4} {path:34} -> {status}  server={h.get('server')}  {('title=' + title.group(1)) if title else text[:80]!r}")


noop = {"objectID": 999999999, "objectType": "post", "hasRedirect": False, "redirectionUrl": "/x/", "redirectionType": "301"}
for name, ua in AGENTS.items():
    probe(f"GET posts ({name})", "GET", "wp/v2/posts?per_page=1&_fields=id", None, ua)
    probe(f"POST updateMeta no-op ({name})", "POST", "rankmath/v1/updateMeta", {"objectID": 999999999, "objectType": "post", "meta": {}}, ua)
    probe(f"POST updateRedirection no-op ({name})", "POST", "rankmath/v1/updateRedirection", noop, ua)
print("runner IP:", urllib.request.urlopen("https://api.ipify.org", timeout=20).read().decode())
