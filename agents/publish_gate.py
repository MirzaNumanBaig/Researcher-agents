"""Pre-publish gate: the ONE place that decides whether a new post may be created on the site (standard library only).

`Gate.can_publish(post)` is called by publish_wordpress.py before every create-post request, and nothing else may create posts
(publish_wordpress.wp() refuses the create endpoint). It fails closed: when the site or the published log cannot be read, nothing is published.

Rules (the number is reported in the log and in data/publish_report.md):
 1 same batch      another post accepted in this run covers the same main subject and event (the first is kept)
 2 slug exists     the slug exists on the site in ANY status (publish, draft, pending, future, private, trash), checked live
 3 site story      a post of the last 7 days (trash included) has the same story
 4 published log   data/published.json already has the same story, or one of the same source URLs
 5 slug changes    WordPress would change the slug (not a clean slug, or a "-2"/"-3" copy of an existing one)
 6 too thin        under `min_words` words (default 500) of body text, fewer than 2 independent sources, a source that says too little
 7 daily cap       `daily_cap` (default 15) posts were already created today
 0 unreadable      the site or the log could not be read (fail closed; retried on the next run)
Settings: config.json "gate": {min_words, min_sources, daily_cap, days}.

Same story = title similarity (Jaccard of the content words) of 0.6 or more, OR the same tracked person/film plus 2 or more shared event words,
OR the same focus keyword, OR slugs that differ only by a "-2"/"-3" ending. Titles alone cannot see every repeat (two angles of one interview), which is why
the source URLs are compared too (rule 4).
"""
import base64
import html
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import time
import urllib.request
from collections import namedtuple
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOG = ROOT / "data" / "published.json"
REPORT = ROOT / "data" / "publish_report.md"
ALL_STATUSES = "publish,draft,pending,future,private,trash"
DEFAULTS = {"min_words": 500, "min_sources": 2, "daily_cap": 15, "days": 7, "min_gap_items": 0, "fact_links": False, "slots_utc": [], "min_body_images": 0}
FACT = re.compile(r"[\u201c\"][^\u201d\"\n]{12,}[\u201d\"]|\$\s?\d|\d+(?:\.\d+)?\s?(?:%|per ?cent|million|billion)|\b\d{2,}\b", re.I)  # a quote or a figure that needs a source link

Decision = namedtuple("Decision", "ok rule reason permanent", defaults=(True, 0, "", False))

STOP = set("""a an the and or but of to in on at for from by with as is are was were be been being it its this that these those he she they his her their
him them has have had do does did will would could should can may might must not no than then so if about into over after before up out off per via
says said say reveals revealed reveal gets got get new first latest star stars news report reports reportedly just more most one two all""".split())
SOURCES_HEAD = re.compile(r"^#{2,4}\s*Sources?\b.*$", re.M | re.I)
GIVE_AWAY = re.compile(r"extent of what (the|its|their|this) (source|report|article|outlet|caption)|no further details|nothing more (is|was) (known|said|reported)|"
                       r"only (a )?(one-line|short) (caption|mention)", re.I)
HEDGE = re.compile(r"(source|report|article|outlet|caption) (does not|doesn't|did not|didn't) (say|specify|provide|give|detail|reveal)", re.I)
REFERENCE = {"wikipedia.org", "wikimedia.org", "wikidata.org", "imdb.com"}  # background pages, not independent reporting


# ---------- text helpers ----------

def plain(s):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html.unescape(s or ""))).strip()


def tokens(text):
    """Content words of a headline: lower case, possessives and punctuation removed, stop words dropped, a plural 's' folded."""
    words = re.findall(r"[a-z0-9]+", re.sub(r"['\u2019]s\b", "", plain(text).lower()))
    return {w[:-1] if len(w) > 4 and w.endswith("s") else w for w in words if w not in STOP and len(w) > 1}


def slug_base(slug):
    return re.sub(r"-\d{1,2}$", "", slug or "")


