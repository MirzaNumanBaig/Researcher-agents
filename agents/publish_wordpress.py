"""Send approved drafts in articles/ to WordPress through its REST API (standard library only).

Env (GitHub Actions secrets): WP_URL (https://moduscarry.com), WP_USER, WP_APP_PASSWORD.
Front matter per article:  status: pending|approved|rejected|sent   wp_status: draft|pending|publish|private
 - approved + no wp_id  -> create the post with wp_status, then status: sent, wp_id, wp_link, wp_synced.
 - sent + wp_status != wp_synced -> update the existing post's status (e.g. draft -> publish).
Optional front matter: description (excerpt), categories: [..names..], tags: [..names..] (matched to the site's own).
Before sending, ALL sent posts are checked against WordPress in batches of 100 (one request per 100 posts) and synced back: if you published, unpublished or trashed a post in WordPress,
the article's wp_status follows (status: removed when the post is trashed or deleted), so the dashboard shows the truth.
Each run also records the website's real totals per status (publish/draft/pending/private/future/trash) in data/wp_sync.json for the dashboard.
`--auto-approve` (used by the automatic writing workflow when config.json has auto_send: true) turns new `pending` drafts into `approved`
first, stamping them with the CURRENT config.json wp_default_status (draft / pending / publish), so the dashboard choice applies to everything not yet sent; `skipped` and `rejected` drafts are never sent. Default wp_status for auto-written drafts is `pending` (review in WordPress).
"""
import base64
import html
import json
import os
import re
import sys
import subprocess
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import publish_gate as gate

ROOT = Path(__file__).resolve().parent.parent
CONFIG = json.loads((ROOT / "config.json").read_text())
DEFAULT_STATUS = CONFIG.get("wp_default_status", "pending")
WP_STATUSES = {"draft", "pending", "publish", "private"}
AUTO = "--auto-approve" in sys.argv
DRY = "--dry-run" in sys.argv  # evaluate the gate for every article waiting to be sent; send and change nothing
URL, USER, PW = (os.environ.get(k, "").rstrip("/") for k in ("WP_URL", "WP_USER", "WP_APP_PASSWORD"))


def split(text):
    m = re.match(r"---\n(.*?)\n---\n\n?(.*)", text, re.S)
    return (m.group(1), m.group(2)) if m else ("", text)


def field(front, key):
    m = re.search(rf"^{key}: ?(.*)$", front, re.M)
    if not m:
        return ""
    v = m.group(1).strip()
    return json.loads(v) if v.startswith('"') else v


def set_field(front, key, value):
    line = f"{key}: {json.dumps(value) if key in ('title', 'wp_link', 'wp_image') else value}"
    if re.search(rf"^{key}: ?.*$", front, re.M):
        return re.sub(rf"^{key}: ?.*$", lambda _: line, front, count=1, flags=re.M)
    return front + "\n" + line


def items(front, key):
    """Read an inline list like  key: ["a", "b"]."""
    m = re.search(rf"^{key}: ?(\[.*\])$", front, re.M)
    try:
        return json.loads(m.group(1)) if m else []
    except ValueError:
        return []


def source_urls(front):
    """The article's `sources`, as a block list ("  - url") or an inline list."""
    m = re.search(r"^sources:\s*\n((?:[ \t]+-.*\n?)+)", front + "\n", re.M)
    if m:
        return [u.strip().strip('"\'') for u in re.findall(r"^[ \t]+-\s*(.+)$", m.group(1), re.M)]
    return items(front, "sources")


def wp_get(path):
    req = urllib.request.Request(f"{URL}/wp-json/wp/v2/{path}", headers={
        "User-Agent": "researcher-agents",
        "Authorization": "Basic " + base64.b64encode(f"{USER}:{PW}".encode()).decode()})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())


def all_terms(kind):
    """Every term of a taxonomy (all pages), so an existing tag is never mistaken for a missing one."""
    terms, page = [], 1
    while True:
        chunk = wp_get(f"{kind}?per_page=100&page={page}&_fields=id,name")
        terms += chunk
        if len(chunk) < 100:
            return terms
        page += 1


