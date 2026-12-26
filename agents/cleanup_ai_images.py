"""One-off cleanup of posts whose featured image was made by Cloudflare AI (owner approved 2026-12-19).

Plan file: data/cleanup/ai-image-plan.csv. Env: WP_URL, WP_USER, WP_APP_PASSWORD.
Modes (default is read-only):
  probe      print the Rank Math redirection routes the site offers; change nothing
  redirects  add one 301 per DELETE row, then check that the old URL answers 301 to the target
  delete     for each DELETE row whose 301 checks out: delete the post, then its AI image file
  media      delete the old AI image file of every KEEP row (their featured image was already replaced)
Add --apply to write; without it every mode only prints what it would do.
"""
import argparse, base64, csv, json, os, sys, urllib.error, urllib.request

URL, USER, PW = (os.environ.get(k, "").rstrip("/") for k in ("WP_URL", "WP_USER", "WP_APP_PASSWORD"))
AUTH = "Basic " + base64.b64encode(f"{USER}:{PW}".encode()).decode()


def call(method, path, body=None):
    req = urllib.request.Request(f"{URL}/wp-json/{path}", method=method, headers={
        "User-Agent": "researcher-agents", "Authorization": AUTH, "Content-Type": "application/json"},
        data=json.dumps(body).encode() if body is not None else None)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()[:300]


class NoFollow(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def redirect_of(url):
    """(status, Location) of a URL without following the redirect."""
    op = urllib.request.build_opener(NoFollow)
    try:
        r = op.open(urllib.request.Request(url, headers={"User-Agent": "researcher-agents"}), timeout=60)
        return r.status, ""
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get("Location", "")


def route():
    _, idx = call("GET", "")
    return [r for r in idx.get("routes", {}) if "redirection" in r.lower()]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["probe", "redirects", "delete", "media"])
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--limit", type=int, default=25)
    a = ap.parse_args()
    if not (URL and USER and PW):
        sys.exit("WP_URL, WP_USER and WP_APP_PASSWORD are required")
    rows = list(csv.DictReader(open("data/cleanup/ai-image-plan.csv")))
    dele = [r for r in rows if r["action"].startswith("DELETE") and r["redirect_to"]]
    keep = [r for r in rows if r["action"].startswith("KEEP")]
    print(f"{len(dele)} to delete, {len(keep)} to keep, apply={a.apply}")

    if a.mode == "probe":
        print("redirection routes:", json.dumps(route(), indent=1))
        return
    if a.mode == "redirects":
        base = "rankmath/v1/updateRedirection"  # found by probe mode
        for r in [r for r in dele if redirect_of(r["url"])[0] != 301][:a.limit]:
            path = "/" + r["url"].split("//", 1)[1].split("/", 1)[1]
            body = {"objectID": int(r["wp_id"]), "objectType": "post", "hasRedirect": True, "redirectionID": "",
                    "redirectionUrl": r["redirect_to"], "redirectionType": "301",
                    "url_to": r["redirect_to"], "header_code": 301}
            print(r["wp_id"], path, "->", r["redirect_to"])
            if a.apply:
                code, out = call("POST", base, body)
                print("  ", code, out if code != 403 else "403 Access Denied (server firewall, not WordPress)")
                if code >= 400:
                    sys.exit(f"Redirect refused with HTTP {code}: stopping, nothing deleted")
        return
    if a.mode == "delete":
        done = 0
        for r in dele:
            if done >= a.limit:
                break
            code, loc = redirect_of(r["url"])
            # the post is live now, so a working redirect would already answer 301 to the target
            if code != 301 or loc.rstrip("/") != r["redirect_to"].rstrip("/"):
                print("SKIP (no verified 301)", r["wp_id"], code, loc)
                continue
            print("delete post", r["wp_id"], "and media", r["old_media_id"])
            if a.apply:
                print("  post", call("DELETE", f"wp/v2/posts/{r['wp_id']}?force=true")[0],
                      "media", call("DELETE", f"wp/v2/media/{r['old_media_id']}?force=true")[0])
            done += 1
        return
    for r in keep:  # media
        print("delete old AI image", r["old_media_id"], "of post", r["wp_id"])
        if a.apply:
            print("  ", call("DELETE", f"wp/v2/media/{r['old_media_id']}?force=true")[0])


main()
