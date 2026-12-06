"""After the writer ran: stamp `outlets_n` on the article, and finish an UPDATE of a live post (standard library only).

  python agents/stamp_article.py <article.md> <brief.json> [--previous <copy of the live article>]

- outlets_n: how many different outlets the brief had when the article was written. pending_briefs.py compares it with the brief later to find live posts that deserve an update.
- --previous (an update): the writer replaced the file with a fresh article. If it is missing or `status: skipped`, the previous live version is put back unchanged.
  Otherwise the WordPress fields of the live post (wp_id, wp_link, picture, embed ...) are carried over, `status` goes back to `sent`, `update_pending: 1` tells
  publish_wordpress.py to change the live post's text, and `updates` counts the updates. Never raises: a problem here must not fail the job.
"""
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import outlets  # noqa: E402

CARRY = ("wp_id", "wp_link", "wp_synced", "wp_status", "wp_media_id", "wp_image", "image", "image_alt", "image_credit", "embed", "embed_checked", "outlets_n", "updates")


def split(text):
    m = re.match(r"---\n(.*?)\n---\n\n?(.*)", text, re.S)
    return (m.group(1), m.group(2)) if m else ("", text)


def field_line(front, key):
    m = re.search(rf"^{key}: ?.*$", front, re.M)
    return m.group(0) if m else ""


def value(front, key):
    m = re.search(rf"^{key}: ?(.*)$", front, re.M)
    v = m.group(1).strip() if m else ""
    return json.loads(v) if v.startswith('"') else v


def put(front, key, val):
    line = f"{key}: {val}"
    if re.search(rf"^{key}: ?.*$", front, re.M):
        return re.sub(rf"^{key}: ?.*$", lambda _: line, front, count=1, flags=re.M)
    return front + "\n" + line


def main(argv):
    article, brief = Path(argv[0]), Path(argv[1])
    prev = Path(argv[argv.index("--previous") + 1]) if "--previous" in argv else None
    previous = prev.read_text() if prev and prev.exists() else ""
    if not article.exists() or not article.read_text().strip():
        if previous:
            article.write_text(previous)
        return
    front, body = split(article.read_text())
    n = len(outlets.all_names(json.loads(brief.read_text()))) if brief.exists() else 0
    if value(front, "status") == "skipped":
        if previous:
            article.write_text(previous)  # nothing worth adding: the live version stays as it was
            print("update skipped by the writer; the live article is unchanged")
        return
    front = put(front, "outlets_n", n)
    if previous:
        pfront, _ = split(previous)
        for k in CARRY:
            if k != "outlets_n" and field_line(pfront, k):
                front = put(front, k, field_line(pfront, k).split(":", 1)[1].strip())
        front = put(front, "status", "sent")
        front = put(front, "update_pending", "1")
        front = put(front, "updates", int(value(pfront, "updates") or 0) + 1)
        front = put(front, "updated_at", datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
        front = re.sub(r"^seo_synced:.*\n?", "", front, flags=re.M)  # Rank Math fields are stored again after the update
        print(f"update stamped: {article.name} (outlets {n})")
    article.write_text(f"---\n{front}\n---\n\n{body}")


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except Exception as e:  # never fail the article job; an update that could not be finished must not leave a fresh unsent article behind (it would be sent as a duplicate post)
        print(f"stamp_article: {e}", file=sys.stderr)
        if "--previous" in sys.argv:
            try:
                Path(sys.argv[1]).write_text(Path(sys.argv[sys.argv.index("--previous") + 1]).read_text())
            except OSError:
                pass
