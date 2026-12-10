"""Check a freshly written article against the house rules and print warnings (never blocks the pipeline).

usage: check_article.py articles/<file>.md [more files...]
Checks: front matter, Quick summary first, word count (600-800 target, 450 floor), FAQ, sources, external link for the subject,
internal links, no em dashes. Prints ::warning:: lines that show up in the GitHub Actions log.
"""
import json
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent


def front_list(front, key):
    """The '  - item' lines under `key:` in the front matter."""
    m = re.search(rf"^{key}:\s*\n((?:\s+- .*\n?)+)", front, re.M)
    return [re.sub(r'^\s+- "?|"?\s*$', "", line) for line in m.group(1).splitlines()] if m else []


def plain(text):
    """Lower-case readable text: no tags, no link URLs, hyphens as spaces (so "highest-paid" matches "highest paid")."""
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", re.sub(r"<[^>]+>", " ", text))
    return re.sub(r"\s+", " ", text.replace("&#39;", "'").replace("’", "'").replace("-", " ").lower())


def keyword_problems(front, main):
    """Every keyword of the group must be in the outline (front matter `outline`) and in the body text."""
    keywords, outline = front_list(front, "keywords"), plain(" | ".join(front_list(front, "outline")))
    body = plain(main)
    out = []
    if not outline:
        out.append("no outline in the front matter")
    for k in keywords:
        k2 = plain(k).strip()
        if k2 not in body:
            out.append(f"keyword missing from the body: {k}")
        if outline and k2 not in outline:
            out.append(f"keyword missing from the outline: {k}")
    return out


def check(path):
    text = Path(path).read_text()
    if not text.startswith("---"):
        return ["no front matter"]
    front, _, body = text[3:].partition("\n---")
    if re.search(r"^status: ?skipped", front, re.M):
        return []
    cfg = json.loads((ROOT / "config.json").read_text())
    site_host = urlparse((cfg.get("site") or {}).get("url", "")).netloc
    celeb = (re.search(r'^celebrity: ?"?(.*?)"?\s*$', front, re.M) or [None, ""])[1]
    problems = []
    main = body.split("## Sources")[0]
    words = len(re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", re.sub(r"<[^>]+>", " ", main)).split())
    keyword_guide = bool(re.search(r"^keywords:", front, re.M))
    if keyword_guide:  # long-form keyword guide (prompts/keyword_article.md): every keyword in the outline and the body, no word cap
        problems += keyword_problems(front, main)
        if words < 1500:
            problems.append(f"only {words} words (a keyword guide should be 1500+)")
    elif words < 450:
        problems.append(f"only {words} words (target 600-800, never under 450)")
    elif words < 600 or words > 800:
        problems.append(f"{words} words (target 600-800)")
    if not body.lstrip().startswith("**Quick summary**"):
        problems.append("body does not open with the Quick summary")
    if "## Frequently asked questions" not in body:
        problems.append("no FAQ section")
    if "## Sources" not in body:
        problems.append("no Sources section")
    links = re.findall(r"\[[^\]]+\]\((https?://[^)\s]+)\)", main) + re.findall(r'href="(https?://[^"]+)"', main)
    internal = [u for u in links if site_host and urlparse(u).netloc == site_host]
    external = [u for u in links if u not in internal]
    own_site = urlparse(((cfg.get("profiles") or {}).get(celeb) or {}).get("website", "")).netloc
    slug = celeb.replace(" ", "_").lower()
    person_links = [u for u in external if ("wikipedia.org/wiki/" in u and slug in u.lower()) or "imdb.com/name/" in u or (own_site and own_site in u)]
    if celeb and not person_links:
        problems.append(f"no external link to {celeb} (Wikipedia, official site or similar)")
    if len(internal) < 1:
        problems.append("no internal links to the site")
    elif len(internal) > 5 and not keyword_guide:
        problems.append(f"{len(internal)} internal links (use 2 to 4)")
    seo = {k: (re.search(rf'^{k}: ?"?(.*?)"?\s*$', front, re.M) or [None, ""])[1].strip() for k in ("seo_title", "seo_description", "focus_keyword", "permalink")}
    kw = seo["focus_keyword"].lower()
    if not all(seo.values()):
        problems.append("Rank Math fields missing (seo_title, seo_description, focus_keyword, permalink)")
    else:
        if not 30 <= len(seo["seo_title"]) <= 60:
            problems.append(f"seo_title is {len(seo['seo_title'])} characters (use 50-60)")
        if not 100 <= len(seo["seo_description"]) <= 160:
            problems.append(f"seo_description is {len(seo['seo_description'])} characters (use 120-155)")
        if kw not in seo["seo_title"].lower() or kw not in seo["seo_description"].lower():
            problems.append("focus_keyword is not in seo_title and seo_description")
        if kw not in main.lower()[:600]:
            problems.append("focus_keyword is not in the first paragraph")
        if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+){1,7}", seo["permalink"]) or not all(w in seo["permalink"] for w in re.sub(r"[^a-z0-9 ]", "", kw).split()[:2]):
            problems.append("permalink must be lowercase-hyphenated and contain the focus keyword")
    if "—" in body:
        problems.append("contains em dashes")
    return problems


def main():
    bad = 0
    for p in sys.argv[1:]:
        issues = check(p)
        for i in issues:
            print(f"::warning file={p}::{i}")
        bad += bool(issues)
        print(f"{p}: {'OK' if not issues else str(len(issues)) + ' issue(s)'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
