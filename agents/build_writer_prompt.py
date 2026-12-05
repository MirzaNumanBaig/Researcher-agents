"""Build ONE self-contained prompt for the article writer (standard library only).

  python agents/build_writer_prompt.py --brief B --sources S --links L --article A --wp-status W --celebrity C --batch X > prompt.md

Why: the writer used to spend about 7 turns reading files, and every turn re-sends the whole conversation (that is the big "cached tokens"
number in the dashboard's Usage tab). Everything it needs is put in the first message instead: the instructions, the four writing skills,
the site's category and tag names, the celebrity's profile, the brief, the link menu and the downloaded sources. It then needs 1-2 turns.
Nothing is shortened: the same text the writer used to read is in the prompt. Missing files are skipped quietly."""
import argparse
import json
import re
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


def build(a):
    parts = [
        "Everything you need is in this message: the instructions, the writing skills, the site's categories and tags, the profile, the brief, "
        "the link menu and the downloaded source texts. Do NOT read other files and do not browse. Where the instructions say to read a skill "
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
    old = _read(a.article)
    if old:
        parts.append("# EXISTING ARTICLE FILE (rewrite request: follow its rewrite_note)\n\n" + old)
    text = "\n\n".join(p for p in parts if p.strip())
    raw = text.encode("utf-8")
    if len(raw) > LIMIT:  # a runner environment variable holds at most 128 KB; the sources are the only long part, so cut their tail
        text = raw[:LIMIT].decode("utf-8", "ignore") + "\n\n[The rest of the source texts was cut to fit.]"
    return text


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    for k in ("brief", "sources", "links", "article", "wp-status", "celebrity", "batch"):
        ap.add_argument("--" + k, default="")
    print(build(ap.parse_args()))
