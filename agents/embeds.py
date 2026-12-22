"""Finds an official social post (the celebrity's own, or a studio/streamer's) in the articles a story is based on, so the post can embed it.

The embed shows the ORIGINAL picture on the platform it was published on, with the owner's name and link; nothing is copied or re-hosted.
Accepted accounts: the celebrity's `profiles` (instagram / x), `config.json` `embed_accounts`, or an account whose display name in the outlet's embed
is a person or outlet the article itself names (e.g. the spouse in a wedding story, or the magazine that broke it), never a fan/update account.
Body images are these embeds first (newest post first, so a wedding story shows the wedding photos), free-licence person photos second.
find_all(sources, celebrity, body) -> up to MAX_EMBEDS [{"kind": "x"|"instagram", "url": ..., "who": ...}], newest first. find() -> the first or None.
Run by publish_wordpress.py when it sends an article or updates a live one.
"""
import json
import re
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MAX_PAGES = 6
MAX_EMBEDS = 3
NOT_OFFICIAL = re.compile(r"\b(fan|fans|fanpage|daily|updates?|edits?|archive|source|stan|news ?feed|club)\b", re.I)
IG_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"


def handles(celebrity):
    cfg = json.loads((ROOT / "config.json").read_text())
    prof = (cfg.get("profiles") or {}).get(celebrity) or {}
    names = {urllib.parse.urlparse(prof.get(k) or "").path.strip("/").split("/")[0].lower() for k in ("instagram", "x")}
    names |= {h.lower().lstrip("@") for h in cfg.get("embed_accounts", [])}
    return {n for n in names if n}


def _named(display, body):
    """The account's display name is a person or outlet the article names (two words or more, not a fan or update account)."""
    display = re.sub(r"\s+", " ", re.sub(r"<[^>]+>|&[a-z#0-9]+;", " ", display or "")).strip(" -\u2014")
    if len(display.split()) < 2 or NOT_OFFICIAL.search(display) or not body:
        return ""
    return display if display.lower() in re.sub(r"\s+", " ", body).lower() else ""


def posted_ms(embed):
    """When the post was made, from its id (X ids and Instagram shortcodes carry a timestamp); 0 if unknown."""
    try:
        if embed["kind"] == "x":
            return (int(embed["url"].rstrip("/").split("/")[-1]) >> 22) + 1288834974657
        code = embed["url"].rstrip("/").split("/")[-1][:11]
        n = 0
        for c in code:
            n = n * 64 + IG_ALPHABET.index(c)
        return (n >> 23) + 1314220021721
    except (ValueError, IndexError, KeyError):
        return 0


def scan_all(page, ok, body=""):
    page = page.replace("\\/", "/")
    hits = []
    for blk in re.finditer(r"<blockquote[^>]*twitter-tweet.*?</blockquote>", page, re.S | re.I):
        text = blk.group(0)
        m = re.search(r"https?://(?:www\.)?(?:x|twitter)\.com/([A-Za-z0-9_]+)/status/(\d+)", text)
        name = re.search(r"(?:&mdash;|\u2014|--)\s*([^(<]{2,60})\(@([A-Za-z0-9_]+)\)", text)
        if m and (m.group(1).lower() in ok or (name and name.group(2).lower() == m.group(1).lower() and _named(name.group(1), body))):
            hits.append({"kind": "x", "url": f"https://x.com/{m.group(1)}/status/{m.group(2)}", "who": (name.group(1).strip() if name else "") or "@" + m.group(1)})
    for m in re.finditer(r"https?://(?:www\.)?(?:x|twitter)\.com/([A-Za-z0-9_]+)/status/(\d+)", page):  # a bare link to the person's own post
        if m.group(1).lower() in ok:
            hits.append({"kind": "x", "url": f"https://x.com/{m.group(1)}/status/{m.group(2)}", "who": "@" + m.group(1)})
    for blk in re.finditer(r"<blockquote[^>]*instagram-media.*?</blockquote>", page, re.S | re.I):
        text = blk.group(0)
        link = re.search(r"https?://(?:www\.)?instagram\.com/(?:[A-Za-z0-9_.]+/)?(p|reel)/([A-Za-z0-9_-]+)", text)
        if not link:
            continue
        handles_in = {h.lower() for h in re.findall(r"@([A-Za-z0-9_.]+)", text)}
        shared = re.search(r"shared by\s*([^(<]{2,60})\(@([A-Za-z0-9_.]+)\)", text, re.I)
        who = (shared.group(1).strip() if shared else "") or next(iter(handles_in & ok), "")
        if handles_in & ok or (shared and _named(shared.group(1), body)):
            hits.append({"kind": "instagram", "url": f"https://www.instagram.com/{link.group(1)}/{link.group(2)}/", "who": who})
    for m in re.finditer(r"https?://(?:www\.)?instagram\.com/(?:[A-Za-z0-9_.]+/)?(p|reel)/([A-Za-z0-9_-]{6,})", page):
        # a post the outlet links or embeds by script: its account must appear right next to it and be the person's own (handle = a name the article uses)
        near = page[max(0, m.start() - 600):m.end() + 600]
        for h in re.findall(r"(?:@|instagram\.com/)([A-Za-z0-9_.]{3,30})\b", near):
            if h.lower() in ("p", "reel", "explore", "accounts") or not (h.lower() in ok or _handle_is_named(h, body)):
                continue
            hits.append({"kind": "instagram", "url": f"https://www.instagram.com/{m.group(1)}/{m.group(2)}/", "who": "@" + h})
            break
    seen = set()
    return [h for h in hits if not (h["url"] in seen or seen.add(h["url"]))]