def clean_slug(text):
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")


def norm_url(u):
    """Same page, however it was written: no scheme, www, query, fragment, trailing slash."""
    p = urllib.parse.urlsplit((u or "").strip().lower())
    return (p.netloc.removeprefix("www.") + p.path.rstrip("/")) if p.netloc else ""


def domain(u):
    d = urllib.parse.urlsplit((u or "").strip().lower()).netloc.removeprefix("www.")
    parts = d.split(".")
    return ".".join(parts[-3:] if len(parts) > 2 and parts[-2] in ("co", "com", "org", "net") else parts[-2:])


def body_text(body):
    """The article text that counts as content: no Sources section, no link addresses, no raw HTML."""
    m = SOURCES_HEAD.search(body)
    text = body[:m.start()] if m else body
    return re.sub(r"\(https?://[^)\s]+\)", "", re.sub(r"<[^>]+>", " ", text))


def link_named_sources(body):
    """Repair before the fact-link check: where a paragraph with a figure or quote names an outlet in plain text ("BuzzFeed says ...") that the same
    article already links elsewhere ([BuzzFeed](url)), link that first plain mention to the same url. Nothing new is invented: only names and urls
    the article itself pairs. Returns the body unchanged when there is nothing to repair."""
    m = SOURCES_HEAD.search(body)
    names = {}
    for name, url in re.findall(r"\[([^\]]{2,40})\]\((https?://[^)\s]+)\)", body):
        name = re.sub(r"^(per|via)\s+|\s+(says|said|reports|reported|notes|noted|writes|wrote|adds|added)$", "", name.strip(), flags=re.I)
        if re.fullmatch(r"[A-Z][\w.&'-]*(?: [A-Z][\w.&'-]*){0,3}", name):
            names.setdefault(name, url)
    if not names:
        return body
    for para in unlinked_facts(body):
        hits = [(h.start(), -len(n), n, h) for n in names if (h := re.search(r"(?<![\w\[])" + re.escape(n) + r"(?![\w\]])", para))]
        new = para
        if hits:  # the outlet named first in the paragraph
            _, _, name, hit = min(hits, key=lambda x: x[:2])
            new = para[:hit.start()] + f"[{name}]({names[name]})" + para[hit.end():]
        else:  # "according to the same report": the writer's own attribution points at the nearest source linked before this paragraph
            same = re.search(r"\b(the same (?:report|outlet|article|story|source|piece|interview|entry|page))\b", para, re.I)
            before = body[:body.find(para)] if body.find(para) >= 0 else ""
            prev = [u for u in re.findall(r"\]\((https?://[^)\s]+)\)", before) if domain(u) not in REFERENCE and "moduscarry.com" not in u]
            if same and prev:
                new = para[:same.start(1)] + f"[{same.group(1)}]({prev[-1]})" + para[same.end(1):]
        if new != para:
            end = m.start() if (m := SOURCES_HEAD.search(body)) else len(body)
            i = body.find(para)
            if 0 <= i < end:
                body = body[:i] + new + body[i + len(para):]
    return body


def unlinked_facts(body):
    """Paragraphs and list items (headings and the Sources section left out) that hold a quote or a figure but no markdown link."""
    m = SOURCES_HEAD.search(body)
    text = body[:m.start()] if m else body
    out = []
    for para in re.split(r"\n\s*\n|\n(?=\s*[-*] )", text):
        para = para.strip()
        if not para or para.startswith(("#", "<")):
            continue
        if FACT.search(re.sub(r"\]\([^)]*\)", "]", para)) and not re.search(r"\]\(https?://", para):
            out.append(para)
    return out


def word_count(body):
    return len(re.findall(r"[A-Za-z0-9][A-Za-z0-9'\u2019-]*", body_text(body)))


# ---------- story identity ----------

