"""Render data/leads.json into docs/index.html (single-page dashboard, filtering done in the browser)."""
import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import google_trends
import social_post
import tracking
import usage_stats

ROOT = Path(__file__).resolve().parent.parent
cfg = json.loads((ROOT / "config.json").read_text())
leads = json.loads((ROOT / "data" / "leads.json").read_text())

STOP = set("a an the and or of to in on at for with by is are was were as from after before his her their its this that it be has have will new says say over into".split())


NAME_PARTS = {w for n in tracking.topics(cfg) for w in n.lower().split()}


def tokens(title):
    return {w for w in re.findall(r"[a-z0-9']+", title.lower()) if w not in STOP and w not in NAME_PARTS and len(w) > 2}


def group(leads):
    """Merge near-duplicate headlines (token overlap) into one story with all outlets."""
    toks = [tokens(l["title"]) for l in leads]
    parent = list(range(len(leads)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(len(leads)):
        for j in range(i + 1, len(leads)):
            a, b = toks[i], toks[j]
            if a and b and set(leads[i]["celebrities"]) & set(leads[j]["celebrities"]) \
                    and len(a & b) >= 2 and len(a & b) / len(a | b) >= 0.4:
                parent[find(j)] = find(i)
    groups = {}
    for i, l in enumerate(leads):
        groups.setdefault(find(i), []).append(l)
    stories = []
    for ls in groups.values():
        ls.sort(key=lambda l: l.get("published") or "", reverse=True)
        top = ls[0]
        outlets = []
        for l in ls:
            if l["source"] and l["source"] not in [o["source"] for o in outlets]:
                outlets.append({"source": l["source"], "url": l["url"], "article_url": l.get("article_url", ""), "image": l.get("image", "")})
        stories.append({
            "title": top["title"], "url": top["url"], "source": top["source"],
            "published": top["published"], "summary": next((l["summary"] for l in ls if l["summary"]), ""),
            "celebrities": sorted({c for l in ls for c in l["celebrities"]}),
            "outlets": outlets,
            "image": next((l["image"] for l in ls if l.get("image")), ""),
            "image_source": next((l.get("article_url") or l["url"] for l in ls if l.get("image")), ""),
            "batch": min((l.get("batch") or "Earlier" for l in ls), key=lambda b: (b != "Earlier", b)),
        })
    stories.sort(key=lambda x: x["published"] or "", reverse=True)
    return stories


def unquote(v):
    """Front matter values are written as JSON strings ("..." with escapes) or bare words."""
    if v.startswith('"'):
        try:
            return str(json.loads(v))
        except ValueError:
            return v.strip('"')
    return v


def lean(a):
    """Skipped, removed and rejected articles keep only what their rows show (the page stays small; the files hold everything)."""
    if a["status"] in ("skipped", "removed", "rejected"):
        return {k: a[k] for k in ("path", "title", "status", "wp_status", "wp_synced", "batch", "celebrity", "wp_id", "wp_link", "skip_reason") if a.get(k)} | {"image": "", "description": "", "categories": []}
    return a


def cats(v):
    """['Music', 'Celebrities'] from the front matter line categories: ["Music", "Celebrities"]."""
    try:
        out = json.loads(v) if v.startswith("[") else []
        return [str(x) for x in out][:3]
    except ValueError:
        return []


def read_articles():
    """Front matter of every article (no body: the dashboard loads a body only when you open its preview)."""
    out = []
    for f in sorted((ROOT / "articles").glob("*.md")):
        text = f.read_text()
        front = text.split("---")[1] if text.startswith("---") else ""
        get = lambda k: unquote((re.search(rf"^{k}: ?(.*)$", front, re.M) or [None, ""])[1].strip())  # noqa: E731
        wp_id = get("wp_id")
        out.append({"path": f"articles/{f.name}", "title": get("title"), "description": get("description"),
                    "status": get("status"), "wp_status": get("wp_status") or "draft", "wp_synced": get("wp_synced"),
                    "batch": get("batch"), "celebrity": get("celebrity"), "wp_link": get("wp_link"),
                    "wp_id": int(wp_id) if wp_id.isdigit() else None, "skip_reason": get("skip_reason"),
                    "rewrite_note": get("rewrite_note"), "image": get("wp_image"), "categories": cats(get("categories")), "slug": get("permalink")})
    out.sort(key=lambda a: a["batch"] or "", reverse=True)
    return out


def social_times():
    try:
        return json.loads((ROOT / "data" / "social_times.json").read_text())
    except (OSError, ValueError):
        return {}


def trends_summary(cfg):
    terms = google_trends.load()
    names = tracking.topics(cfg)
    try:
        updated = json.loads(google_trends.OUT.read_text())["updated"]
    except (OSError, ValueError, KeyError):
        updated = ""
    return {"updated": updated, "terms": [{**t, "followed": next((n for n in names if google_trends.for_name(n, [t])), "")} for t in terms]}


def social_summary():
    """What the dashboard shows about social sharing: counts, the shared posts per network (newest first), the last error."""
    try:
        st = json.loads((ROOT / "data" / "social.json").read_text())
    except (OSError, ValueError):
        return {}
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    items = []
    for wp_id, v in st.get("shared", {}).items():
        for p in v.get("platforms", []):
            p = p if isinstance(p, dict) else {"platform": p, "url": ""}
            items.append({"platform": p["platform"], "title": v.get("title", ""), "link": v.get("link", ""), "url": p.get("url", ""), "at": v.get("at", "")})
    items.sort(key=lambda i: i["at"], reverse=True)
    now = datetime.now(timezone.utc)
    sset = social_post.settings(cfg)
    per = {p: [social_post.today_count(st, p, now), sset["platform_caps"].get(p, sset["daily_cap"])] for p in sset["platforms"]}
    return {"today": per, "shared_today": len([t for t in st.get("log", []) if t[:10] == today]), "shared_total": len(st.get("shared", {})), "items": items[:300],
            "last_title": items[0]["title"] if items else "", "last_at": items[0]["at"] if items else "", "error": st.get("error", ""), "missing": st.get("missing", []), "times": social_times()}


def writers():
    """Which writer secrets exist. Only workflows that pass HAS_CLAUDE1.. know; other runs reuse the last answer."""
    f = ROOT / "data" / "writers.json"
    keys = {"claude1": "HAS_CLAUDE1", "claude2": "HAS_CLAUDE2", "claude3": "HAS_CLAUDE3", "codex": "HAS_CODEX"}
    if all(os.environ.get(v) in ("true", "false") for v in keys.values()):
        w = {k: os.environ[v] == "true" for k, v in keys.items()}
        f.write_text(json.dumps(w, indent=2) + "\n")
        return w
    return json.loads(f.read_text()) if f.exists() else None


usage_file = ROOT / "data" / "usage.json"
usage = json.loads(usage_file.read_text()) if usage_file.exists() else {}
stories = group(leads)
# Only recent stories travel inside the page; older ones (the Archive) are one extra file the browser loads when the Archive is opened.
_hours = int(cfg.get("dashboard_hours", 48)) + 24
_cut = (datetime.now(timezone.utc) - timedelta(hours=_hours)).strftime("%Y-%m-%dT%H:%M:%S")
stories_full = stories
archive = [x for x in stories if (x.get("published") or "") < _cut]
stories_all = len(stories)
stories = [x for x in stories if (x.get("published") or "") >= _cut]
data = {
    "country": cfg["country"],
    "repo": os.environ.get("GITHUB_REPOSITORY", "MirzaNumanBaig/Researcher-agents"),
    "site": {"name": (cfg.get("site") or {}).get("name", ""), "url": (cfg.get("site") or {}).get("url", "")},
    "wp_status": cfg.get("wp_default_status", "pending"),
    "auto_send": cfg.get("auto_send", True),
    "ai_images": cfg.get("ai_images", True),
    "timezone": cfg.get("timezone", "UTC"),
    "dashboard_hours": cfg.get("dashboard_hours", 48),
    "keep_days": cfg.get("keep_days", 30),
    "interval_hours": cfg.get("interval_hours", 3),
    "last_run": usage.get("last_run"),
    "profiles": cfg.get("profiles", {}),
    "runs_this_month": usage.get(datetime.now(timezone.utc).strftime("%Y-%m"), 0),
    "lead_count": len(leads),
    "articles": [lean(a) for a in read_articles()],
    "writers": writers(),
    "celebrities": tracking.topics(cfg),          # people + tracked films (a film is followed like a person)
    "movies_tracked": cfg.get("movies", []),
    "social": {**{"enabled": False, "platforms": ["pinterest", "threads"], "daily_cap": 30, "min_gap_minutes": 12, "per_run": 5, "since": ""}, **(cfg.get("social") or {}), **social_summary()},
    "countries": cfg.get("countries", {}),   # name -> Australia / UK / Norway / Denmark / Canada / USA / Other (agents/countries.py)
    "new": [n for n in tracking.topics(cfg) if tracking.is_new(cfg, n)],   # added by Find trending / weekly film step in the last 7 days
    "paused": bool(cfg.get("paused")),
    "updated": datetime.now(timezone.utc).isoformat(),
    "leads": stories,
    "archive_count": len(archive), "archive_file": "archive.json", "story_count": stories_all,
    "wp": json.loads((ROOT / "data" / "wp_sync.json").read_text()) if (ROOT / "data" / "wp_sync.json").exists() else None,
    "movies": json.loads((ROOT / "data" / "movies.json").read_text()) if (ROOT / "data" / "movies.json").exists() else None,    # Movies view
    "trends": trends_summary(cfg),                         # Trends view: Google's trending searches, marked when we follow the person or film
    "neurons": usage_stats.neuron_summary(ROOT, cfg),       # Usage view: Cloudflare neuron estimates per account
    "claude_usage": usage_stats.claude_summary(ROOT),       # Usage view: Claude tokens spent on writing articles
}

TEMPLATE = (Path(__file__).parent / "dashboard_template.html").read_text()

site_name = data["site"]["name"].strip()
title = (site_name + " · " if site_name else "") + cfg["country"] + " Celebrity News"
page = (TEMPLATE.replace("__TITLE__", title).replace("__REPO__", data["repo"])
        .replace("__DATA__", json.dumps(data, ensure_ascii=False).replace("</", "<\\/")))
(ROOT / "data" / "stories.json").write_text(json.dumps(stories_full, indent=2, ensure_ascii=False))  # read by the MCP server
# Read live by the dashboard (GitHub API), so it shows new articles and WordPress status without waiting for Pages.
(ROOT / "data" / "articles.json").write_text(json.dumps(data["articles"], indent=2, ensure_ascii=False) + "\n")
(ROOT / "docs").mkdir(exist_ok=True)
_arch = json.dumps(archive, ensure_ascii=False, separators=(",", ":"))
if not (ROOT / "docs" / "archive.json").exists() or (ROOT / "docs" / "archive.json").read_text() != _arch:
    (ROOT / "docs" / "archive.json").write_text(_arch)
out = ROOT / "docs" / "index.html"
# Skip the write when only the "updated" time changed, so hourly no-op runs do not make a commit.
STAMP = re.compile(r'"updated": "[^"]*"')
if out.exists() and STAMP.sub("", out.read_text()) == STAMP.sub("", page):
    print("dashboard unchanged")
else:
    out.write_text(page)
    print("dashboard built")
