"""Put a credited open-licence photo under every `<!-- photo: Name -->` marker in keyword guides (articles/*-kw-*.md).

Photos come from data/character-sheet.json (character_sheet.py adds the `people:` of keyword guides to its search), so every picture has
already passed the licence rules (CC0, public domain, CC BY, CC BY-SA) and the one-clear-face check. data/photo_blocklist.json is honoured.
The marker stays in the file followed by the <figure>, so a second run skips it; a person with no free photo keeps only the marker
(it is an HTML comment, invisible on the site) and is retried on the next run.
Run: python agents/body_photos.py [articles/....md ...]
"""
import html
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MARK = re.compile(r"^<!-- photo: (.+?) -->\n(?!<figure)", re.M)


def figure(name, p):
    src = p.get("thumb") or p["url"]
    e = html.escape
    who = f'<a href="{e(p["author_url"])}" rel="noopener">{e(p.get("author") or "Wikimedia Commons contributor")}</a>' if p.get("author_url") else e(p.get("author") or "Wikimedia Commons contributor")
    via = "Openverse" if p.get("source") == "openverse" else "Wikimedia Commons"
    credit = f'Photo: {who}, <a href="{e(p.get("license_url") or p["page"])}" rel="noopener">{e(p["license"])}</a>, via <a href="{e(p["page"])}" rel="noopener">{via}</a>'
    return (f'<figure class="mc-person" style="margin:1em 0"><img src="{e(src)}" alt="{e(name)}" loading="lazy" style="display:block;width:100%;height:auto;aspect-ratio:3/2;object-fit:cover;object-position:50% 25%;border-radius:6px">'
            f'<figcaption style="font-size:12px;color:#666">{e(name)}. {credit}</figcaption></figure>\n')


def pick(name, sheet, ban, featured_name):
    photos = [p for p in (sheet.get(name) or {}).get("photos") or [] if p.get("file") not in ban]
    if name == featured_name and len(photos) > 1:
        photos = photos[1:]  # the best one is usually the featured image: show a different picture in the body
    return photos[0] if photos else None


def fill(text, sheet, ban):
    front = text.split("\n---", 1)[0]
    m = re.search(r'^celebrity: ?"?(.*?)"?\s*$', front, re.M)
    featured = m.group(1) if m else ""
    missing = []

    def sub(mm):
        p = pick(mm.group(1).strip(), sheet, ban, featured)
        if not p:
            missing.append(mm.group(1).strip())
            return mm.group(0)
        return mm.group(0) + figure(mm.group(1).strip(), p)

    return MARK.sub(sub, text), missing


def main(paths):
    sheet = json.loads((ROOT / "data" / "character-sheet.json").read_text())
    try:
        ban = set(json.loads((ROOT / "data" / "photo_blocklist.json").read_text()).get("files", []))
    except (OSError, ValueError):
        ban = set()
    for f in paths or sorted((ROOT / "articles").glob("*-kw-*.md")):
        f = Path(f)
        text = f.read_text()
        new, missing = fill(text, sheet, ban)
        if new != text:
            if re.search(r"^status: ?sent\s*$", new.split("\n---", 1)[0], re.M):  # already on the site: publish_wordpress.py updates the live post
                new = re.sub(r"^update_pending: ?.*$\n?", "", new, count=1, flags=re.M).replace("\n---", '\nupdate_pending: "1"\n---', 1)
            f.write_text(new)
            print(f"{f.name}: photos added; no free photo yet for: {', '.join(missing) or 'nobody'}")
        elif missing:
            print(f"{f.name}: no free photo yet for: {', '.join(missing)}")


if __name__ == "__main__":
    main(sys.argv[1:])