def term_ids(kind, names, create):
    """Map category/tag names to WordPress ids; tags are created if missing, unknown categories are skipped."""
    known = {html.unescape(t["name"]).lower(): t["id"] for t in all_terms(kind)}
    ids = []
    for n in names[:5 if kind == "tags" else 2]:
        if n.lower() in known:
            ids.append(known[n.lower()])
        elif create:
            try:
                ids.append(wp(kind, {"name": n})["id"])
            except urllib.error.HTTPError as e:
                body = error_body(e)
                if e.code == 400 and body.get("code") == "term_exists":  # WordPress names the existing term
                    ids.append(body["data"]["term_id"])
                else:
                    raise
        else:
            print(f"  category {n!r} does not exist on the site; skipped")
    return ids


def inline(t):
    t = html.escape(t, quote=False)
    t = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r'<a href="\2" rel="noopener">\1</a>', t)
    t = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", t)
    return re.sub(r"(?<!\*)\*(?!\*)(.+?)\*", r"<em>\1</em>", t)


def to_html(md):
    out, para, items = [], [], []

    def flush():
        nonlocal para, items
        if para:
            out.append("<p>" + inline(" ".join(para)) + "</p>")
        if items:
            out.append("<ul>" + "".join(f"<li>{inline(i)}</li>" for i in items) + "</ul>")
        para, items = [], []

    raw = False  # inside an HTML block (tables, charts, photo figures in keyword guides): passed through untouched until a blank line
    for line in md.splitlines():
        if raw or (line.startswith("<") and not para):
            if not line.strip():
                raw = False
                continue
            if not raw:
                flush()
                raw = True
            out.append(line)
            continue
        h = re.match(r"(#{1,4})\s+(.*)", line)
        if h:
            flush()
            lvl = max(2, len(h.group(1)))  # WordPress supplies the h1 (post title)
            out.append(f"<h{lvl}>{inline(h.group(2))}</h{lvl}>")
        elif re.match(r"\s*[-*]\s+", line):
            if para:
                flush()
            items.append(re.sub(r"^\s*[-*]\s+", "", line))
        elif not line.strip():
            flush()
        else:
            if items:
                flush()
            para.append(line.strip())
    flush()
    return "\n".join(out)


def error_body(e):
    """Parsed JSON body of an HTTPError ({} when it is not JSON), so failures say what WordPress objected to."""
    try:
        return json.loads(e.read())
    except Exception:
        return {}


def wp(path, payload):
    if path.strip("/") == "posts":
        raise RuntimeError("posts are created only through create_post(), which requires the pre-publish gate (agents/publish_gate.py)")
    return _post(path, payload)


def create_post(payload, decision):
    """The ONLY function that creates a post. It needs the gate's accepted Decision, so no code path can skip the gate."""
    if not (isinstance(decision, gate.Decision) and decision.ok):
        raise RuntimeError("create_post called without an accepted gate decision")
    return _post("posts", payload)


def _post(path, payload):
    req = urllib.request.Request(
        f"{URL}/wp-json/wp/v2/{path}", data=json.dumps(payload).encode(), method="POST",
        headers={"Content-Type": "application/json", "User-Agent": "researcher-agents",
                 "Authorization": "Basic " + base64.b64encode(f"{USER}:{PW}".encode()).decode()})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())


def wp_get(path):
    req = urllib.request.Request(f"{URL}/wp-json/wp/v2/{path}", headers={"User-Agent": "researcher-agents",
                                 "Authorization": "Basic " + base64.b64encode(f"{USER}:{PW}".encode()).decode()})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())


def backfill_embed(f, front, body):
    """A post sent before embeds existed: look for the person's official post once, add it to the live content, remember that we looked."""
    import embeds
    found = embeds.find_all(items(front, "sources"), field(front, "celebrity"), body)
    front = set_field(front, "embed_checked", "1")
    if found:
        raw = wp_get(f"posts/{field(front, 'wp_id')}?context=edit&_fields=content")["content"]["raw"]
        new = embeds.insert_all(raw, found)
        if new != raw:
            wp(f"posts/{field(front, 'wp_id')}", {"content": new})
        front = set_field(front, "embed", json.dumps(embeds.newest(embeds.as_list(field(front, "embed")) + found)))
        print(f"  embeds added to {f.name}: {', '.join(e['url'] for e in found)}")
    f.write_text(f"---\n{front}\n---\n\n{body}")
    return front


