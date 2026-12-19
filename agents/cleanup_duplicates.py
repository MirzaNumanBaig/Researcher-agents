"""One-time cleanup of duplicate posts already on the site (standard library only). Uses the same story rules as the publish gate.

  python agents/cleanup_duplicates.py                 dry run: reads the site, writes cleanup-report.csv, changes NOTHING
  python agents/cleanup_duplicates.py --apply         for each duplicate: Rank Math 301 redirect to the kept post, then move it to Trash (never a permanent delete),
                                                      (--only-high: only duplicates marked high confidence in the report) adds every kept post to data/published.json, asks WordPress to clear its cache. Needs WP_URL, WP_USER, WP_APP_PASSWORD.

Grouping (posts only, never pages): posts are compared in date order; a post joins the first group whose earliest post it matches (or whose other member it matches strongly), and the earliest post of a group is kept. Two posts match when they
 - are within 96 hours and tell the same story (publish_gate.same_story: title similarity >= 0.6, or the same tracked person/film plus 3+ event words, or the same focus keyword),
 - or are within 7 days and link to the same source article (a link to the same publisher page in the post text),
 - or are within 7 days and their slugs differ only by a "-2"/"-3" ending and their headlines share words.
Thin posts (publish_gate rule 6) are listed in the report on their own rows and are never trashed.
"""
import csv
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

import publish_gate as g

ROOT = Path(__file__).resolve().parent.parent
TITLE_WINDOW = timedelta(hours=96)
LINK_WINDOW = timedelta(days=7)
SOCIAL = {"facebook.com", "twitter.com", "x.com", "instagram.com", "threads.com", "pinterest.com", "youtube.com", "tiktok.com", "creativecommons.org", "flickr.com"}


def fetch_posts(site, statuses):
    posts, page = [], 1
    while True:
        res, headers = site.get(f"posts?per_page=50&page={page}&status={statuses}&orderby=date&order=asc&_fields=id,slug,title,date_gmt,link,status,content")
        posts += res
        total = int(next((v for k, v in headers.items() if k.lower() == "x-wp-totalpages"), 1))
        if page >= total or not res:
            return posts
        page += 1


def prepare(raw, site_host, names):
    html_ = raw["content"]["rendered"]
    text = g.plain(html_)
    links = {g.norm_url(u) for u in re.findall(r'href="(https?://[^"]+)"', html_)}
    external = {u for u in links if u and not u.startswith(site_host) and g.domain("https://" + u) not in g.REFERENCE | SOCIAL and "news.google.com" not in u
                and u.count("/") >= 2 and len(u.split("/", 1)[1]) > 12}  # a real article page, not a home page
    title = g.plain(raw["title"]["rendered"])
    p = {"id": raw["id"], "slug": raw["slug"], "title": title, "url": raw["link"], "status": raw["status"],
         "dt": datetime.fromisoformat(raw["date_gmt"]).replace(tzinfo=timezone.utc), "words": g.word_count(re.sub(r"</(p|h\d|li)>", ". ", html_)), "text": text, "external": external}
    p["story"] = g.story(title, names, slug=raw["slug"], sources=external)
    return p


def jaccard(a, b):
    ta, tb = a["story"]["tokens"], b["story"]["tokens"]
    return len(ta & tb) / len(ta | tb) if ta | tb else 0


def confidence(a, b, reason):
    """high: near-identical headlines, or the same source article with related headlines. check: the owner should look (same subject, different angle)."""
    if reason.startswith("title similarity") or jaccard(a, b) >= 0.5 or (reason.startswith("same source") and jaccard(a, b) >= 0.3):
        return "high"
    return "check"


def matches(a, b):
    """Why b (later) repeats a (earlier), or ''."""
    gap = abs(b["dt"] - a["dt"])
    if gap <= LINK_WINDOW:
        shared = a["external"] & b["external"]
        if shared:
            return f"same source article {sorted(shared)[0]}"
        if g.slug_base(a["slug"]) == g.slug_base(b["slug"]) and a["slug"] != b["slug"] and jaccard(a, b) >= 0.4:
            return "slugs differ only by a numeric ending"
    if gap <= TITLE_WINDOW:
        return g.same_story(a["story"], b["story"], use_slug=False, min_event=3)  # stricter than the gate: a trashed post is a real loss
    return ""