class Names:
    """Tracked people and films (config.json): finds them in a headline, by full name or by surname."""

    def __init__(self, cfg):
        self.full = sorted({n.lower() for n in list(cfg.get("celebrities", [])) + list(cfg.get("movies", []))}, key=len, reverse=True)
        self.last = {}
        for n in self.full:
            parts = n.split()
            if len(parts) > 1 and len(parts[-1]) >= 4:
                self.last.setdefault(parts[-1], n)

    def find(self, text, extra=()):
        low = " " + " ".join(re.findall(r"[a-z0-9]+", plain(text).lower())) + " "
        found = {n for n in self.full if " " + " ".join(re.findall(r"[a-z0-9]+", n)) + " " in low}
        found |= {self.last[w] for w in re.findall(r"[a-z0-9]+", low) if w in self.last}
        found |= {e.lower() for e in extra if e}
        return found


def story(title, names, celebrity="", slug="", focus="", sources=()):
    ent = names.find(title, [celebrity])
    ent_tokens = {t for e in ent for t in tokens(e)}
    return {"title": plain(title), "tokens": tokens(title) | tokens(focus), "ent": ent, "ent_tokens": ent_tokens, "slug": slug or "",
            "focus": (focus or "").strip().lower(), "sources": {norm_url(s) for s in sources if norm_url(s) and domain(s) not in REFERENCE}}  # a Wikipedia page is background, not the story


def same_story(a, b, use_slug=True, min_event=2):
    """Why two stories are the same, or "" when they are not."""
    if use_slug and a["slug"] and b["slug"] and slug_base(a["slug"]) == slug_base(b["slug"]):
        return "slugs differ only by a numeric ending"
    if a["focus"] and a["focus"] == b["focus"]:
        return f"same focus keyword '{a['focus']}'"
    ta, tb = a["tokens"], b["tokens"]
    if not ta or not tb:
        return ""
    inter = ta & tb
    jac = len(inter) / len(ta | tb)
    if jac >= 0.6:
        return f"title similarity {jac:.2f}"
    ent = a["ent"] & b["ent"]
    event = inter - a["ent_tokens"] - b["ent_tokens"]
    need = min_event - 1 if len(ent) >= 2 else min_event  # a person AND a film in common (Johansson + Ray Gunn) needs one event word less
    if ent and len(event) >= need:
        return f"same subject ({', '.join(sorted(ent)[:2])}) and event words {sorted(event)[:4]}"
    return ""


# ---------- WordPress reads ----------

class Site:
    """Read-only WordPress REST client. get(path) -> (json, headers). Anonymous (published posts only) when no credentials and `anonymous` is allowed."""

    def __init__(self, url, user, pw, anonymous=False):
        self.url, self.user, self.pw, self.anonymous = url.rstrip("/"), user, pw, anonymous
        self.partial = not (user and pw)

    def get(self, path):
        if not self.url or (self.partial and not self.anonymous):
            raise RuntimeError("WP_URL / WP_USER / WP_APP_PASSWORD not set")
        headers = {"User-Agent": "researcher-agents"}
        if not self.partial:
            headers["Authorization"] = "Basic " + base64.b64encode(f"{self.user}:{self.pw}".encode()).decode()
        for wait in (15, 30, 60, None):  # Dec 29 4 PM PKT slot: the runner briefly had no network and the slot was lost
            try:
                with urllib.request.urlopen(urllib.request.Request(f"{self.url}/wp-json/wp/v2/{path}", headers=headers), timeout=60) as r:
                    return json.loads(r.read()), dict(r.headers)
            except urllib.error.HTTPError:
                raise  # the site answered: not a network outage
            except (urllib.error.URLError, OSError):
                if wait is None:
                    raise
                time.sleep(wait)

    def statuses(self):
        return "publish" if self.partial else ALL_STATUSES


def site_from_env(anonymous=False):
    return Site(os.environ.get("WP_URL", ""), os.environ.get("WP_USER", ""), os.environ.get("WP_APP_PASSWORD", ""), anonymous)


# ---------- the published log ----------