def _handle_is_named(handle, body):
    """@taylormomsen is the person the article calls Taylor Momsen: the handle, letters only, equals a two- or three-word name in the article."""
    key = re.sub(r"[^a-z]", "", handle.lower())
    if len(key) < 6 or not body:
        return False
    for name in set(re.findall(r"\b[A-Z][a-z]+(?: [A-Z][a-z]+){1,2}\b", body)):
        if re.sub(r"[^a-z]", "", name.lower()) == key and not NOT_OFFICIAL.search(name):
            return True
    return False


def scan(page, ok):
    hits = scan_all(page, ok)
    return hits[0] if hits else None


def newest(embeds, limit=MAX_EMBEDS):
    """De-duplicated, newest post first."""
    seen, out = set(), []
    for e in sorted(embeds, key=posted_ms, reverse=True):
        if e["url"] not in seen:
            seen.add(e["url"])
            out.append(e)
    return out[:limit]


def as_list(value):
    """The article's `embed` field: one embed (older articles) or a list."""
    if isinstance(value, str):
        try:
            value = json.loads(value or "null")
        except ValueError:
            return []
    if isinstance(value, dict):
        return [value]
    return [e for e in (value or []) if isinstance(e, dict) and e.get("url")]


def find_all(sources, celebrity, body=""):
    import fetch_sources as fs
    ok = handles(celebrity)
    hits = []
    for url in sources[:MAX_PAGES]:
        try:
            hits += scan_all(fs.get(fs.resolve(url)), ok, body)
        except Exception:
            continue
    return newest(hits)


def find(sources, celebrity, body=""):
    hits = find_all(sources, celebrity, body)
    return hits[0] if hits else None


def html(embed):
    who = re.sub(r"[<>\"&]", "", embed.get("who") or "")
    if embed["kind"] == "x":  # the platform's own embed markup; widgets.js turns it into the live post
        handle = embed["url"].split("/")[3]
        return (f'<blockquote class="twitter-tweet"><a href="{embed["url"].replace("https://x.com", "https://twitter.com")}">View the post by {who or "@" + handle} on X</a></blockquote>'
                '<script async src="https://platform.twitter.com/widgets.js"></script>')
    u = embed["url"]
    return (f'<blockquote class="instagram-media" data-instgrm-permalink="{u}?utm_source=ig_embed" data-instgrm-version="14" '
            f'style="max-width:540px;width:100%"><a href="{u}">View this post{" by " + who if who else ""} on Instagram</a></blockquote>'
            '<script async src="//www.instagram.com/embed.js"></script>')


def insert(content_html, embed):
    """Put the embed after the first paragraph that follows the quick-summary list (end of the article if there is none)."""
    parts = content_html.split("</ul>", 1)
    if len(parts) == 2 and "</p>" in parts[1]:
        head, rest = parts[1].split("</p>", 1)
        return parts[0] + "</ul>" + head + "</p>\n" + html(embed) + rest
    return content_html + "\n" + html(embed)


def _code(embed):
    return embed["url"].rstrip("/").split("/")[-1]


def insert_all(content_html, embeds):
    """First embed after the summary paragraph, the others spread before later sections; embeds already in the content are not added twice."""
    todo = [e for e in as_list(embeds) if _code(e) not in content_html]
    if not todo:
        return content_html
    content_html = insert(content_html, todo[0])
    rest = todo[1:]
    if not rest:
        return content_html
    parts = re.split(r"(?=<h2\b)", content_html)
    heads = [i for i, p in enumerate(parts) if p.startswith("<h2") and not re.match(r"<h2[^>]*>\s*(Sources|What happens next)", p, re.I)]
    slots = heads[2::2] or heads[1:]
    for i, e in zip(slots, rest):  # before every second section, skipping the first two
        parts[i] = html(e) + "\n" + parts[i]
    left = rest[len(slots):]
    return "".join(parts) + "".join("\n" + html(e) for e in left)