def group(posts):
    """[{kept: post, dups: [(post, reason)]}], posts in date order."""
    groups = []
    for p in sorted(posts, key=lambda x: (x["dt"], x["id"])):
        for grp in groups:
            reason = matches(grp["kept"], p)
            ref = grp["kept"]
            if not reason:  # another member counts only for a strong match (not "same subject"), so a group cannot drift from one story to another
                for q, _, _ in grp["dups"]:
                    r = matches(q, p)
                    if r and not r.startswith("same subject"):
                        reason, ref = r, q
                        break
            if reason:
                grp["dups"].append((p, reason, confidence(ref, p, reason)))
                break
        else:
            groups.append({"kept": p, "dups": []})
    return [x for x in groups if x["dups"]], groups


def thin_reason(p, cfg):
    gate = {**g.DEFAULTS, **cfg.get("gate", {})}
    if p["words"] < gate["min_words"]:
        return f"only {p['words']} words"
    if len({g.domain('https://' + u) for u in p["external"]}) < gate["min_sources"]:
        return f"{len({g.domain('https://' + u) for u in p['external']})} independent source link(s)"
    if g.GIVE_AWAY.search(p["text"]):
        return "the text admits the sources say too little"
    return ""


def write_csv(path, dup_groups, thin):
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["kind", "group", "kept_id", "kept_title", "kept_url", "duplicate_ids", "duplicate_titles", "duplicate_urls", "reason", "confidence"])
        for n, grp in enumerate(dup_groups, 1):
            k = grp["kept"]
            w.writerow(["duplicates", n, k["id"], k["title"], k["url"], " | ".join(str(d["id"]) for d, _, _ in grp["dups"]),
                        " | ".join(d["title"] for d, _, _ in grp["dups"]), " | ".join(d["url"] for d, _, _ in grp["dups"]), " | ".join(sorted({r for _, r, _ in grp["dups"]})),
                        "high" if all(c == "high" for _, _, c in grp["dups"]) else "check"])
        for p, why in thin:
            w.writerow(["thin", "", p["id"], p["title"], p["url"], "", "", "", why, ""])


def api_post(site, path, payload, method="POST"):
    import base64
    req = urllib.request.Request(f"{site.url}/wp-json/{path}", method=method, data=json.dumps(payload).encode() if payload is not None else None,
                                 headers={"Content-Type": "application/json", "User-Agent": "researcher-agents",
                                          "Authorization": "Basic " + base64.b64encode(f"{site.user}:{site.pw}".encode()).decode()})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read() or b"{}")


def set_redirect(site, post_id, kept_url):
    """Rank Math redirect for one post. The site's firewall answered 403 "Access Denied" to the full address in the body, so the address is sent first
    as a path on the site (/slug/), and in full only if that is refused."""
    path = urllib.parse.urlsplit(kept_url).path
    for target in (path, kept_url):
        try:
            return api_post(site, "rankmath/v1/updateRedirection", {"objectID": post_id, "objectType": "post", "hasRedirect": True, "redirectionUrl": target, "redirectionType": "301"})
        except urllib.error.HTTPError as e:
            if e.code != 403 or target == kept_url:
                raise


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def redirect_ok(old_url, kept_url):
    try:
        urllib.request.build_opener(NoRedirect).open(urllib.request.Request(old_url, headers={"User-Agent": "researcher-agents"}), timeout=30)
        return False  # answered 200: not redirected (or already trashed and no redirect)
    except urllib.error.HTTPError as e:
        return e.code == 301 and g.norm_url(urllib.parse.urljoin(old_url, e.headers.get("Location", ""))) == g.norm_url(kept_url)
    except Exception:
        return False