def seo_fields(front):
    """Rank Math fields of an article: (title, description, focus keyword, slug). The writer's seo_* fields win; the headline, description and celebrity are the fallbacks."""
    slug = re.sub(r"[^a-z0-9]+", "-", field(front, "permalink").lower()).strip("-")[:75].strip("-")
    return (field(front, "seo_title") or field(front, "title"), field(front, "seo_description") or field(front, "description"),
            field(front, "focus_keyword") or field(front, "celebrity"), slug)


def set_rank_math(post_id, front):
    """Write the Rank Math SEO title, meta description and focus keyword through Rank Math's own REST route. Returns True when stored."""
    title, desc, focus, _ = seo_fields(front)
    meta = {k: v for k, v in (("rank_math_title", title), ("rank_math_description", desc), ("rank_math_focus_keyword", focus)) if v}
    if not meta:
        return False
    req = urllib.request.Request(
        f"{URL}/wp-json/rankmath/v1/updateMeta", method="POST",
        data=json.dumps({"objectID": int(post_id), "objectType": "post", "meta": meta}).encode(),
        headers={"Content-Type": "application/json", "User-Agent": "researcher-agents",
                 "Authorization": "Basic " + base64.b64encode(f"{USER}:{PW}".encode()).decode()})
    with urllib.request.urlopen(req, timeout=60) as r:
        r.read()
    return True


def image_caption():
    """Visible caption under featured images. OFF by default; IMG_CAPTION or config.json image_pipeline.caption turns it on with the given text."""
    c = os.environ.get("IMG_CAPTION", (CONFIG.get("image_pipeline") or {}).get("caption", ""))
    return "" if c.strip().lower() in ("", "off", "none", "false") else c.strip()


def media_url(m):
    """Dashboard-sized picture URL of a WordPress media item (medium_large, else medium, else large, else the original)."""
    sizes = (m.get("media_details") or {}).get("sizes") or {}
    for k in ("medium_large", "medium", "large"):
        if sizes.get(k, {}).get("source_url"):
            return sizes[k]["source_url"]
    return m.get("source_url", "")


def upload_media(image_path, alt, caption):
    """Upload an image to the WordPress media library and return its id (needs upload rights for WP_USER)."""
    data = image_path.read_bytes()
    ctype = {".png": "image/png", ".webp": "image/webp", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}.get(image_path.suffix.lower(), "image/jpeg")
    req = urllib.request.Request(
        f"{URL}/wp-json/wp/v2/media", data=data, method="POST",
        headers={"Content-Type": ctype, "Content-Disposition": f'attachment; filename="{image_path.name}"', "User-Agent": "researcher-agents",
                 "Authorization": "Basic " + base64.b64encode(f"{USER}:{PW}".encode()).decode()})
    with urllib.request.urlopen(req, timeout=120) as r:
        media = json.loads(r.read())
    wp(f"media/{media['id']}", {"alt_text": alt, "caption": caption, "title": alt})
    return media["id"], media_url(media)


def featured_image(front):
    """(path, alt) of the article's generated image when the file exists and is not yet in WordPress, else None."""
    rel = field(front, "image")
    p = ROOT / "articles" / rel if rel else None
    if p and p.exists() and not field(front, "wp_media_id"):
        return p, field(front, "image_alt") or field(front, "title")
    return None


def has_image(front):
    """A post may only be live with a featured image: one already in WordPress, or a file ready to upload now."""
    return bool(field(front, "wp_media_id") or field(front, "wp_image") or featured_image(front))