def load_log(path=None):
    """The log's entries. Raises when the file is missing or damaged, so the gate fails closed."""
    data = json.loads(Path(path or LOG).read_text())
    if not isinstance(data, dict) or not isinstance(data.get("posts"), list):
        raise ValueError("published.json has no 'posts' list")
    return data["posts"]


def save_log(posts, path=None):
    p = Path(path or LOG)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"posts": posts}, indent=1, ensure_ascii=False) + "\n")


def log_entry(post, wp_id, now=None):
    return {"slug": post["slug"], "title": post["title"], "entity": post.get("celebrity", ""), "focus": post.get("focus", ""),
            "sources": list(post.get("sources", [])), "wp_id": wp_id, "time": (now or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")}


def add_to_log(entry, path=None):
    posts = load_log(path)
    posts = [p for p in posts if p.get("wp_id") != entry["wp_id"]] + [entry]
    save_log(posts, path)


# ---------- the gate ----------

def count_embeds(value):
    """The article's `embed` field holds one official post (older articles) or a list of them."""
    try:
        value = json.loads(value) if isinstance(value, str) and value else value
    except ValueError:
        return 0
    if isinstance(value, dict):
        return 1
    return len([e for e in value or [] if isinstance(e, dict)])


class Gate:
    def __init__(self, site, cfg, log, now=None, log_path=None):
        g = {**DEFAULTS, **cfg.get("gate", {})}
        self.site, self.cfg, self.g, self.names = site, cfg, g, Names(cfg)
        self.log, self.now = log, now or datetime.now(timezone.utc)
        recent = (self.now - timedelta(days=g.get("log_days", 30))).strftime("%Y-%m-%d")
        self.log_sources = {}  # every source URL ever published -> entry (rule 4 never forgets a source)
        self.log_stories = []  # headline comparison only for the recent entries (keeps the check fast)
        for e in log:
            for u in e.get("sources", []):
                if domain(u) not in REFERENCE:  # background pages (Wikipedia, IMDb) are shared by many different stories
                    self.log_sources.setdefault(norm_url(u), e)
            if str(e.get("time", "")) >= recent:
                self.log_stories.append((e, story(e.get("title", ""), self.names, e.get("entity", ""), e.get("slug", ""), e.get("focus", ""))))
        self.run = []  # stories accepted in this run (rule 1)
        self.created_today = None
        self.decisions = []  # (post, Decision) for the report
        self.log_error = False  # set when published.json could not be read

    # --- rules ---
    def thin(self, post):
        words = word_count(post["body"])
        if words < self.g["min_words"]:
            return f"only {words} words of content (minimum {self.g['min_words']})"
        domains = {domain(s) for s in post["sources"] if domain(s)}
        domains -= REFERENCE | {"news.google.com"}
        domains = {d.split(".")[0] for d in domains}  # one outlet's country editions (aol.com, aol.co.uk) count once
        if len(domains) < self.g["min_sources"]:
            return f"{len(domains)} independent source(s) (minimum {self.g['min_sources']})"
        text = body_text(post["body"])
        m = GIVE_AWAY.search(text)
        if m or len(HEDGE.findall(text)) >= 2:
            return f"the text admits the sources say too little ('{m.group(0) if m else 'does not say' }')"
        if post.get("readable") not in (None, "") and int(post["readable"]) < 1:
            return "no readable source page"
        srcs = {norm_url(s) for s in post["sources"]}
        gaps = [g for g in post.get("gap_items") or [] if any(norm_url(u) in srcs for u in re.findall(r"https?://[^\s|\"]+", g))]
        if len(gaps) < self.g["min_gap_items"]:
            return f"{len(gaps)} sourced gap item(s): the post adds too little to what the outlets say (minimum {self.g['min_gap_items']})"
        if self.g["fact_links"]:
            for para in unlinked_facts(post["body"]):
                return f"a figure or quote has no source link in its paragraph: '{para[:70]}'"
        return ""

    def check_slug_form(self, post):
        slug = post["slug"]
        if not slug:
            return "no slug: WordPress would invent one"
        if slug != clean_slug(slug) or len(slug) > 100:
            return f"WordPress would change the slug '{slug}'"
        return ""

    def lookup_slug(self, slug):
        res, _ = self.site.get(f"posts?slug={urllib.parse.quote(slug)}&status={self.site.statuses()}&_fields=id,status,slug")
        if not isinstance(res, list):
            raise ValueError("unexpected slug lookup answer")
        return res

    def site_candidates(self, post, st):
        """Posts of the last `days` days (trash included) found by searching the main names and the headline's own words."""
        after = (self.now - timedelta(days=self.g["days"])).strftime("%Y-%m-%dT%H:%M:%S")
        queries = []
        if post.get("celebrity"):
            queries.append(post["celebrity"])
        queries.append(" ".join(sorted(st["tokens"] - st["ent_tokens"], key=len, reverse=True)[:4]))
        found = {}
        for q in filter(None, queries):
            res, _ = self.site.get(f"posts?search={urllib.parse.quote(q)}&after={after}&status={self.site.statuses()}&per_page=100&_fields=id,slug,title,status,date")
            if not isinstance(res, list):
                raise ValueError("unexpected search answer")
            found.update({p["id"]: p for p in res})
        return list(found.values())

    def outside_slot(self):
        """gate.slots_utc (owner 2026-12-20): new posts only at fixed hours, one per slot; a slot stays open for 2 hours (late cron runs)."""
        slots = sorted(self.g["slots_utc"])
        if not slots:
            return ""
        h = self.now.hour
        win = next((s for s in reversed(slots) if s <= h < s + 2), None)
        if win is None:
            return f"outside the posting slots {slots} UTC (now {h}:00 UTC); retried in the next slot"
        start = self.now.strftime(f"%Y-%m-%dT{win:02d}:00:00Z")
        if self.run or any(str(e.get("time", "")) >= start for e in self.log):
            return f"the {win}:00 UTC slot already has its post; retried in the next slot"
        return ""

    def count_today(self):
        # WordPress reads `after` in the site's own time zone (Asia/Karachi, UTC+5), so "after 00:00" also took in the previous
        # evening's midnight-PKT post and filled the 5-a-day cap one slot early (Dec 26). Ask a day wider, then count by date_gmt (UTC).
        day = self.now.strftime("%Y-%m-%d")
        wide = (self.now - timedelta(days=1)).strftime("%Y-%m-%dT00:00:00")
        res, _ = self.site.get(f"posts?after={wide}&status={self.site.statuses()}&per_page=100&_fields=id,date_gmt")
        site_n = sum(1 for p in res or [] if str(p.get("date_gmt") or "").startswith(day))
        log_n = sum(1 for p in self.log if str(p.get("time", "")).startswith(self.now.strftime("%Y-%m-%d")) and p.get("slug"))
        return max(site_n, log_n)

    # --- the decision ---
    def can_publish(self, post):
        """post: dict(name, title, slug, celebrity, focus, sources, body, readable). Returns a Decision; accepted posts are remembered for rule 1."""
        d = self._decide(post)
        self.decisions.append((post, d))
        return d

    def _decide(self, post):
        try:
            return self._rules(post)
        except Exception as e:  # fail closed
            return Decision(False, 0, f"could not read the site or the log ({type(e).__name__}: {e}); nothing published", False)

    def remember(self, entry):
        """A post was just created: later checks in this run see it in the log."""
        self.log = self.log + [entry]
        for u in entry.get("sources", []):
            self.log_sources.setdefault(norm_url(u), entry)
        self.log_stories.append((entry, story(entry["title"], self.names, entry.get("entity", ""), entry["slug"], entry.get("focus", ""))))

    def _rules(self, post):
        if self.log_error:
            raise ValueError("data/published.json is missing or damaged")
        why = self.thin(post)
        if why:
            return Decision(False, 6, why, True)
        st = story(post["title"], self.names, post.get("celebrity", ""), post["slug"], post.get("focus", ""), post["sources"])
        for other in self.run:
            r = same_story(st, other) or ("same source page" if st["sources"] & other["sources"] else "")
            if r:
                return Decision(False, 1, f"same batch as '{other['title']}': {r}", True)
        hits = [(self.log_sources[u], f"same source {u}") for u in sorted(st["sources"]) if u in self.log_sources]
        hits += [(e, r) for e, es in self.log_stories if (r := same_story(st, es))]
        if hits:
            e, r = hits[0]
            return Decision(False, 4, f"already published as '{e.get('title')}' (WordPress #{e.get('wp_id')}): {r}", True)
        why = self.check_slug_form(post)
        if why:
            return Decision(False, 5, why, True)
        if self.lookup_slug(post["slug"]):
            return Decision(False, 2, f"slug '{post['slug']}' already exists on the site", True)
        if slug_base(post["slug"]) != post["slug"] and self.lookup_slug(slug_base(post["slug"])):
            return Decision(False, 5, f"'{post['slug']}' would be a numbered copy of '{slug_base(post['slug'])}', which exists on the site", True)
        for p in self.site_candidates(post, st):
            sc = story(plain(p["title"]["rendered"]) if isinstance(p.get("title"), dict) else "", self.names, "", p.get("slug", ""))
            r = same_story(st, sc)
            if r:
                return Decision(False, 3, f"the site already has '{sc['title']}' (#{p['id']}, {p.get('status')}): {r}", True)
        n_img = len(re.findall(r"<figure\b", post["body"])) + count_embeds(post.get("embed"))
        if n_img < self.g["min_body_images"]:
            return Decision(False, 9, f"{n_img} picture(s) in the body besides the featured image (minimum {self.g['min_body_images']}): no credited free photo or official embed found", True)
        why = self.outside_slot()
        if why:
            return Decision(False, 8, why, False)
        if self.created_today is None:
            self.created_today = self.count_today()
        if self.created_today >= self.g["daily_cap"]:
            return Decision(False, 7, f"{self.created_today} posts already created today (cap {self.g['daily_cap']})", False)
        self.run.append(st)
        self.created_today += 1
        return Decision(True, 0, "ok", False)

    def undo(self, st_title):
        """A post that passed the gate but then failed to send is forgotten again, so it does not block its own retry."""
        self.run = [s for s in self.run if s["title"] != plain(st_title)]
        if self.created_today:
            self.created_today -= 1

    # --- report ---
    def report(self, dry_run=False, sent=None):
        sent = sent or {}
        ok = [p for p, d in self.decisions if d.ok]
        bad = [(p, d) for p, d in self.decisions if not d.ok]
        lines = [f"# Publish report {self.now.strftime('%Y-%m-%d %H:%M')} UTC{' (DRY RUN: nothing was sent)' if dry_run else ''}", "",
                 f"{'Would publish' if dry_run else 'Published'} {len(ok)}, rejected {len(bad)}.", ""]
        if self.site.partial:
            lines += ["_Read with no credentials: only published posts were visible; trashed and draft posts were NOT checked._", ""]
        lines += ["## " + ("Would publish" if dry_run else "Published")] + [f"- {p['title']}" + (f" (WordPress #{sent[p['name']]})" if sent.get(p["name"]) else "") for p in ok]
        lines += ["", "## Rejected"] + [f"- {p['title']}: rule {d.rule}, {d.reason}" for p, d in bad]
        return "\n".join(lines) + "\n"


def write_report(text, path=None):
    p = Path(path or REPORT)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    print(text)


if __name__ == "__main__":
    # python agents/publish_gate.py seed  : (re)build data/published.json from the article files that were sent to the site
    if sys.argv[1:] == ["seed"]:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import seed_published
        seed_published.main()