def apply(site, dup_groups, groups_all, only_high=False):
    kept_ids = {grp["kept"]["id"] for grp in groups_all}
    done, problems = [], []
    stop = False
    limit = int(sys.argv[sys.argv.index("--limit") + 1]) if "--limit" in sys.argv else 10**9  # --limit N: try a few posts first
    for grp in dup_groups:
        if len(done) >= limit:
            break
        if stop:
            break
        k = grp["kept"]
        for d, _, conf in grp["dups"]:
            if only_high and not all(c == "high" for _, _, c in grp["dups"]):
                continue  # --only-high = the groups the report marks high, as a whole
            if d["id"] in kept_ids or d["id"] == k["id"]:
                problems.append(f"#{d['id']} is a kept post: not touched")
                continue
            try:  # the 301 first, while the post still has its address; the post goes to Trash ONLY once the live URL really answers 301 to the kept post
                if "--redirects-done" not in sys.argv:  # --redirects-done: the 301s were created another way (the admin browser); they are still verified below
                    set_redirect(site, d["id"], k["url"])
                if not redirect_ok(d["url"], k["url"]):
                    problems.append(f"#{d['id']}: the 301 to #{k['id']} is not answering, so the post was NOT trashed (check Rank Math > Redirections)")
                    continue
                api_post(site, f"wp/v2/posts/{d['id']}", None, method="DELETE")  # no force=true: moves to Trash, WordPress keeps it 30 days
                done.append((d["id"], k["id"], True))
                print(f"trashed #{d['id']} -> 301 to #{k['id']} confirmed")
            except urllib.error.HTTPError as e:
                body = e.read().decode("utf-8", "replace")
                title = re.search(r"<title>(.*?)</title>", body, re.S)
                problems.append(f"#{d['id']}: HTTP {e.code} server={e.headers.get('server')} {title.group(1) if title else re.sub(r'<[^>]+>', ' ', body)[:150]}")
                if e.code in (401, 403):  # the same refusal would repeat for every post: stop after the first
                    problems.append("stopped: the redirect call was refused (401/403). If the answer is an HTML 'Access Denied' page it is the hosting firewall, not WordPress: run the 'Probe the site firewall' workflow")
                    stop = True
                    break
            except Exception as e:
                problems.append(f"#{d['id']}: {e}")
    log = g.load_log()
    for grp in groups_all:
        k = grp["kept"]
        if not any(e.get("wp_id") == k["id"] for e in log):
            log.append({"slug": k["slug"], "title": k["title"], "entity": "", "focus": "", "sources": sorted("https://" + u for u in k["external"]), "wp_id": k["id"],
                        "time": k["dt"].strftime("%Y-%m-%dT%H:%M:%SZ")})
    g.save_log(sorted(log, key=lambda e: e.get("time", "")))
    try:
        api_post(site, "elementor/v1/cache", None, method="DELETE")
    except Exception as e:
        print(f"cache: Elementor cache not cleared ({e}); clear the page cache in the site's cache plugin or hosting panel", file=sys.stderr)
    print(f"{len(done)} duplicates trashed, {sum(1 for _, _, ok in done if ok)} redirects confirmed, {len(problems)} problems")
    for p in problems:
        print("  PROBLEM", p, file=sys.stderr)
    return not problems


def main():
    do_apply = "--apply" in sys.argv
    cfg = json.loads((ROOT / "config.json").read_text())
    names = g.Names(cfg)
    site = g.site_from_env(anonymous=not do_apply)
    if not site.url:
        sys.exit("WP_URL is not set")
    host = site.url.split("//", 1)[1].removeprefix("www.")
    raw = fetch_posts(site, "publish,future" if not site.partial else "publish")
    posts = [prepare(r, host, names) for r in raw]
    dup_groups, groups_all = group(posts)
    dup_ids = {d["id"] for grp in dup_groups for d, _, _ in grp["dups"]}
    thin = [(p, why) for p in posts if p["id"] not in dup_ids and (why := thin_reason(p, cfg))]
    out = Path(sys.argv[sys.argv.index("--out") + 1]) if "--out" in sys.argv else ROOT / "cleanup-report.csv"
    write_csv(out, dup_groups, thin)
    print(f"{len(posts)} posts scanned; {len(dup_groups)} duplicate groups ({len(dup_ids)} duplicates to trash); {len(thin)} thin posts listed (never trashed). Report: {out}")
    if do_apply:
        if site.partial:
            sys.exit("--apply needs WP_USER and WP_APP_PASSWORD")
        if not apply(site, dup_groups, groups_all, "--only-high" in sys.argv):
            sys.exit(1)
    else:
        print("DRY RUN: nothing was changed. Review the report, then run with --apply.")


if __name__ == "__main__":
    main()