def live_posts(articles):
    """{wp_id: {status, link}} for every sent article, fetched 100 ids per request. Ids WordPress no longer returns are deleted posts.
    Returns None when the lookup failed, so a network or permission problem is never mistaken for 'everything was deleted'."""
    ids = []
    for f in articles:
        front = split(f.read_text())[0]
        if field(front, "status") == "sent" and field(front, "wp_id").isdigit():
            ids.append(int(field(front, "wp_id")))
    ids = sorted(set(ids))
    found = {}
    try:
        for i in range(0, len(ids), 100):
            chunk = ",".join(map(str, ids[i:i + 100]))
            res = wp_get(f"posts?include={chunk}&per_page=100&orderby=id&status=publish,future,draft,pending,private,trash&context=edit&_fields=id,status,link,featured_media")
            if not isinstance(res, list):
                return None
            found.update({p["id"]: p for p in res})
    except Exception as e:
        print(f"could not check posts in WordPress: {e}", file=sys.stderr)
        return None
    return found


def live_media(live):
    """{media id: dashboard picture URL} for the featured images of the posts in `live`, fetched 100 ids per request. None when the lookup failed."""
    ids = sorted({p.get("featured_media") for p in (live or {}).values() if p.get("featured_media")})
    found = {}
    try:
        for i in range(0, len(ids), 100):
            res = wp_get(f"media?include={','.join(map(str, ids[i:i + 100]))}&per_page=100&_fields=id,source_url,media_details")
            if not isinstance(res, list):
                return None
            found.update({m["id"]: media_url(m) for m in res})
    except Exception as e:
        print(f"could not check media in WordPress: {e}", file=sys.stderr)
        return None
    return found


def sync_image(f, front, body, live, media):
    """Show the post's real featured image on the dashboard (wp_image), also when it was set or changed in WordPress.
    wp_media_id is only ever set here, never cleared, so the generator does not overwrite a picture that was removed on purpose."""
    wp_id = field(front, "wp_id")
    if live is None or media is None or not wp_id.isdigit() or int(wp_id) not in live:
        return front
    mid = live[int(wp_id)].get("featured_media") or 0
    url = media.get(mid, "") if mid else ""
    if mid and not url:
        return front  # media item not returned: leave things as they are
    if url == field(front, "wp_image") and (not mid or str(mid) == field(front, "wp_media_id")):
        return front
    if mid:
        front = set_field(front, "wp_media_id", mid)
    front = set_field(front, "wp_image", url)
    f.write_text(f"---\n{front}\n---\n\n{body}")
    print(f"image {f.name}: {'featured image ' + str(mid) if mid else 'featured image removed in WordPress'}")
    return front


def sync_from_wp(f, front, body, live):
    """Copy a post's live WordPress status into the article when it was changed in WordPress (not from the dashboard)."""
    want, synced = field(front, "wp_status") or "draft", field(front, "wp_synced")
    if field(front, "status") != "sent" or not field(front, "wp_id") or want != synced or live is None:
        return front  # not sent yet, a dashboard change is waiting to be pushed, or the lookup failed
    post = live.get(int(field(front, "wp_id")), {})
    state = post.get("status", "trash")  # not returned at all = deleted
    if state == synced:
        return front
    if state in WP_STATUSES:
        front = set_field(set_field(front, "wp_status", state), "wp_synced", state)
        if post.get("link"):
            front = set_field(front, "wp_link", post["link"])
        print(f"sync {f.name}: changed in WordPress, now {state}")
    elif state == "trash":  # trashed or deleted
        front = set_field(front, "status", "removed")
        print(f"sync {f.name}: removed in WordPress")
    else:  # e.g. "future" (scheduled in WordPress): leave the article as it is
        return front
    f.write_text(f"---\n{front}\n---\n\n{body}")
    return front


def site_totals():
    """The website's real number of posts per status, from the X-WP-Total header. Written to data/wp_sync.json for the dashboard."""
    totals = {}
    for st in ("publish", "draft", "pending", "private", "future", "trash"):
        req = urllib.request.Request(f"{URL}/wp-json/wp/v2/posts?status={st}&per_page=1&context=edit&_fields=id", headers={
            "User-Agent": "researcher-agents", "Authorization": "Basic " + base64.b64encode(f"{USER}:{PW}".encode()).decode()})
        with urllib.request.urlopen(req, timeout=60) as r:
            totals[st] = int(r.headers["X-WP-Total"])
    totals["checked"] = datetime.now(timezone.utc).isoformat()
    (ROOT / "data").mkdir(exist_ok=True)
    (ROOT / "data" / "wp_sync.json").write_text(json.dumps(totals, indent=2) + "\n")
    print("website totals: " + ", ".join(f"{k} {v}" for k, v in totals.items() if k != "checked"))


