"""Build data/published.json from the article files that were sent to the site (status sent or removed: a trashed post still counts as published,
so a story that was removed on purpose is never written again). Run once; afterwards the publisher adds each new post itself.
Keeps entries that are already in the log (for example kept posts added by cleanup_duplicates.py)."""
import json
import re
from pathlib import Path

import publish_gate as g
from publish_wordpress import field, source_urls, split

ROOT = Path(__file__).resolve().parent.parent


def main():
    try:
        posts = g.load_log()
    except (OSError, ValueError):
        posts = []
    have = {p["wp_id"] for p in posts}
    for f in sorted((ROOT / "articles").glob("*.md")):
        front = split(f.read_text())[0]
        wid = field(front, "wp_id")
        if field(front, "status") not in ("sent", "removed") or not wid.isdigit() or int(wid) in have:
            continue
        m = re.search(r"/([^/]+)/?$", field(front, "wp_link"))
        b = re.match(r"(\d{4}-\d{2}-\d{2}) (\d{2}):(\d{2})", field(front, "batch"))
        posts.append({"slug": g.clean_slug(field(front, "permalink")) or (m.group(1) if m else ""), "title": field(front, "title"),
                      "entity": field(front, "celebrity"), "focus": field(front, "focus_keyword"), "sources": source_urls(front),
                      "wp_id": int(wid), "time": f"{b.group(1)}T{b.group(2)}:{b.group(3)}:00Z" if b else ""})
    g.save_log(sorted(posts, key=lambda p: p["time"]))
    print(f"data/published.json: {len(posts)} posts")


if __name__ == "__main__":
    main()
