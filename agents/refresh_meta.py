"""Click-copy refresh of the Rank Math meta title/description of live posts (meta only; headline, text, URL never change).

  python agents/refresh_meta.py pick [--days 14] [--limit 12]   -> writes work/meta-refresh.md (the Claude prompt) and prints the count
  python agents/refresh_meta.py finish                          -> keeps valid edits, reverts bad ones, queues the Rank Math re-sync

Picks live (status sent, wp_synced publish) posts from the last N days that were not refreshed yet (`meta_click`), best click potential first:
the person is hot now (data/trending.json), is in a Google trend (data/google_trends.json), the post was shared on social, and it is fresh.
No Search Console data exists here, so this is a proxy for "top ranking". `finish` clears `seo_synced`; publish_wordpress.py then re-sends the meta.
"""
import json
import re
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT, LIST = ROOT / "work" / "meta-refresh.md", ROOT / "work" / "meta-refresh.json"


def load(p, default):
    try:
        return json.loads((ROOT / p).read_text())
    except (OSError, ValueError):
        return default


def get(front, key):
    m = re.search(rf"^{key}: ?(.*)$", front, re.M)
    v = m.group(1).strip() if m else ""
    return json.loads(v) if v.startswith('"') else v


def front_of(text):
    return text.split("\n---", 1)[0]


def pick(days, limit):
    hot = {p["name"].lower(): p.get("trend") or 0 for p in load("data/trending.json", {}).get("hot_now", [])}
    terms = " ".join(t["term"].lower() for t in load("data/google_trends.json", {}).get("terms", []))
    shared = set(load("data/social.json", {}).get("shared", {}))
    cutoff = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
    rows = []
    for f in (ROOT / "articles").glob("*.md"):
        front = front_of(f.read_text())
        if get(front, "status") != "sent" or get(front, "wp_synced") != "publish" or get(front, "meta_click") or f.name[:10] < cutoff:
            continue
        who = get(front, "celebrity").lower()
        score = (3 + min(hot[who] / 10, 3) if who in hot else 0) + (2 if who and who in terms else 0) + (1 if get(front, "wp_id") in shared else 0)
        rows.append((score, f.name, f))
    chosen = sorted(rows, key=lambda r: (-r[0], r[1]))[:limit]
    LIST.parent.mkdir(exist_ok=True)
    LIST.write_text(json.dumps([str(r[2].relative_to(ROOT)) for r in chosen]))
    skill = (ROOT / ".claude/skills/click-copy/SKILL.md").read_text()
    OUT.write_text(f"""Rewrite ONLY `seo_title` and `seo_description` in the front matter of each file below, following this skill exactly.
Read each article first so the hook is something it really delivers. Keep `focus_keyword` unchanged and inside both fields.
Do not touch any other line, the headline (`title`), the body or the permalink. Edit each file in place; if its current meta is already
strong, leave it. Never add facts that are not in the article.

{skill}

Files:
""" + "\n".join(f"- {p}" for p in json.loads(LIST.read_text())) + "\n")
    print(len(chosen))


def finish():
    for rel in json.loads(LIST.read_text()) if LIST.exists() else []:
        p = ROOT / rel
        text = p.read_text()
        front = front_of(text)
        t, d, kw = get(front, "seo_title"), get(front, "seo_description"), get(front, "focus_keyword").lower()
        old = subprocess.run(["git", "show", f"HEAD:{rel}"], cwd=ROOT, capture_output=True, text=True).stdout
        changed = bool(old) and (t, d) != (get(front_of(old), "seo_title"), get(front_of(old), "seo_description"))
        ok = 50 <= len(t) <= 60 and 120 <= len(d) <= 155 and kw in t.lower() and kw in d.lower() and "—" not in t + d
        if changed and not ok:
            p.write_text(old)  # bad edit: back to the original, and it is not retried
            text, changed = old, False
        text = re.sub(r"^seo_synced:.*\n", "", text, flags=re.M) if changed else text
        text = text.replace("\n---", "\nmeta_click: 1\n---", 1) if "meta_click:" not in front_of(text) else text
        p.write_text(text)
        print(("updated " if changed else "kept    ") + rel)


if __name__ == "__main__":
    if sys.argv[1] == "pick":
        a = sys.argv
        pick(int(a[a.index("--days") + 1]) if "--days" in a else 14, int(a[a.index("--limit") + 1]) if "--limit" in a else 12)
    else:
        finish()