def gate_post(f, front, body):
    """The facts the gate judges: headline, slug, person, sources and body text of one article."""
    slug = seo_fields(front)[3] or gate.clean_slug(field(front, "title"))[:75].strip("-")
    return {"name": f.name, "title": field(front, "title"), "slug": slug, "celebrity": field(front, "celebrity"),
            "focus": field(front, "focus_keyword"), "sources": source_urls(front), "body": body, "readable": field(front, "readable_sources"), "embed": field(front, "embed"),
            "gap_items": [u.strip().strip('"\'') for u in re.findall(r"^[ \t]+-\s*(.+)$", (re.search(r"^gap_items:\s*\n((?:[ \t]+-.*\n?)+)", front + "\n", re.M) or [None, ""])[1], re.M)]}


the_gate = None
sent_ids = {}


def remember(post_info, wp_id):
    entry = gate.log_entry(post_info, wp_id)
    gate.add_to_log(entry)
    the_gate.remember(entry)


def commit_now(f):
    """GATE_COMMIT=1 (set in the workflows): commit data/published.json and the article now, so a later run can never miss this post."""
    if os.environ.get("GATE_COMMIT") != "1":
        return
    try:
        subprocess.run(["git", "config", "user.name", "researcher-bot"], check=True, cwd=ROOT)
        subprocess.run(["git", "config", "user.email", "researcher-bot@users.noreply.github.com"], check=True, cwd=ROOT)
        subprocess.run(["git", "add", "data/published.json", str(f.relative_to(ROOT))], check=True, cwd=ROOT)
        subprocess.run(["git", "commit", "-q", "-m", f"Published log: {f.stem}"], check=True, cwd=ROOT)
        subprocess.run(["bash", "scripts/push_retry.sh"], check=True, cwd=ROOT)
    except Exception as e:
        print(f"  could not commit the published log: {e}", file=sys.stderr)


def start_gate(anonymous=False):
    global the_gate
    cfg = json.loads((ROOT / "config.json").read_text())
    try:
        log = gate.load_log()
    except Exception as e:  # fail closed: every decision will say the log is unreadable
        print(f"published log unreadable: {e}", file=sys.stderr)
        log = None
    the_gate = gate.Gate(gate.site_from_env(anonymous), cfg, log if log is not None else [])
    if log is None:
        the_gate.log_error = True
    return the_gate


def dry_run():
    """Show what would be sent and what the gate would reject, without sending, writing or committing anything."""
    start_gate(anonymous=True)
    since = sys.argv[sys.argv.index("--replay") + 1] if "--replay" in sys.argv else ""  # --replay 2026-12-18: judge the articles of those days as if they were new
    if "--no-log" in sys.argv:  # judge them without the published log, to see what the site checks alone catch
        the_gate.log, the_gate.log_sources, the_gate.log_stories = [], {}, []
    for f in sorted((ROOT / "articles").glob("*.md")):
        front, body = split(f.read_text())
        status = field(front, "status")
        if since:
            if field(front, "batch")[:10] >= since and status in ("sent", "removed", "approved", "pending", "skipped"):
                the_gate.can_publish(gate_post(f, front, body))
        elif status == "approved" and not field(front, "wp_id") or (AUTO and status == "pending"):
            the_gate.can_publish(gate_post(f, front, body))
    gate.write_report(the_gate.report(dry_run=True), ROOT / "data" / "publish_report_dry_run.md")


