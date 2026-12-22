"""Build ONE self-contained prompt for the article writer (standard library only).

  python agents/build_writer_prompt.py --brief B --sources S --links L --article A --wp-status W --celebrity C --batch X > prompt.md

Why: the writer used to spend about 7 turns reading files, and every turn re-sends the whole conversation (that is the big "cached tokens"
number in the dashboard's Usage tab). Everything it needs is put in the first message instead: the instructions, the four writing skills,
the site's category and tag names, the celebrity's profile, the brief, the link menu and the downloaded sources. It then needs 1-2 turns.
Nothing is shortened: the same text the writer used to read is in the prompt. Missing files are skipped quietly."""
import argparse
import json
import re
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIMIT = 120_000  # bytes
SKILLS = ("celebrity-feature-writing", "geo-aeo-writing", "linking", "humanizer")


def _read(path):
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def _body(text):
    """A skill file without its YAML front matter."""
    return re.sub(r"\A---\n.*?\n---\n", "", text, count=1, flags=re.S).strip()


def _site():
    try:
        w = json.loads(_read(ROOT / "data" / "wp_site.json"))
    except ValueError:
        return ""
    cats = ", ".join(c.get("name", "") for c in w.get("categories", []) if c.get("name"))
    tags = ", ".join(t.get("name", "") for t in w.get("tags", []) if t.get("name"))
    return f"Categories: {cats}\n\nTags: {tags}"


def _profile(celebrity):
    try:
        c = json.loads(_read(ROOT / "config.json"))
    except ValueError:
        return ""
    p = (c.get("profiles") or {}).get(celebrity) or {}
    p = {k: v for k, v in p.items() if v and k not in ("photo", "photo_credit")}
    return f"Country: {c.get('country', '')}. Site: {(c.get('site') or {}).get('name', '')}.\nProfile of {celebrity}: {json.dumps(p)}"


NOBROWSE = "Do not browse."
WEB = ("The downloaded sources for this story are thin (only one readable page). You SHOULD use WebSearch (and WebFetch to read the best hit), at most 3 calls in total, "
       "to find and read one or two more reputable outlets on the SAME news (broadcaster, trade press, the studio's or brand's own release). "
       "Only facts you actually read may go in; add those pages to `sources`. If the first search finds nothing useful, stop searching and write from what you have.")
UPDATE = ("This is an UPDATE of an article that is ALREADY LIVE (its current text is at the end of the sources below). Since it was published, more outlets covered the same news. "
          "Do not read other files; if you need to overwrite the file, Read that one path first (a file must be read before it can be overwritten), then Write the improved full article to the same path in the usual format with `status: pending`. "
          "Keep the headline's meaning, the `focus_keyword` and the `permalink`; keep every fact that is still right; add only NEW verified facts from the sources and attribute them. "
          "Directly under the Quick summary add one short italic line: *Updated {today}: <what is new>.* The update may be longer than 800 words when the new outlets add real facts: cover every outlet (no length limit, no padding). Keep the `<!-- photo: Full Name -->` lines for the people in the story. "
          "If the sources contain nothing new and worth adding, write the file with `status: skipped` and a one-line `skip_reason:` instead (or simply stop without writing); the live version stays as it is.")
CHECKLIST = """# FINAL CHECKLIST (check before you save; each item failed in recent articles)
1. `focus_keyword` (2-4 words) appears word for word in: `seo_title`, `seo_description`, the FIRST paragraph of the body (the lead right after the Quick summary), one `##` heading and `permalink`.
2. Body is 600-800 words (never above 850).
3. Internal links: 2 to 4 from the link menu. When the menu lists earlier posts about this person that fit the story, link 1 or 2 of them where they help the reader (descriptive anchor text, never "click here"); skip any that do not fit.
4. Every named person linked once at first mention, only with URLs from the link menu. No em dashes. `status: pending`. One Write call.
5. At least 2 `gap_items` (what the article adds beyond the outlets), each with a source URL that is also in `sources`; otherwise `status: skipped`.
6. Every paragraph or bullet with a 2+ digit number, money, a percentage or a quotation has a markdown link to its source in that same paragraph.
7. Two `<!-- photo: Full Name -->` lines under two different `##` headings, each naming a PERSON the article is about (never a place)."""


def build(a):
    parts = [
        "Everything you need is in this message: the instructions, the writing skills, the site's categories and tags, the profile, the brief, "
        "the link menu and the downloaded source texts. Do NOT read other files. " + ("Web tools are allowed for this one, see the next paragraph." if a.web else NOBROWSE) + " Where the instructions say to read a skill "
        "file, `data/wp_site.json`, `config.json`, the brief, the sources file or the links file, use the copy below instead. "
        "Work in the fewest turns possible: plan in your head, then save the finished article with ONE Write call to the path given, and stop. "
        "(Only if that file already exists with `status: rewrite`, Read it first, then Write the new version.)",
        f"Article path: {a.article}\nwp_status to use: {a.wp_status}\nCelebrity: {a.celebrity}   Batch: {a.batch}\nBrief file: {a.brief}",
        "# INSTRUCTIONS (prompts/article.md)\n\n" + _read(ROOT / "prompts" / "article.md"),
    ]
    for s in SKILLS:
        parts.append(f"# SKILL: {s}\n\n" + _body(_read(ROOT / ".claude" / "skills" / s / "SKILL.md")))
    parts += [
        "# SITE (replaces data/wp_site.json and config.json; choose categories and tags only from these names)\n\n" + _site() + "\n\n" + _profile(a.celebrity),
        "# BRIEF\n\n" + _read(a.brief),
        "# LINK MENU\n\n" + _read(a.links),
        "# SOURCE TEXTS\n\n" + _read(a.sources),
    ]
    if a.web:
        parts.insert(1, WEB)
    if a.update:
        parts.insert(1, UPDATE.format(today=datetime.now(timezone.utc).strftime("%-d %B %Y")))
    old = _read(a.article)
    if old:
        parts.append("# EXISTING ARTICLE FILE (" + ("live version to update" if a.update else "rewrite request: follow its rewrite_note") + ")\n\n" + old)
    text = "\n\n".join(p for p in parts if p.strip())
    raw = text.encode("utf-8")
    if len(raw) > LIMIT - len(CHECKLIST) - 200:  # a runner environment variable holds at most 128 KB; the sources are the only long part, so cut their tail
        text = raw[:LIMIT - len(CHECKLIST) - 200].decode("utf-8", "ignore") + "\n\n[The rest of the source texts was cut to fit.]"
    return text + "\n\n" + CHECKLIST


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    for k in ("brief", "sources", "links", "article", "wp-status", "celebrity", "batch"):
        ap.add_argument("--" + k, default="")
    ap.add_argument("--web", action="store_true")
    ap.add_argument("--update", action="store_true")
    print(build(ap.parse_args()))
