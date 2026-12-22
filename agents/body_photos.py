"""Put a credited Wikimedia Commons photo under every `<!-- photo: Name -->` marker in keyword guides (articles/*-kw-*.md) and in news articles
(the writer puts 1-2 markers under `##` headings; write-articles.yml runs this on articles not sent yet).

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
MARK_ANY = re.compile(r"^<!-- photo: .+? -->", re.M)


def fits(p):
    """Does the whole head fit a 3:2 crop? Needs the detected face width; photos without face data fit only when landscape."""
    w, h, f = p.get("width") or 0, p.get("height") or 0, p.get("face")
    if not (w and h):
        return True
    if not f:
        return w >= h
    return min(h, w / 1.5) >= 1.8 * f * w


def figure(name, p):
    src = p.get("thumb") or p["url"]
    fit = "cover" if fits(p) else "contain;background:#111"  # a tight portrait is shown whole, with side bars, never cut through the face
    pos = "50% 10%" if (p.get("height") or 0) > 1.1 * (p.get("width") or 1) else "50% 25%"  # in a tall photo the face is in the upper part
    e = html.escape
    who = f'<a href="{e(p["author_url"])}" rel="noopener">{e(p.get("author") or "Wikimedia Commons contributor")}</a>' if p.get("author_url") else e(p.get("author") or "Wikimedia Commons contributor")
    via = "Openverse" if p.get("source") == "openverse" else "Wikimedia Commons"
    credit = f'Photo: {who}, <a href="{e(p.get("license_url") or p["page"])}" rel="noopener">{e(p["license"])}</a>, via <a href="{e(p["page"])}" rel="noopener">{via}</a>'
    return (f'<figure class="mc-person" style="margin:1em 0"><img src="{e(src)}" alt="{e(name)}" loading="lazy" style="display:block;width:100%;height:auto;aspect-ratio:3/2;object-fit:{fit};object-position:{pos};border-radius:6px">'
            f'<figcaption style="font-size:12px;color:#666">{e(name)}. {credit}</figcaption></figure>\n')


def search_commons(name):
    """Free-licence Commons photos whose title or description names `name` (a person, place or venue), for names the pool has nothing for."""
    import commons_photos as cp
    try:
        d = cp.api(cp.COMMONS, action="query", generator="search", gsrnamespace=6, gsrsearch=name, gsrlimit=12, prop="imageinfo",
                   iiprop="url|size|mime|extmetadata", iiurlwidth=1280, iiextmetadatafilter=cp.META_FIELDS)
    except Exception as e:
        print(f"  Commons search failed for {name}: {e}", file=sys.stderr)
        return []
    out = []
    for page in (d.get("query") or {}).get("pages", []):
        ph = cp.parse_photo(page)
        if ph and cp.mentions(name, ph):
            out.append(ph)
    return out


def pick(name, sheet, ban, used):
    """A credited free-licence photo for `name` that this article does not show yet (`used`: photo pages already in it, the featured one too).
    Pool first (Commons and Openverse, CC0/PD/CC BY/CC BY-SA, face-checked), then a Commons search."""
    photos = [p for p in (sheet.get(name) or {}).get("photos") or [] if p.get("file") not in ban and p.get("page") not in used]
    photos.sort(key=lambda p: not fits(p))  # a photo whose face fits the 3:2 frame comes first (stable: pool order otherwise)
    if not photos:
        photos = [p for p in search_commons(name) if p.get("file") not in ban and p.get("page") not in used]
    return photos[0] if photos else None


def add_markers(text):
    """News articles (owner 2026-12-20: every post has photos in the body): when the writer put no photo marker, put one for the article's
    person under the first `##` heading, and one under the last content heading before Sources when the body has 4 or more sections."""
    if MARK_ANY.search(text):
        return text
    front, body = text.split("\n---", 1)
    m = re.search(r'^celebrity: ?"?(.*?)"?\s*$', front, re.M)
    if not m or not m.group(1):
        return text
    heads = [h for h in re.finditer(r"^## (.+)$", body, re.M) if not re.match(r"(sources|frequently asked|faq)", h.group(1), re.I)]
    if not heads:
        return text
    for h in reversed([heads[0]] + ([heads[-1]] if len(heads) >= 4 else [])):
        body = body[:h.end()] + f"\n\n<!-- photo: {m.group(1)} -->" + body[h.end():]
    return front + "\n---" + body


def fill(text, sheet, ban):
    front = text.split("\n---", 1)[0]
    used = set(re.findall(r'https?://[^"\s<>\\]+', html.unescape(re.search(r"^image_credit:.*$", front, re.M).group(0)) if re.search(r"^image_credit:.*$", front, re.M) else ""))
    used |= set(re.findall(r'via <a href="([^"]+)"', text))  # photos already in the body
    missing = []

    def sub(mm):
        p = pick(mm.group(1).strip(), sheet, ban, used)
        if not p:
            missing.append(mm.group(1).strip())
            return mm.group(0)
        used.add(p["page"])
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
        if "-kw-" not in f.name:
            text = add_markers(text)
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