def main():
    if DRY:
        return dry_run()
    if not (URL and USER and PW):
        print("WP_URL / WP_USER / WP_APP_PASSWORD not set; nothing sent.")
        return
    start_gate()
    failed = False
    files = sorted((ROOT / "articles").glob("*.md"))
    live = live_posts(files)
    media = live_media(live)
    backfill_budget = 10
    for f in files:
        front, body = split(f.read_text())
        try:
            front = sync_from_wp(f, front, body, live)
            front = sync_image(f, front, body, live, media)
        except Exception as e:  # a sync problem must not block sending new articles
            print(f"  could not check {f.name} in WordPress: {e}", file=sys.stderr)
        status, want = field(front, "status"), field(front, "wp_status") or "draft"
        wid = field(front, "wp_id")
        if status == "sent" and wid.isdigit() and live and field(front, "wp_synced") == "publish" and live.get(int(wid), {}).get("status") == "publish" \
                and not live[int(wid)].get("featured_media") and not featured_image(front):
            try:  # a live post without a featured image goes back to review; it is published again when its picture is added
                wp(f"posts/{wid}", {"status": "pending"})
                front = set_field(front, "wp_synced", "pending")
                f.write_text(f"---\n{front}\n---\n\n{body}")
                print(f"held {f.name}: no featured image, moved from published to pending review")
                continue
            except Exception as e:
                print(f"  could not hold {f.name}: {e}", file=sys.stderr)
        if status == "sent" and field(front, "wp_id") and not field(front, "embed_checked") and backfill_budget > 0 and field(front, "wp_synced") in WP_STATUSES:
            backfill_budget -= 1  # a few per run so a long backlog never slows sending
            try:
                front = backfill_embed(f, front, body)
            except Exception as e:
                print(f"  embed backfill failed for {f.name}: {e}", file=sys.stderr)
        if status == "sent" and field(front, "wp_id").isdigit() and not field(front, "seo_synced") and field(front, "seo_title") and field(front, "wp_synced") in WP_STATUSES:
            try:  # a sent post whose Rank Math fields were not stored yet (route was down, or the writer's SEO fields exist)
                if set_rank_math(field(front, "wp_id"), front):
                    front = set_field(front, "seo_synced", "1")
                    f.write_text(f"---\n{front}\n---\n\n{body}")
                    print(f"Rank Math fields stored for {f.name}")
            except Exception as e:
                print(f"  Rank Math fields not stored for {f.name}: {e}", file=sys.stderr)
        if AUTO and status == "pending":
            status = "approved"
            front = set_field(front, "status", "approved")
            if DEFAULT_STATUS in WP_STATUSES:  # the dashboard's "New articles arrive as" choice, applied at send time
                want = DEFAULT_STATUS
                front = set_field(front, "wp_status", want)
            f.write_text(f"---\n{front}\n---\n\n{body}")
        if want not in WP_STATUSES:
            print(f"skip {f.name}: bad wp_status {want!r}")
            continue
        try:
            if status == "sent" and wid.isdigit() and field(front, "update_pending") == "1":
                # a live post whose text was rewritten because more outlets covered the story (stamp_article.py): change its content, keep its URL and picture
                if live and live.get(int(wid), {}).get("status") in (None, "trash"):
                    f.write_text(f"---\n{set_field(front, 'update_pending', '0')}\n---\n\n{body}")
                    print(f"update dropped for {f.name}: the post no longer exists in WordPress")
                    continue
                content = to_html(body)
                try:  # the official posts already shown plus any newer ones the new sources embed, newest first
                    import embeds
                    embs = embeds.as_list(field(front, "embed"))
                    try:
                        embs = embeds.newest(embs + embeds.find_all(source_urls(front), field(front, "celebrity"), body))
                    except Exception as e:
                        print(f"  embed lookup failed for {f.name}: {e}", file=sys.stderr)
                    if embs:
                        content = embeds.insert_all(content, embs)
                        front = set_field(front, "embed", json.dumps(embs))
                except Exception as e:
                    print(f"  embed not re-inserted for {f.name}: {e}", file=sys.stderr)
                payload = {"title": field(front, "title"), "content": content}
                if field(front, "description"):
                    payload["excerpt"] = field(front, "description")
                cats, tags = items(front, "categories"), items(front, "tags")
                if cats:
                    payload["categories"] = term_ids("categories", cats, False)
                if tags:
                    payload["tags"] = term_ids("tags", tags, True)
                try:
                    post = wp(f"posts/{wid}", payload)
                except urllib.error.HTTPError as e:
                    if e.code != 400 or not ({"categories", "tags"} & payload.keys()):
                        raise
                    payload.pop("categories", None)
                    payload.pop("tags", None)
                    post = wp(f"posts/{wid}", payload)
                front = set_field(front, "update_pending", "0")
                want = field(front, "wp_synced") or want
                print(f"updated the live post of {f.name} (WordPress #{wid})")
                try:  # the log learns the new sources, so the gate and later follow-ups know them
                    e = next((x for x in gate.load_log() if str(x.get("wp_id")) == wid), None)
                    if e:
                        gate.add_to_log({**e, "sources": sorted(set(e.get("sources", [])) | set(source_urls(front)))})
                except Exception as ex:
                    print(f"  published log not updated for {f.name}: {ex}", file=sys.stderr)
            elif status == "approved" and not field(front, "wp_id"):
                fixed = gate.link_named_sources(body)  # "BuzzFeed says 2025 ..." gets the BuzzFeed link the article already uses elsewhere
                if fixed != body:
                    body = fixed
                    f.write_text(f"---\n{front}\n---\n\n{body}")
                    print(f"  linked named sources in {f.name}")
                post_info = gate_post(f, front, body)
                try:  # official posts about the story (the person's own, a person or outlet the article names) are the first body pictures, newest first (gate rule 9)
                    import embeds
                    embs = embeds.newest(embeds.as_list(field(front, "embed")) + embeds.find_all(source_urls(front), field(front, "celebrity"), body))
                    if embs:
                        front = set_field(front, "embed", json.dumps(embs))
                        post_info["embed"] = json.dumps(embs)
                except Exception as e:
                    print(f"  embed lookup failed for {f.name}: {e}", file=sys.stderr)
                decision = the_gate.can_publish(post_info)
                if not decision.ok:
                    print(f"REJECTED {f.name}: rule {decision.rule}, {decision.reason}")
                    tries_file = ROOT / "data" / "fix_tries.json"
                    tries = json.loads(tries_file.read_text()) if tries_file.exists() else {}
                    if decision.permanent and decision.rule == 6 and not tries.get(f.stem):
                        # owner 2026-12-23: 5 posts a day. A missing source link is fixable: the writer gets the article back once, with the reason
                        note = (f"The publisher refused this article: {decision.reason}. Keep the story, and put a markdown link to the source inside every "
                                "paragraph and bullet that has a number, money, a percentage or a quotation. Remove any figure that no source states.")
                        front = set_field(set_field(front, "status", "rewrite"), "rewrite_note", json.dumps(note))
                        tries[f.stem] = 1
                        tries_file.write_text(json.dumps(tries, indent=1, sort_keys=True))
                        f.write_text(f"---\n{front}\n---\n\n{body}")
                        print(f"  sent back to the writer once to add source links: {f.name}")
                        continue
                    if decision.permanent:  # a policy rejection is final; "could not read the site" and the daily cap stay approved and retry
                        front = set_field(set_field(front, "status", "skipped"), "skip_reason", json.dumps(f"publish gate rule {decision.rule}: {decision.reason}"))
                        f.write_text(f"---\n{front}\n---\n\n{body}")
                    continue
                content = to_html(body)
                try:  # official posts shown as the original pictures on their platform; never blocks sending
                    import embeds
                    embs = embeds.as_list(field(front, "embed"))
                    if embs:
                        content = embeds.insert_all(content, embs)
                        print(f"  embeds for {f.name}: {', '.join(e['url'] for e in embs)}")
                except Exception as e:
                    print(f"  embeds not inserted for {f.name}: {e}", file=sys.stderr)
                payload = {"title": field(front, "title"), "content": content, "status": want, "slug": post_info["slug"]}
                if want in ("publish", "future") and not has_image(front):
                    payload["status"] = "pending"  # no picture yet: held for review, published automatically once the image is added
                    print(f"  {f.name}: no featured image yet, sent as pending instead of {want}")
                if field(front, "description"):
                    payload["excerpt"] = field(front, "description")
                cats, tags = items(front, "categories"), items(front, "tags")
                if cats:
                    payload["categories"] = term_ids("categories", cats, False)
                if tags:
                    payload["tags"] = term_ids("tags", tags, True)
                img = featured_image(front)
                if img:
                    try:
                        media_id, image_url = upload_media(img[0], img[1], field(front, "image_credit") or image_caption())
                        payload["featured_media"] = media_id
                        front = set_field(set_field(front, "wp_media_id", media_id), "wp_image", image_url)
                    except Exception as e:  # the article still goes out without its picture; it is retried on the next run
                        print(f"  image upload failed for {f.name}: {e}", file=sys.stderr)
                try:
                    try:
                        post = create_post(payload, decision)
                    except urllib.error.HTTPError as e:
                        if e.code != 400 or not ({"categories", "tags", "featured_media"} & payload.keys()):
                            raise
                        # a rejected tag/category/image must never keep an article off the site: send it plain and report it
                        print(f"  {f.name}: WordPress rejected the post ({error_body(e).get('message')}); retrying without categories, tags and image", file=sys.stderr)
                        for k in ("categories", "tags", "featured_media"):
                            payload.pop(k, None)
                        post = create_post(payload, decision)
                except Exception:
                    the_gate.undo(post_info["title"])  # not sent: it must not block its own retry
                    raise
                sent_ids[f.name] = post["id"]
                remember(post_info, post["id"])  # in the published log at once, before anything else can go wrong
                if post.get("slug") and post["slug"] != payload["slug"]:
                    print(f"WARNING {f.name}: WordPress changed the slug '{payload['slug']}' to '{post['slug']}'; moved to draft", file=sys.stderr)
                    post = {**post, **wp(f"posts/{post['id']}", {"status": "draft"})}
                    payload["status"] = "draft"
                front = set_field(front, "status", "sent")
                want = payload["status"]
            elif status == "sent" and field(front, "wp_id") and featured_image(front):
                img = featured_image(front)  # a sent article that got its image later (or whose upload failed)
                media_id, image_url = upload_media(img[0], img[1], field(front, "image_credit") or image_caption())
                post = wp(f"posts/{field(front, 'wp_id')}", {"featured_media": media_id})
                front = set_field(set_field(front, "wp_media_id", media_id), "wp_image", image_url)
                if want != field(front, "wp_synced"):
                    post = wp(f"posts/{field(front, 'wp_id')}", {"status": want})
            elif status == "sent" and field(front, "wp_id") and want != field(front, "wp_synced"):
                if want == "publish" and not has_image(front):
                    continue  # never go live without a featured image
                post = wp(f"posts/{field(front, 'wp_id')}", {"status": want})
            else:
                continue
            front = set_field(set_field(set_field(front, "wp_id", post["id"]), "wp_link", post["link"]), "wp_synced", want)
            try:  # Rank Math title, description and focus keyword; a failure never blocks the post and is retried on the next run
                if not field(front, "seo_synced") and set_rank_math(post["id"], front):
                    front = set_field(front, "seo_synced", "1")
            except Exception as e:
                print(f"  Rank Math fields not stored for {f.name}: {e}", file=sys.stderr)
            f.write_text(f"---\n{front}\n---\n\n{body}")
            print(f"ok {f.name} -> WordPress #{post['id']} ({want})")
            if f.name in sent_ids:
                commit_now(f)  # the log and this article are in git before the next post is checked
        except Exception as e:  # keep going; failed files stay approved and retry on the next run
            failed = True
            detail = ""
            if isinstance(e, urllib.error.HTTPError):
                b = error_body(e)
                detail = f" [{b.get('code')}: {b.get('message')}]" if b else ""
            print(f"FAIL {f.name}: {e}{detail}", file=sys.stderr)
    try:
        site_totals()
    except Exception as e:
        print(f"could not read the website totals: {e}", file=sys.stderr)
    if the_gate.decisions:
        gate.write_report(the_gate.report(sent=sent_ids))
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
